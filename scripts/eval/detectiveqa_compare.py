"""WP15 / R027 secondary: DetectiveQA (Apache-2.0, human_anno English subset) prefix-truncated QA proxy, three systems.

    python scripts/eval/detectiveqa_compare.py prereg
    python scripts/eval/detectiveqa_compare.py run --split dev
    python scripts/eval/detectiveqa_compare.py report --split eval

Each question is answered from the novel text up to its annotated answer paragraph only (no later paragraph is ever
retrieved or extracted-from: only windows that END at or before the answer paragraph are usable, so a straddling window is
dropped for every system alike). Same systems and fairness setup as WP7 (qwen3:8b, num_ctx 4096, temperature 0, seed 7,
shared answer prompt, evidence budget 2400 chars):
  a  RAG over the usable chunks (nomic-embed-text),
  b  flat KG: per-window qwen3:8b triples, lexical retrieval,
  c  EchoTales: per-window qwen3:8b events and mental states into the ledger / epistemic_state tables; evidence is the
     state_of/beliefs_of rows at the answer position for characters named in the question, then retrieved chunks.
Sample sized to the GPU budget (about 1.5 h), so n is small: reported with exact binomial intervals, as a proxy only.
Gold = the human-annotated option letter; no LLM judge.
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chartom_qa_compare as C  # noqa: E402
import state_qa_compare as W  # noqa: E402
from echotales.core.models import DiscoursePosition  # noqa: E402
from echotales.core.store import Store  # noqa: E402

ROOT = W.ROOT
DIR = ROOT / "data/external/detectiveqa"
PREREG = ROOT / "data/eval/replan/detectiveqa_prereg.json"
OUT = ROOT / "data/eval/replan/detectiveqa_compare.json"
SCRATCH = ROOT / "data/scratch/detectiveqa"
LABEL = "DetectiveQA human_anno (Apache-2.0), prefix-truncated MCQ proxy; small n"
MAX_POS = 900  # answer paragraph cap: bounds extraction cost to the GPU budget
WINDOW_CHARS = 4000
EVIDENCE = 2400
B_PROMPT = 'Extract knowledge triples from the passage as JSON {"triples": [["subject", "relation", "object"], ...]}. Use short relation phrases. Cover who, what, where, and attitudes.\n\nPassage:\n'


def load_questions() -> dict[tuple[int, int], dict]:
    out = {}
    for f in glob.glob(str(DIR / "anno/*.json")):
        d = json.load(open(f))[0]
        for k, q in enumerate(d["questions"]):
            out[(d["novel_id"], k)] = q
    return out


def paragraphs(novel_id: int) -> list[str]:
    f = next(glob.glob(str(DIR / f"novels/{novel_id}-*.txt")).__iter__())
    paras: dict[int, str] = {}
    for line in Path(f).read_text(errors="ignore").splitlines():
        m = re.match(r"^\[(\d+)\]\s*(.*)", line)
        if m:
            paras[int(m.group(1))] = m.group(2)
    return [paras.get(i, "") for i in range(1, max(paras) + 1)]


def windows(paras: list[str], upto: int, size: int = WINDOW_CHARS) -> list[tuple[int, int, str]]:
    """(first paragraph, last paragraph, text), 1-based, paragraph-aligned, covering paragraphs 1..upto."""
    out, start, buf = [], 1, []
    for i in range(1, upto + 1):
        buf.append(f"[{i}] {paras[i - 1]}")
        if sum(len(x) for x in buf) >= size or i == upto:
            out.append((start, i, "\n".join(buf)))
            start, buf = i + 1, []
    return out


def usable(wins: list[tuple[int, int, str]], at: int) -> list[int]:
    """Only windows entirely at or before the answer paragraph: no later text can leak into any system."""
    return [k for k, w in enumerate(wins) if w[1] <= at]


def make_prereg() -> dict:
    qs = load_questions()
    cnt = collections.Counter(n for (n, _), q in qs.items() if q["answer_position"] <= MAX_POS)
    top = sorted(cnt, key=lambda n: (-cnt[n], n))[:5]
    pick = lambda novels: sorted([n, k] for (n, k), q in qs.items() if n in novels and q["answer_position"] <= MAX_POS)  # noqa: E731
    return {"label": LABEL, "registered": "before any run; question ids are [novel_id, index in human_anno questions]",
            "rule": f"questions with answer_position <= {MAX_POS}; the 5 novels with most such questions (ties by id); the 5th is DEV, the other 4 are EVAL",
            "dev": {"novels": top[4:], "questions": pick(top[4:])}, "eval": {"novels": sorted(top[:4]), "questions": pick(top[:4])},
            "rules": {"max_prompt_attempts_per_system_on_dev": 3, "eval_never_inspected_during_development": True,
                      "windows": f"{WINDOW_CHARS} chars, paragraph aligned, only windows ending <= answer paragraph are usable"}}


def cache(split: str, name: str) -> dict:
    p = SCRATCH / f"{split}_{W.keyed(name)}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save(split: str, name: str, d: dict) -> None:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    (SCRATCH / f"{split}_{W.keyed(name)}.json").write_text(json.dumps(d))


def cmd_run(split: str, att: dict[str, int], tag: str) -> None:
    pre = json.loads(PREREG.read_text())
    qs = load_questions()
    ids = [tuple(x) for x in pre[split]["questions"]]
    vm = W.Meter()
    vm.start()
    secs: dict[str, float] = collections.defaultdict(float)
    paras = {n: paragraphs(n) for n in pre[split]["novels"]}
    wins = {n: windows(paras[n], max(qs[(n, k)]["answer_position"] for (m, k) in ids if m == n)) for n in paras}
    cfg = W.RAG_CFG[att["a"]]
    emb, exb, exc = cache(split, f"embed_a{att['a']}"), cache(split, f"extract_b{att['b']}"), cache(split, f"extract_c{att['c']}")
    for n, ws in wins.items():
        for k, (lo, hi, text) in enumerate(ws):
            key = f"{n}:{k}"
            if key not in emb:
                ch = W.chunks(re.sub(r"^\[\d+\]\s*", "", text, flags=re.M), cfg["size"], cfg["stride"])
                emb[key] = {"chunks": ch, "vecs": W.embed([cfg["doc_prefix"] + c for c in ch])}
            if key not in exb:
                t0 = time.time()
                try:
                    out, _ = W.chat(W.EXTRACT_SYSTEM, B_PROMPT + text, num_predict=700, json_mode=True)
                    tr = W.triples_ok(W.parse_json(out))
                    exb[key] = {"ok": tr is not None, "data": tr}
                except Exception as e:
                    exb[key] = {"ok": False, "data": None, "error": str(e)[:80]}
                secs["b_extract"] += time.time() - t0
            if key not in exc:
                t0 = time.time()
                try:
                    out, _ = W.chat(W.EXTRACT_SYSTEM, C.C_PROMPTS[att["c"]] + text, num_predict=C.NUM_PREDICT[att["c"]], json_mode=True)
                    ex = C.clean(W.parse_json(out))
                    exc[key] = {"ok": ex is not None, "data": ex}
                except Exception as e:
                    exc[key] = {"ok": False, "data": None, "error": str(e)[:80]}
                secs["c_extract"] += time.time() - t0
            if k % 5 == 0:
                for nm, dd in ((f"embed_a{att['a']}", emb), (f"extract_b{att['b']}", exb), (f"extract_c{att['c']}", exc)):
                    save(split, nm, dd)
                print(split, key, "of", len(ws), flush=True)
    for nm, dd in ((f"embed_a{att['a']}", emb), (f"extract_b{att['b']}", exb), (f"extract_c{att['c']}", exc)):
        save(split, nm, dd)
    store = Store(":memory:")
    for key, e in exc.items():
        if e["ok"]:
            store.add_novel(key, "t", "x", "generic")
            C.write_state(store, key, e["data"], base=int(key.split(":")[1]) * 100000)
    preds: dict[str, dict] = {"a": {}, "b": {}, "c": {}}
    for nq, (n, k) in enumerate(ids):
        q = qs[(n, k)]
        at = q["answer_position"]
        use = usable(wins[n], at)
        opts = [q["options"][L].strip() for L in "ABCD"]
        gold = q["answer"].strip()
        qtext = q["question"].strip()
        qv = W.embed([cfg["q_prefix"] + qtext])[0]
        pool = [(c, v) for kk in use for c, v in zip(emb[f"{n}:{kk}"]["chunks"], emb[f"{n}:{kk}"]["vecs"])]
        ctexts, cvecs = [c for c, _ in pool], [v for _, v in pool]
        t0 = time.time()
        out, _ = W.chat(C.SYSTEM, C.prompt("retrieved passages", W.retrieve(ctexts, cvecs, qv, EVIDENCE), qtext, opts), num_predict=6)
        secs["a"] += time.time() - t0
        preds["a"][f"{n}:{k}"] = {"pred": C.parse_letter(out), "gold": gold, "path": "rag"}
        t0 = time.time()
        tr = [tuple(t) for kk in use if exb[f"{n}:{kk}"]["ok"] for t in exb[f"{n}:{kk}"]["data"]]
        out, _ = W.chat(C.SYSTEM, C.prompt("extracted facts", W.kg_evidence(tr, qtext, EVIDENCE) if tr else "(no facts extracted)", qtext, opts), num_predict=6)
        secs["b"] += time.time() - t0
        preds["b"][f"{n}:{k}"] = {"pred": C.parse_letter(out), "gold": gold, "path": "triples" if tr else "none"}
        t0 = time.time()
        lines, rows = [], 0
        for kk in use:
            key = f"{n}:{kk}"
            if exc[key]["ok"]:
                txt, r = C.state_text(store, key, qtext, EVIDENCE, C.agent_names(exc[key]["data"]), at=DiscoursePosition(chapter=1, offset=kk * 100000 + 99999))
                if txt:
                    lines.append(txt)
                rows += r
        st = W.cap("\n".join(lines[-12:]), EVIDENCE // 2)  # most recent windows first priority: the tail is nearest the answer paragraph
        ctx = W.retrieve(ctexts, cvecs, qv, EVIDENCE - len(st))
        out, _ = W.chat(C.SYSTEM, C.prompt("tracked character state, then retrieved passages", st + "\n" + ctx, qtext, opts), num_predict=6)
        secs["c"] += time.time() - t0
        preds["c"][f"{n}:{k}"] = {"pred": C.parse_letter(out), "gold": gold, "path": "llm_over_state_rows" if rows else "llm_over_state_no_rows_for_named_agent"}
    vm.stop()
    res = {"split": split, "attempt": att, "predictions": preds, "seconds": dict(secs), "peak_vram_mib": vm.peak_mib,
           "windows": sum(len(w) for w in wins.values()), "extraction_failures": {"b": sum(not e["ok"] for e in exb.values()), "c": sum(not e["ok"] for e in exc.values())}}
    (SCRATCH / f"{split}_result_{tag}{W.model_tag()}.json").write_text(json.dumps(res))
    for s, p in preds.items():
        print(s, sum(v["pred"] == v["gold"] for v in p.values()), "/", len(p), dict(collections.Counter(v["path"] for v in p.values())))


def binom_ci(k: int, n: int) -> list[float]:
    from scipy.stats import beta
    return [round(float(beta.ppf(0.025, k, n - k + 1)) if k else 0.0, 4), round(float(beta.ppf(0.975, k + 1, n - k)) if k < n else 1.0, 4)]


def cmd_report(split: str, tag: str, dev_log: str | None) -> None:
    res = json.loads((SCRATCH / f"{split}_result_{tag}{W.model_tag()}.json").read_text())
    ids = list(res["predictions"]["a"])
    sc = {s: [int(res["predictions"][s][i]["pred"] == res["predictions"][s][i]["gold"]) for i in ids] for s in "abc"}
    n = len(ids)
    acc = {s: {"correct": sum(v), "n": n, "accuracy": round(sum(v) / n, 4), "ci95_exact": binom_ci(sum(v), n)} for s, v in sc.items()}
    units = list(range(n))
    tests = {}
    for x in "ab":
        d = [sc["c"][i] - sc[x][i] for i in range(n)]
        tests[f"{x}_vs_c"] = {"mean_diff_c_minus_other": round(sum(d) / n, 4), "p_raw": round(W.sign_flip_p(units, d), 5)}
    adj = W.holm([t["p_raw"] for t in tests.values()])
    for t, a in zip(tests.values(), adj):
        t["p_holm"] = round(a, 5)
    out = {"label": LABEL, "requirement": "R027 secondary (human gold, prefix-truncated)", "split": split, "n_questions": n,
           "fairness": {"model": W.LLM, "num_ctx": W.NUM_CTX, "temperature": 0, "seed": W.SEED, "evidence_budget_chars": EVIDENCE, "window_chars": WINDOW_CHARS,
                        "leakage_rule": "only windows ending at or before the answer paragraph are usable by any system", "dev_log": dev_log, "chance": 0.25,
                        "test": "paired sign-flip permutation over questions (questions within a novel are correlated; treat as indicative), Holm over 2 tests"},
           "accuracy": acc, "tests": tests, "c_paths": dict(collections.Counter(p["path"] for p in res["predictions"]["c"].values())),
           "extraction_failures": res["extraction_failures"], "windows": res["windows"], "runtime_seconds": {k: round(v, 1) for k, v in res["seconds"].items()},
           "peak_vram_mib": res["peak_vram_mib"], "frozen_attempts": res["attempt"]}
    W.out_path(OUT).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("accuracy", "tests", "extraction_failures")}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prereg", "run", "report"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--attempt", nargs="*", default=["a=1", "b=1", "c=1"])
    ap.add_argument("--tag", default="")
    ap.add_argument("--dev-log", default=None)
    W.add_backend_args(ap)
    a = ap.parse_args()
    W.apply_backend_args(a, "detectiveqa_public")
    att = {x.split("=")[0]: int(x.split("=")[1]) for x in a.attempt}
    if a.cmd == "prereg":
        if PREREG.exists():
            raise SystemExit("prereg already written; it is frozen")
        PREREG.write_text(json.dumps(make_prereg(), indent=1))
    elif a.cmd == "run":
        cmd_run(a.split, att, a.tag or f"a{att['a']}b{att['b']}c{att['c']}")
    else:
        cmd_report(a.split, a.tag, a.dev_log)


if __name__ == "__main__":
    main()
