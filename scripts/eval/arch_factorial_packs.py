"""Prompt-pack builders for the model x architecture factorial (E1, E2, E4, long-context probe, ceiling baseline).

A pack row is the whole experiment input: `{id, task, arm, source_id, item_id, round, system, messages, schema, max_tokens,
thinking, evidence, optional, meta}`. The same row feeds every tier (L, M, F) and the ChatGPT web run, so tiers see
byte-identical prompts. D/R/E contexts are produced by the SAME functions the local L-tier runs used
(state_qa_compare.py, chartom_qa_compare.py are imported, not reimplemented). Packs hold book text, so they live under
data/scratch/arch_factorial/packs/ (gitignored); only hashes go into data/eval/arch_factorial/.

Arms: D direct (full passage up to the equal budget), R flat retrieval, E EchoTales state (+retrieval), N no context.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chartom_qa_compare as C  # noqa: E402
import state_qa_compare as W  # noqa: E402

ROOT = W.ROOT
PACKS = ROOT / "data" / "scratch" / "arch_factorial" / "packs"
EMB_EXTRA = ROOT / "data" / "scratch" / "arch_factorial" / "embcache"
SONNET = "global.anthropic.claude-sonnet-4-6"
SEED = 20261211
CASES = ROOT / "scripts/review/disclosure_validation_app/cases.json"
ADJ = ROOT / "data/eval/validation/disclosure_labels/adjudicated.json"
PD_BOOKS = {"Oliver Twist": ("oliver_twist", "oliver-twist"), "The Three Musketeers": ("three_musketeers", "three-musketeers")}
E2_BUDGET_CHARS = 16000  # ~4k tokens, the equal budget for every E2 arm


def rank(item_id: str, salt: str = "") -> str:
    """Deterministic subset order: sha256(seed, item_id); the first k of a stratum are the reduced subset."""
    return hashlib.sha256(f"{SEED}:{salt}:{item_id}".encode()).hexdigest()


def row(exp: str, arm: str, item: str, source_id: str, system: str, user: str, schema: str, max_tokens: int, *, rnd: int = 1,
        evidence: str = "development", optional: bool = False, thinking: dict | None = None, **meta: Any) -> dict:
    return {"id": f"{exp}.{arm}.{rnd}.{item}"[:64], "task": exp, "arm": arm, "source_id": source_id, "item_id": item,
            "round": rnd, "system": system, "messages": [{"role": "user", "content": user}], "schema": schema,
            "max_tokens": max_tokens, "thinking": thinking, "evidence": evidence, "optional": optional, "meta": meta}


def with_cache(rows: list[dict], marker: str) -> list[dict]:
    """Mark where the shared prefix ends (before `marker`). Prompt bytes are untouched: on-demand Converse sends the same text
    as two blocks with a cachePoint between them, and rows with the same prefix are sent consecutively (cache_group)."""
    for r in rows:
        u = r["messages"][0]["content"]
        i = u.find(marker)
        if i > 0:
            r["cache_split"] = i
            r["cache_group"] = hashlib.sha256((r["system"] + u[:i]).encode()).hexdigest()[:16]
    return rows


def write_pack(name: str, rows: list[dict]) -> Path:
    PACKS.mkdir(parents=True, exist_ok=True)
    p = PACKS / f"{name}.jsonl"
    p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    return p


# ------------------------------------------------------------------------------------------------- E1 OpenToM
def e1_opentom() -> dict[str, list[dict]]:
    rows, sid, info = W.split_info("eval")
    emb = W.load_cache("eval", "embed_a1")  # attempt a=1 was the registered eval RAG config (tag a1b3c2)
    exc = W.load_cache("eval", "extract_c2")
    store = W.Store(":memory:")
    people: dict[int, list[str]] = {}
    for k, e in exc.items():
        if e["ok"]:
            store.add_novel(k, "t", "x", "generic")
            W.write_ledger(store, k, e["data"])
            people[int(k[1:])] = W.derive_epistemics(store, k)
    out: dict[str, list[dict]] = {a: [] for a in ("D", "R", "E", "N", "X")}
    seen: set[int] = set()
    sch = "one option from the list, verbatim"
    for i in info["question_rows"]:
        q = rows[i]["question"]
        opts = W.OPTIONS[W.option_key(W.qtype(q))]
        qt, s = q["question"], sid[i]
        story = rows[i]["narrative"]
        strat = W.qtype(q)

        def mk(arm: str, label: str, ev: str, rnd: int = 1, **m: Any) -> dict:
            return row("e1_opentom", arm, str(i), "opentom", W.ANSWER_SYSTEM, W.answer_prompt(label, ev, qt, opts), sch, 24,
                       rnd=rnd, evidence="exposed_test", stratum=strat, story=s, gold=q["answer"], options=opts, **m)

        out["D"].append(mk("D", "story", W.cap(story)))
        out["N"].append(mk("N", "none", "(no story given)"))
        e = emb[f"s{s}"]
        out["R"].append(mk("R", "retrieved passages", W.retrieve(e["chunks"], e["vecs"], emb[f"q{i}"], W.EVIDENCE_CHARS)))
        if exc.get(f"s{s}", {}).get("ok"):
            det = W.state_answer(store, f"s{s}", people[s], qt)
            if det is not None:
                continue  # answered by the deterministic state path locally with no LLM call; same here, so no record
            summ = W.state_summary(store, f"s{s}", people[s], qt, W.EVIDENCE_CHARS // 2)
            ctx = W.retrieve(e["chunks"], e["vecs"], emb[f"q{i}"], W.EVIDENCE_CHARS - len(summ))
            out["E"].append(mk("E", "tracked state, then retrieved passages", summ + "\n" + ctx, 2, proxy_extraction="local L-tier c2"))
        else:
            out["E"].append(mk("E", "tracked state, then retrieved passages", "(no state extracted)\n" + W.retrieve(
                e["chunks"], e["vecs"], emb[f"q{i}"], W.EVIDENCE_CHARS), 2, proxy_extraction="local L-tier c2 failed"))
        if s not in seen:
            seen.add(s)
            out["X"].append(row("e1_opentom", "X", f"s{s}", "opentom", W.EXTRACT_SYSTEM, W.C_PROMPTS[2] + story,
                                "JSON per prompt", 900, evidence="exposed_test", story=s))
    return out


# ------------------------------------------------------------------------------------------------- E1 CharToM
def _embed_extra(p: str, text: str, cfg: dict) -> dict:
    EMB_EXTRA.mkdir(parents=True, exist_ok=True)
    f = EMB_EXTRA / f"chartom_{p}.json"
    if f.exists():
        return json.loads(f.read_text())
    ch = W.chunks(text, cfg["size"], cfg["stride"])
    d = {"chunks": ch, "vecs": W.embed([cfg["doc_prefix"] + c for c in ch])}  # local ollama embedding, not a paid call
    f.write_text(json.dumps(d))
    return d


def e1_chartom(full: bool = True) -> dict[str, list[dict]]:
    d = C.load()
    pre = json.loads(C.PREREG.read_text())
    ids = pre["eval"]["rows_full_200" if full else "rows"]
    local_ids = set(pre["eval"]["rows"])
    cfg = W.RAG_CFG[1]
    emb = C.cache("eval", "embed_b1")
    exc = C.cache("eval", "extract_c2")
    store = W.Store(":memory:")
    for p, e in exc.items():
        if e["ok"]:
            store.add_novel(p, "t", "x", "generic")
            C.write_state(store, p, e["data"])
    out: dict[str, list[dict]] = {a: [] for a in ("D", "R", "E", "N", "X")}
    seen: set[str] = set()
    for i in ids:
        r = d.loc[i]
        p = C.pid(r)
        text = C.passage_of(r)
        perm = pre["eval"]["options"].get(str(i)) or W.random.Random(1000 + i).sample(range(4), 4)
        opts, gold = C.options_for(r, perm)
        q = r["question"]
        m = {"stratum": r["tom_dimension"], "passage": p, "in_local_L_subset": i in local_ids, "gold": gold}

        def mk(arm: str, label: str, ev: str, rnd: int = 1, **x: Any) -> dict:
            return row("e1_chartom", arm, str(i), "chartom_qa", C.SYSTEM, C.prompt(label, ev, q, opts), "one letter A-D", 6,
                       rnd=rnd, evidence="exposed_test", **m, **x)

        e = emb.get(p) or _embed_extra(p, text, cfg)
        qv = W.embed([cfg["q_prefix"] + q])[0]
        out["D"].append(mk("D", "passage", text))
        out["N"].append(mk("N", "none", "(no passage given)"))
        out["R"].append(mk("R", "retrieved passages", W.retrieve(e["chunks"], e["vecs"], qv, C.EVIDENCE_CHARS)))
        if p in exc and exc[p]["ok"]:
            st, _ = C.state_text(store, p, q, C.EVIDENCE_CHARS // 2, C.agent_names(exc[p]["data"]))
            ctx = W.retrieve(e["chunks"], e["vecs"], qv, C.EVIDENCE_CHARS - len(st))
            out["E"].append(mk("E", "tracked character state, then retrieved passages", st + "\n" + ctx, 2,
                               proxy_extraction="local L-tier c2"))
        else:  # no local extraction exists for these rows: round 2 is built after frontier extraction, estimated until then
            out["E"].append(mk("E", "tracked character state, then retrieved passages", "(state pending frontier extraction)\n" + W.retrieve(
                e["chunks"], e["vecs"], qv, C.EVIDENCE_CHARS), 2, proxy_extraction="none; sized from retrieval only", estimated=True))
        if p not in seen:
            seen.add(p)
            out["X"].append(row("e1_chartom", "X", p, "chartom_qa", W.EXTRACT_SYSTEM, C.C_PROMPTS[2] + text, "JSON per prompt", 900,
                                evidence="exposed_test", passage=p))
    with_cache(out["D"], "\n\nQuestion:")
    return out


# ------------------------------------------------------------------------------------------------- E2 + long context
E2_SYSTEM = ("You label a character from evidence. Use ONLY the evidence given; do not use anything you know about the book. "
             "Reply with exactly one word: male, female or undetermined.")


def _e2_user(name: str, label: str, ev: str) -> str:
    return (f"Character: {name}\nEvidence ({label}):\n{ev}\n\nQ: Does the evidence establish the character's gender? Say male or "
            "female only if a pronoun, title or explicit statement refers to this character; a name alone is not enough. "
            "Otherwise say undetermined.\nAnswer:")


def e2_cases() -> list[dict]:
    adj = json.loads(ADJ.read_text())["adjudicated"]
    cs = json.loads(CASES.read_text())["cases"]
    return [dict(c, q1=adj[c["case"]]["q1"]) for c in cs if c["case"] in adj and c["book"] in PD_BOOKS]


def _overlap_rank(passages: list[dict], name: str, k: int) -> list[dict]:
    qs = set(re.findall(r"\w+", f"{name} he she his her him himself herself".lower()))
    sc = sorted(passages, key=lambda p: (-len(qs & set(re.findall(r"\w+", p["text"].lower()))), rank(p["text"][:40])))
    return sorted(sc[:k], key=lambda p: p["chapter"])


def e2() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {a: [] for a in ("D", "R", "E", "N")}
    for c in e2_cases():
        sid = PD_BOOKS[c["book"]][0]
        ps = c["passages"]
        d_ev, used = "", 0
        for p in ps:  # chronological; later passages are what falls off the budget
            if used + len(p["text"]) > E2_BUDGET_CHARS and d_ev:
                break
            d_ev += f"- {p['text']}\n"
            used += len(p["text"])
        r_ev = "\n".join(f"- {p['text']}" for p in _overlap_rank(ps, c["name"], 3))
        e_ev = (f"tracked gender served by the local system at the cut: {c['served'] or 'none'}; "
                f"mentions of this character before the cut: {c['mentions']}")
        m = {"book": c["book"], "q1": c["q1"], "served": c["served"], "cut": c["cut"],
             "disclosure_type": "served" if c["served"] else "not_served"}
        for arm, label, ev in (("D", "passages before the cut", d_ev), ("R", "retrieved snippets", r_ev),
                               ("E", "tracked state", e_ev), ("N", "none", "(none given)")):
            out[arm].append(row("e2", arm, c["case"], sid, E2_SYSTEM, _e2_user(c["name"], label, ev), "male|female|undetermined", 8,
                                evidence="exposed_test", **m))
    return out


def prefix_text(book: str, cut: float, max_tokens: int) -> str:
    """Book text through chapter `cut`, newest end kept when over the token cap (chars/3.2 estimate, same as LocalEstimate)."""
    con = sqlite3.connect(ROOT / "data/scratch/pd_db" / f"{PD_BOOKS[book][1]}.db")
    parts, last = [], None
    for ch, blk, text in con.execute("select chapter, block_index, text from span where chapter<=? order by chapter, block_index, start", (cut,)):
        parts.append(("\n\n" if (ch, blk) != last else " ") + text)
        last = (ch, blk)
    s = "".join(parts)
    cap = int(max_tokens * 3.2)
    return s if len(s) <= cap else s[-cap:]


def _pick(cases: list[dict], k: int) -> list[dict]:
    return sorted(sorted(cases, key=lambda c: rank(c["case"], "probe"))[:k], key=lambda c: c["case"])


def _probe_user(name: str, ev: str) -> str:
    # Evidence first and the character last (unlike E2's order): only then do cases cut at the same chapter share a prefix.
    q = _e2_user(name, "", "").split("Character: " + name + "\nEvidence ():\n")[1].lstrip("\n")
    return f"Evidence (full text of the book up to the cut):\n{ev}\n\nCharacter: {name}\n{q}"


def long_context(k: int = 12, cap_tokens: int = 150_000, thinking: bool = False) -> list[dict]:
    rows = []
    for c in _pick(e2_cases(), k):
        ev = prefix_text(c["book"], c["cut"], 64_000 if thinking else cap_tokens)
        exp = "ceiling_e2" if thinking else "longctx"
        rows.append(row(exp, "D-native", c["case"], PD_BOOKS[c["book"]][0], E2_SYSTEM,
                        _probe_user(c["name"], ev), "male|female|undetermined",
                        6000 if thinking else 8, evidence="exposed_test", optional=True,
                        thinking={"type": "enabled", "budget_tokens": 4000} if thinking else None, q1=c["q1"], book=c["book"],
                        cache_prefix_chars=len(ev), cut=c["cut"]))
    return with_cache(sorted(rows, key=lambda r: (r["meta"]["book"], r["meta"]["cut"])), "\n\nCharacter:")


def ceiling_chartom(k: int = 50) -> list[dict]:
    d = C.load()
    pre = json.loads(C.PREREG.read_text())
    ids = sorted(sorted(pre["eval"]["rows_full_200"], key=lambda i: rank(str(i), "ceiling"))[:k])
    rows = []
    for i in ids:
        r = d.loc[i]
        perm = pre["eval"]["options"].get(str(i)) or W.random.Random(1000 + i).sample(range(4), 4)
        opts, _ = C.options_for(r, perm)
        rows.append(row("ceiling_chartom", "D-native", str(i), "chartom_qa", C.SYSTEM,
                        C.prompt("passage (full available context)", r["context_2000"], r["question"], opts), "one letter A-D", 6000,
                        evidence="exposed_test", optional=True, thinking={"type": "enabled", "budget_tokens": 4000}))
    return rows


# ------------------------------------------------------------------------------------------------- E4 MAVEN
def e4(k: int = 300) -> list[dict]:
    import maven_arg_eval as M

    recs = [json.loads(ln) for ln in M.DATA.open()]
    keyed = sorted(range(len(recs)), key=lambda i: rank(str(i), "maven"))[:k]
    rows = []
    for i in sorted(keyed):
        rec = recs[i]
        evs = [(typ, ev) for typ, es in rec["output"]["json_structures"].items() if typ in M.MAPPING for ev in es]
        if not evs:
            continue
        lines = []
        for n, (typ, ev) in enumerate(evs):
            t = ev["trigger"]
            lines.append(f"{n}. type={typ}; trigger={rec['input'][t['start']:t['end']]!r}; roles={'/'.join(sorted(M.MAPPING[typ][1]))}")
        user = (f"Text:\n{rec['input']}\n\nFor each numbered event, list the text spans that fill its roles. Output one line per "
                "argument as `<event number>|<role>|<exact span text>` and nothing else.\n" + "\n".join(lines))
        rows.append(row("e4", "D", str(i), "maven_arg", "You extract event arguments from text. Follow the output format exactly.", user,
                        "lines n|role|span", 60 + 60 * len(evs), evidence="exposed_test", events=len(evs)))
    return rows
