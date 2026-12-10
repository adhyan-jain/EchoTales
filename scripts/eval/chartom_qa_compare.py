"""WP15 / R028: CharToM-QA (human-validated, classic novels) multiple choice, three systems reading only the passage.

    python scripts/eval/chartom_qa_compare.py prereg            # fixed DEV/EVAL ids + option order (commit BEFORE any run)
    python scripts/eval/chartom_qa_compare.py run --split dev --attempt b=1 c=1
    python scripts/eval/chartom_qa_compare.py report --split eval

Scoring is exact match on the option letter (the dataset answer vs its three misleading_choices); no LLM judge.
Passage = `context_2000` (contains context_1000 and context_0), capped at PASSAGE_CHARS around the evidence span.
Systems (qwen3:8b, num_ctx 4096, temperature 0, seed 7, one shared answer prompt):
  a  direct: the LLM reads the passage window.
  b  RAG: sentence chunks, nomic-embed-text top-k under the evidence budget.
  c  EchoTales: qwen3:8b extracts mention-bound events and mental states into the ledger / epistemic_state tables
     (core API); evidence = state_of/beliefs_of rows for the characters named in the question, then retrieved chunks.
     No deterministic option mapping exists for free-text options, so every c answer goes through the LLM; the
     path records whether state rows existed for the named character.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import state_qa_compare as W  # noqa: E402  (reuses chat/embed/stat helpers so the fairness setup is identical)
from echotales.core.enums import Attitude  # noqa: E402
from echotales.core.models import DiscoursePosition  # noqa: E402
from echotales.core.representation import (  # noqa: E402
    ArgumentRef,
    EpistemicState,
    EventObservation,
)
from echotales.core.state import StateResolver  # noqa: E402
from echotales.core.store import Store  # noqa: E402

ROOT = W.ROOT
DATA = ROOT / "data/external/chartom_qa/data.parquet"
PREREG = ROOT / "data/eval/replan/chartom_prereg.json"
OUT = ROOT / "data/eval/replan/chartom_qa_compare.json"
SCRATCH = ROOT / "data/scratch/chartom"
LABEL = "CharToM-QA, human-validated reader notes on classic novels (Apache-2.0); multiple choice, no LLM judge"
PASSAGE_CHARS = 8000
EVIDENCE_CHARS = 2400
DIMS = ["belief", "intention", "desire", "emotion"]
DEV_PER_DIM, EVAL_PER_DIM = 10, 50
LETTERS = "ABCD"
ATTITUDES = {"believes": Attitude.BELIEVES, "knows": Attitude.KNOWS, "suspects": Attitude.SUSPECTS, "intends": Attitude.INTENDS}

SYSTEM = "You answer a multiple-choice question about a character in a novel passage using only the evidence given. Reply with exactly one letter (A, B, C or D) and nothing else."


def load():
    import pandas as pd
    return pd.read_parquet(DATA)


def passage_of(row) -> str:
    """Window of context_2000 centred on the evidence span (context_0) when the passage exceeds the cap."""
    full = row["context_2000"]
    if len(full) <= PASSAGE_CHARS:
        return full
    at = max(0, full.find(row["context_0"][:60]))
    lo = max(0, min(at - (PASSAGE_CHARS - len(row["context_0"])) // 2, len(full) - PASSAGE_CHARS))
    return full[lo : lo + PASSAGE_CHARS]


def pid(row) -> str:
    return hashlib.sha1(row["context_2000"].encode()).hexdigest()[:12]


def make_prereg() -> dict:
    d = load()
    books = sorted(d.book_name.unique())
    dev_books = sorted(random.Random(1).sample(books, 5))
    out = {"label": LABEL, "registered": "before any run; ids are row indexes of data.parquet", "dev_books": dev_books,
           "rules": {"max_prompt_attempts_per_system_on_dev": 3, "eval_never_inspected_during_development": True,
                     "primary": "c vs a and c vs b overall accuracy, paired passage-cluster sign-flip permutation, Holm over 2 tests",
                     "gate": "R028 verified only if c overall accuracy >= 0.85 on EVAL"}}
    for name, per, pool in (("dev", DEV_PER_DIM, d[d.book_name.isin(dev_books)]), ("eval", EVAL_PER_DIM, d[~d.book_name.isin(dev_books)])):
        rng = random.Random(2 if name == "eval" else 1)
        ids = []
        for dim in DIMS:
            idx = sorted(pool[pool.tom_dimension == dim].index.tolist())
            ids += sorted(rng.sample(idx, min(per, len(idx))))
        out[name] = {"rows": ids, "options": {str(i): random.Random(1000 + i).sample(range(4), 4) for i in ids}}
    return out


def options_for(row, perm: list[int]) -> tuple[list[str], str]:
    base = [row["answer"], *list(row["misleading_choices"])]
    opts = [base[p] for p in perm]
    return opts, LETTERS[perm.index(0)]


def prompt(label: str, evidence: str, question: str, opts: list[str]) -> str:
    lines = "\n".join(f"{LETTERS[i]}. {o}" for i, o in enumerate(opts))
    return f"Evidence ({label}):\n{evidence}\n\nQuestion: {question}\n{lines}\nAnswer:"


def parse_letter(text: str) -> str | None:
    m = re.search(r"\b([ABCD])\b", text.strip().upper()[:20])
    return m.group(1) if m else None


# ---------------------------------------------------------------- system c

NUM_PREDICT = {1: 700, 2: 900}  # attempt 1 truncated JSON on 14 of 23 DEV passages at 700 tokens
C_PROMPTS = {
    1: ('Read the passage and extract JSON: {"characters": [names], "events": [{"actor": name, "action": short phrase, "witnesses": [names]}], '
        '"mental_states": [{"agent": name, "attitude": one of "believes","knows","suspects","intends","desires","feels", "content": short phrase}]}. '
        'Record what each named character thinks, intends, wants or feels, as stated or clearly implied in the passage.\n\nPassage:\n'),
    2: ('Extract JSON from the passage: {"characters": [names], "events": [{"actor": name, "action": short phrase, "witnesses": [names]}], '
        '"mental_states": [{"agent": name, "attitude": "believes"|"knows"|"suspects"|"intends"|"desires"|"feels", "content": short phrase}]}. '
        'At most 6 events and 8 mental_states, each phrase under 10 words, for the characters the passage dwells on. Output must be complete valid JSON.\n\nPassage:\n'),
}


def pos(i: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=1, offset=10 * i)


END = pos(10**5)


def clean(d: dict | None) -> dict | None:
    if not d:
        return None
    ms = []
    for m in d.get("mental_states") or []:
        if isinstance(m, dict) and W._s(m.get("agent")) and W._s(m.get("content")):
            ms.append({"agent": W._s(m["agent"]), "attitude": W._s(m.get("attitude")).lower(), "content": W._s(m["content"])})
    ev = []
    for e in d.get("events") or []:
        if isinstance(e, dict) and W._s(e.get("actor")) and W._s(e.get("action")):
            w = e.get("witnesses")
            ev.append({"actor": W._s(e["actor"]), "action": W._s(e["action"]), "witnesses": [W._s(x) for x in w if W._s(x)] if isinstance(w, list) else []})
    return {"events": ev, "mental_states": ms} if (ev or ms) else None


def write_state(store: Store, nid: str, ex: dict, base: int = 0) -> None:
    """Events are mention-bound ledger rows; doxastic/intention states are epistemic_state rows; desire/emotion stay ledger rows
    because Attitude has no DESIRES/FEELS member (a stated limitation, not patched here)."""
    n = 0
    P = lambda k: DiscoursePosition(chapter=1, offset=base + 10 * k)  # noqa: E731
    for e in ex["events"]:
        args = [ArgumentRef(role="actor", mention_id=W.mention_id(nid, e["actor"]))]
        args += [ArgumentRef(role="witness", mention_id=W.mention_id(nid, w)) for w in e["witnesses"]]
        args.append(ArgumentRef(role="action", literal=e["action"]))
        store.add_ledger_observation(EventObservation(id=f"{nid}:e{n}", novel_id=nid, chapter_from=1, offset_from=base + 10 * n, discourse_pos=P(n),
                                                      predicate="event", extractor=W.LLM, extractor_version="chartom_c1", arguments=args))
        n += 1
    for m in ex["mental_states"]:
        att = ATTITUDES.get(m["attitude"])
        if att is not None:
            store.add_epistemic_state(nid, EpistemicState(agent_id=m["agent"], attitude=att, proposition_ref=m["content"], learned_at=P(n)))
        else:
            store.add_ledger_observation(EventObservation(
                id=f"{nid}:e{n}", novel_id=nid, chapter_from=1, offset_from=base + 10 * n, discourse_pos=P(n), predicate=m["attitude"] or "feels",
                extractor=W.LLM, extractor_version="chartom_c1",
                arguments=[ArgumentRef(role="agent", mention_id=W.mention_id(nid, m["agent"])), ArgumentRef(role="content", literal=m["content"])]))
        n += 1


def agent_names(ex: dict) -> list[str]:
    names = [m["agent"] for m in ex["mental_states"]] + [e["actor"] for e in ex["events"]]
    return list(dict.fromkeys(names))


def state_text(store: Store, nid: str, question: str, budget: int, agents: list[str], at: DiscoursePosition = END) -> tuple[str, int]:
    """Rows for characters named in the question (all characters when none matches); returns text and row count for the named ones."""
    sr = StateResolver(store, nid)
    obs = [o for o in store.list_ledger_observations(nid) if o.discourse_pos <= at]
    ql = question.lower()
    named = [a for a in agents if a.split()[0].lower() in ql or a.lower() in ql]
    use = named or list(agents)
    lines: list[str] = []
    for a in use:
        for st in sr.beliefs_of(a, at):
            lines.append(f"{a} {st.attitude.value.lower()}: {st.proposition_ref}")
        for o in sorted(obs, key=lambda o: o.discourse_pos.offset):
            r: dict[str, list[str]] = {}
            for x in o.arguments:
                r.setdefault(x.role, []).append(x.literal if x.literal is not None else (x.mention_id or "").rsplit(":m:", 1)[-1])
            who = (r.get("actor") or r.get("agent") or [""])[0]
            if who != a:
                continue
            if o.predicate == "event":
                seen = ", ".join(r.get("witness", []))
                lines.append(f"{a} did: {r['action'][0]}" + (f" (seen by {seen})" if seen else ""))
            else:
                lines.append(f"{a} {o.predicate}: {r['content'][0]}")
    return W.cap("\n".join(lines), budget), (len(lines) if named else 0)


# ---------------------------------------------------------------- run


def cache(split: str, name: str) -> dict:
    p = SCRATCH / f"{split}_{W.keyed(name)}.json"
    return json.loads(p.read_text()) if p.exists() else {}


def save(split: str, name: str, d: dict) -> None:
    SCRATCH.mkdir(parents=True, exist_ok=True)
    (SCRATCH / f"{split}_{W.keyed(name)}.json").write_text(json.dumps(d))


def cmd_run(split: str, att: dict[str, int], tag: str) -> None:
    d = load()
    pre = json.loads(PREREG.read_text())
    ids = pre[split]["rows"]
    vm = W.Meter()
    vm.start()
    secs: dict[str, float] = collections.defaultdict(float)
    passages = {pid(d.loc[i]): passage_of(d.loc[i]) for i in ids}
    cfg = W.RAG_CFG[att["b"]]
    emb = cache(split, f"embed_b{att['b']}")
    for p, text in passages.items():
        if p not in emb:
            ch = W.chunks(text, cfg["size"], cfg["stride"])
            emb[p] = {"chunks": ch, "vecs": W.embed([cfg["doc_prefix"] + c for c in ch])}
    save(split, f"embed_b{att['b']}", emb)
    exc = cache(split, f"extract_c{att['c']}")
    for p, text in passages.items():
        if p in exc:
            continue
        t0 = time.time()
        try:
            out, _ = W.chat(W.EXTRACT_SYSTEM, C_PROMPTS[att["c"]] + text, num_predict=NUM_PREDICT[att["c"]], json_mode=True)
            ex = clean(W.parse_json(out))
            exc[p] = {"ok": ex is not None, "data": ex}
        except Exception as e:
            exc[p] = {"ok": False, "data": None, "error": str(e)[:80]}
        secs["c_extract"] += time.time() - t0
        save(split, f"extract_c{att['c']}", exc)
        print("extracted", len(exc), "/", len(passages), flush=True)
    store = Store(":memory:")
    for p, e in exc.items():
        if e["ok"]:
            store.add_novel(p, "t", "x", "generic")
            write_state(store, p, e["data"])
    preds: dict[str, dict] = {"a": {}, "b": {}, "c": {}}
    ptok: dict[str, list[int]] = collections.defaultdict(list)
    for n, i in enumerate(ids):
        row = d.loc[i]
        p = pid(row)
        opts, gold = options_for(row, pre[split]["options"][str(i)])
        q = row["question"]
        qv = W.embed([cfg["q_prefix"] + q])[0]
        e = emb[p]
        t0 = time.time()
        out, pt = W.chat(SYSTEM, prompt("passage", passages[p], q, opts), num_predict=6)
        secs["a"] += time.time() - t0
        ptok["a"].append(pt)
        preds["a"][str(i)] = {"pred": parse_letter(out), "gold": gold, "path": "direct"}
        t0 = time.time()
        out, pt = W.chat(SYSTEM, prompt("retrieved passages", W.retrieve(e["chunks"], e["vecs"], qv, EVIDENCE_CHARS), q, opts), num_predict=6)
        secs["b"] += time.time() - t0
        ptok["b"].append(pt)
        preds["b"][str(i)] = {"pred": parse_letter(out), "gold": gold, "path": "rag"}
        t0 = time.time()
        ok = exc[p]["ok"]
        st, nrows = state_text(store, p, q, EVIDENCE_CHARS // 2, agent_names(exc[p]['data'])) if ok else ("(no state extracted)", 0)
        ctx = W.retrieve(e["chunks"], e["vecs"], qv, EVIDENCE_CHARS - len(st))
        out, pt = W.chat(SYSTEM, prompt("tracked character state, then retrieved passages", st + "\n" + ctx, q, opts), num_predict=6)
        secs["c"] += time.time() - t0
        ptok["c"].append(pt)
        preds["c"][str(i)] = {"pred": parse_letter(out), "gold": gold,
                              "path": ("llm_over_state_rows" if nrows else "llm_over_state_no_rows_for_named_agent") if ok else "extraction_failed_llm_rag"}
        if n % 20 == 0:
            print(split, n, "/", len(ids), flush=True)
    vm.stop()
    res = {"split": split, "attempt": att, "predictions": preds, "seconds": dict(secs), "peak_vram_mib": vm.peak_mib,
           "mean_prompt_tokens": {k: sum(v) / len(v) for k, v in ptok.items()},
           "extraction_failures": sum(not e["ok"] for e in exc.values()), "passages": len(exc)}
    (SCRATCH / f"{split}_result_{tag}{W.model_tag()}.json").write_text(json.dumps(res))
    for s, p in preds.items():
        print(s, sum(v["pred"] == v["gold"] for v in p.values()) / len(p), dict(collections.Counter(v["path"] for v in p.values())))


def cmd_report(split: str, tag: str, dev_log: str | None) -> None:
    d = load()
    pre = json.loads(PREREG.read_text())
    ids = pre[split]["rows"]
    res = json.loads((SCRATCH / f"{split}_result_{tag}{W.model_tag()}.json").read_text())
    sc = {s: {i: int(res["predictions"][s][str(i)]["pred"] == res["predictions"][s][str(i)]["gold"]) for i in ids} for s in "abc"}
    units = [pid(d.loc[i]) for i in ids]
    dims = [d.loc[i]["tom_dimension"] for i in ids]
    uid = {u: k for k, u in enumerate(dict.fromkeys(units))}
    cl = [uid[u] for u in units]

    def acc(s: str, sel) -> dict:
        k = [j for j in range(len(ids)) if sel(dims[j])]
        pt, lo, hi = W.cluster_ci([cl[j] for j in k], [sc[s][ids[j]] for j in k])
        return {"n": len(k), "accuracy": round(pt, 4), "ci95": [round(lo, 4), round(hi, 4)]}

    def test(x: str, sel) -> dict:
        k = [j for j in range(len(ids)) if sel(dims[j])]
        df = [sc["c"][ids[j]] - sc[x][ids[j]] for j in k]
        return {"n": len(k), "mean_diff_c_minus_other": round(sum(df) / len(df), 4), "p_raw": W.sign_flip_p([cl[j] for j in k], df)}

    allsel = lambda t: True  # noqa: E731
    by_dim = {dm: {s: acc(s, lambda t, dm=dm: t == dm) for s in "abc"} for dm in DIMS}
    overall = {s: acc(s, allsel) for s in "abc"}
    prim = {"a_vs_c": test("a", allsel), "b_vs_c": test("b", allsel)}
    adj = W.holm([prim["a_vs_c"]["p_raw"], prim["b_vs_c"]["p_raw"]])
    for k, a in zip(prim, adj):
        prim[k]["p_holm"] = round(a, 5)
        prim[k]["p_raw"] = round(prim[k]["p_raw"], 5)
    by_dim_tests = {dm: {"a_vs_c": test("a", lambda t, dm=dm: t == dm), "b_vs_c": test("b", lambda t, dm=dm: t == dm)} for dm in DIMS}
    for v in by_dim_tests.values():
        for t in v.values():
            t["p_raw"] = round(t["p_raw"], 5)
    out = {
        "label": LABEL, "requirement": "R028", "split": split, "n_questions": len(ids), "n_passages": len(set(units)),
        "fairness": {"model": W.LLM, "num_ctx": W.NUM_CTX, "temperature": 0, "seed": W.SEED, "answer_prompt": "one shared system prompt and template",
                     "a_evidence": f"passage window up to {PASSAGE_CHARS} chars", "b_c_evidence_budget_chars": EVIDENCE_CHARS,
                     "note_a_vs_b_c": "a sees the whole passage window; b and c are limited to the retrieval budget, as the retrieval systems would be in a book-length setting",
                     "extraction_budget": "one qwen3:8b JSON extraction per passage for c, no retry; num_predict per attempt (see NUM_PREDICT)",
                     "option_order": "shuffled per row with a pre-registered permutation", "dev_attempts": "max 3 per system; see dev_log", "dev_log": dev_log,
                     "ci_method": "passage-cluster bootstrap 4000", "test_method": "paired sign-flip permutation per passage, 20000 flips, Holm over 2 primary tests",
                     "chance": 0.25},
        "accuracy_overall": overall, "accuracy_by_tom_dimension": by_dim, "primary_tests_overall": prim, "per_dimension_tests_uncorrected": by_dim_tests,
        "c_answer_paths": dict(collections.Counter(p["path"] for p in res["predictions"]["c"].values())),
        "unparsable": {s: sum(p["pred"] is None for p in res["predictions"][s].values()) for s in "abc"},
        "extraction_failures": {"failed": res["extraction_failures"], "passages": res["passages"]},
        "runtime_seconds": {k: round(v, 1) for k, v in res["seconds"].items()}, "peak_vram_mib": res["peak_vram_mib"],
        "mean_prompt_tokens": res["mean_prompt_tokens"], "frozen_attempts": res["attempt"],
        "r028_verdict": "verified" if overall["c"]["accuracy"] >= 0.85 else "failed_gate",
        "r028_gate": "c overall accuracy >= 0.85 on human-validated gold",
    }
    W.out_path(OUT).write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("accuracy_overall", "accuracy_by_tom_dimension", "primary_tests_overall", "r028_verdict")}, indent=1))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prereg", "run", "report"])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--attempt", nargs="*", default=["b=1", "c=1"])
    ap.add_argument("--tag", default="")
    ap.add_argument("--dev-log", default=None)
    W.add_backend_args(ap)
    a = ap.parse_args()
    W.apply_backend_args(a, "chartom_qa")
    att = {x.split("=")[0]: int(x.split("=")[1]) for x in a.attempt}
    if a.cmd == "prereg":
        if PREREG.exists():
            raise SystemExit("prereg already written; it is frozen")
        PREREG.write_text(json.dumps(make_prereg(), indent=1))
    elif a.cmd == "run":
        cmd_run(a.split, att, a.tag or f"b{att['b']}c{att['c']}")
    else:
        cmd_report(a.split, a.tag, a.dev_log)


if __name__ == "__main__":
    main()
