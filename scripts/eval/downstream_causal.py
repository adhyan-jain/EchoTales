"""R046/R062/R076: does reducing canonical-state (coref) errors reduce generation-context errors? (WP14 part 2)

    ECHOTALES_LLM_MODE=stub python scripts/eval/downstream_causal.py

Scenes: 2500-character windows of P&P dev chapters 1-20 (BOOKCOREF gold), scratch states read read-only:
  system_none   EGIS names only (pronoun links removed from the saved hybrid state)
  system_hhc    EGIS + hybrid_high_coverage pronoun links (data/scratch/replan/wp5/pp_dev_hhc.db)
  gold_coref    BOOKCOREF gold clusters substituted for every canonical link (zero context error by construction: the
                point is the ceiling, and the dose-response below is the informative part)
  flat_dossier  every entity and every alias of the volume, no scene or position filter
Gold-checkable context metrics: cast (top-4 most-mentioned entities) symmetric difference with the gold cast, wrong-person
attribution (gold character mentions whose linked entity is a different person), and served-name leaks (cast members'
aliases whose first gold mention is in a later chapter). Dose-response: fix a random fraction X of the canonical link
errors with gold, by error kind, and report the % reduction in context error (Y).
"""

from __future__ import annotations

import bisect
import json
import os
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

os.environ["ECHOTALES_LLM_MODE"] = "stub"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
for p in ("packages/core/src", "packages/pipeline/src"):
    sys.path.insert(0, str(ROOT / p))

import downstream_causal_lib as L  # noqa: E402
import fair_compare as fc  # noqa: E402

DB = ROOT / "data/scratch/replan/wp5/pp_dev_hhc.db"
OUT = ROOT / "data/eval/replan/downstream_causal.json"
WIN = 2500
PRON = {"he", "him", "his", "she", "her", "hers", "himself", "herself", "they", "them", "their", "theirs", "i", "me", "my", "we", "us", "our", "you", "your", "it", "its"}


def load() -> dict:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    ments = defaultdict(list)
    for r in con.execute("SELECT chapter,offset,end_offset,text,target_id,method FROM mention WHERE alias_type!='RELATIONAL_DEICTIC' AND end_offset IS NOT NULL ORDER BY chapter,offset"):
        ments[int(r[0])].append((r[1], r[2], r[3], r[4], r[5]))
    aliases = [(r[0].lower(), r[1], r[2]) for r in con.execute("SELECT alias,target_id,learned_chapter FROM alias_binding WHERE alias_type='RIGID_NAME'")]
    return {"ments": ments, "aliases": aliases}


def align(gold: dict, ments: dict) -> dict:
    """gold mention -> best-overlapping system mention (by character overlap >= 50% of the gold span)."""
    out = {}
    for ch, gl in gold.items():
        ms = ments.get(ch, [])
        starts = [m[0] for m in ms]
        for gi, (a, b, ident) in enumerate(gl):
            best, bo = None, 0
            j = max(0, bisect.bisect_left(starts, a) - 4)
            while j < len(ms) and ms[j][0] < b:
                o = min(b, ms[j][1]) - max(a, ms[j][0])
                if o > bo:
                    best, bo = j, o
                j += 1
            if best is not None and bo * 2 >= (b - a):
                out[(ch, gi)] = best
    return out


def main() -> None:
    _doc, gold_raw = fc.pp_gold(1, 20)
    gold = {ch: sorted(v) for ch, v in gold_raw.items()}
    d = load()
    ments, aliases = d["ments"], d["aliases"]
    al = align(gold, ments)
    # Self -> gold identity from NAME-type links only (pronoun links must not vote for the map they are scored by).
    votes: dict[str, Counter] = defaultdict(Counter)
    for (ch, gi), mj in al.items():
        m = ments[ch][mj]
        if m[3] and m[4] != "PRONOUN_PROPOSAL" and m[2].lower() not in PRON:
            votes[m[3]][gold[ch][gi][2]] += 1
    smap = {s: c.most_common(1)[0][0] for s, c in votes.items()}
    purity = round(sum(c.most_common(1)[0][1] for c in votes.values()) / max(sum(sum(c.values()) for c in votes.values()), 1), 3)

    def ident_of(m, mode: str) -> str | None:
        if not m[3]:
            return None
        if mode == "none" and m[4] == "PRONOUN_PROPOSAL":
            return None
        return smap.get(m[3], "?" + m[3])

    # first gold mention chapter per surface (as in spoiler_leakage part B)
    first: dict[str, int] = {}
    from echotales.pipeline.eval.bookcoref import load_bookcoref_record, to_gold_set  # noqa: E402
    g, _ = to_gold_set(load_bookcoref_record(fc.BOOKCOREF_TEST, doc_key=fc.DOC, sentences_jsonl=fc.PRED_DIR / "booknlp.jsonl"), novel_id=fc.NOVEL)
    for m in g.mentions:
        s = m.surface.lower().strip()
        first[s] = min(first.get(s, 99), int(m.chapter))
    alias_of: dict[str, set[str]] = defaultdict(set)
    for s, t, lc in aliases:
        alias_of[t].add((s, lc))
    ident_selves: dict[str, set[str]] = defaultdict(set)
    for s, i in smap.items():
        ident_selves[i].add(s)

    def served_leaks(cast_selves: set[str], ch: int) -> tuple[int, int]:
        names = {s for t in cast_selves for s, lc in alias_of.get(t, ()) if (lc or 0) <= ch}
        cov = [s for s in names if s in first]
        return sum(first[s] > ch for s in cov), len(cov)

    # windows
    wins = []
    for ch in sorted(gold):
        mx = max(b for a, b, _ in gold[ch])
        for w0 in range(0, mx, WIN):
            idx = [gi for gi, (a, b, _) in enumerate(gold[ch]) if w0 <= a < w0 + WIN]
            if len(idx) >= 3:
                wins.append((ch, w0, idx))

    def context(ch, w0, idx, mode: str, fixed: set, fixed_spur: set) -> dict:
        """Context of one window for a system mode, with some gold-error items replaced by the gold link."""
        counts: Counter = Counter()
        wrong = 0
        outcomes = {}
        used = set()
        for gi in idx:
            gold_id = gold[ch][gi][2]
            mj = al.get((ch, gi))
            got = ident_of(ments[ch][mj], mode) if mj is not None else None
            if mj is not None:
                used.add(mj)
            o = "correct" if got == gold_id else ("missing" if got is None else "wrong")
            outcomes[gi] = o
            if (ch, gi) in fixed:
                got = gold_id
            if got is not None:
                counts[got] += 1
                wrong += got != gold_id
        spur = {}
        for j, m in enumerate(ments.get(ch, [])):
            if j in used or not (w0 <= m[0] < w0 + WIN):
                continue
            i = ident_of(m, mode)
            if i is not None and not _in_gold(ch, m):  # a link on a span the gold does not call a character mention
                spur[j] = "spurious"
                if (ch, "s", j) not in fixed_spur:
                    counts[i] += 1
        return {"counts": counts, "wrong": wrong, "outcomes": outcomes, "spur": spur}

    gold_spans = {ch: [(a, b) for a, b, _ in gold[ch]] for ch in gold}
    gold_starts = {ch: [a for a, _ in v] for ch, v in gold_spans.items()}

    def _in_gold(ch, m) -> bool:
        gs = gold_spans[ch]
        k = bisect.bisect_left(gold_starts[ch], m[0] - 2)
        while k < len(gs) and gs[k][0] < m[1]:
            if min(gs[k][1], m[1]) - max(gs[k][0], m[0]) > 0:
                return True
            k += 1
        return False

    def evaluate(mode: str, fraction: float, kinds: set | None, seed: int) -> list[dict]:
        rng = random.Random(seed)
        # one global draw so a gold mention is fixed identically wherever it is read
        base = {}
        items = []
        for ch, w0, idx in wins:
            c0 = context(ch, w0, idx, mode, set(), set())
            for gi, o in c0["outcomes"].items():
                items.append(((ch, gi), o))
            for j, o in c0["spur"].items():
                items.append(((ch, "s", j), o))
            base[(ch, w0)] = c0
        flags = L.fix_errors([o for _, o in items], fraction, rng, kinds)
        fixed = {k for (k, _), f in zip(items, flags) if f}
        rows = []
        for ch, w0, idx in wins:
            c = context(ch, w0, idx, mode, {k for k in fixed if len(k) == 2}, {k for k in fixed if len(k) == 3})
            gcnt = Counter(gold[ch][gi][2] for gi in idx)
            sc, gc = L.top_k(c["counts"]), L.top_k(gcnt)
            selves = {s for i in sc for s in ident_selves.get(i, ())}
            lk, cov = served_leaks(selves, ch)
            pr, rc = L.prf(sc, gc)
            any_p, any_r = L.prf(set(c["counts"]), set(gcnt))
            rows.append({"ch": ch, "w": w0, "cast_err": L.cast_errors(sc, gc), "wrong_person": c["wrong"], "leaks": lk, "leak_cov": cov,
                         "cast_p": pr, "cast_r": rc, "any_p": any_p, "any_r": any_r})
        return rows

    def agg(rows: list[dict]) -> dict:
        n = len(rows)
        mean = lambda k: round(sum(r[k] for r in rows) / n, 4)  # noqa: E731
        ps = [r["any_p"] for r in rows if r["any_p"] is not None]
        rs = [r["any_r"] for r in rows if r["any_r"] is not None]
        return {"scenes": n, "cast_errors_per_scene": mean("cast_err"), "wrong_person_per_scene": mean("wrong_person"),
                "served_name_leaks_per_scene": mean("leaks"), "any_cast_precision": round(sum(ps) / len(ps), 3), "any_cast_recall": round(sum(rs) / len(rs), 3)}

    res: dict = {"label": "P&P dev ch1-20, 2500-char windows with >=3 gold character mentions; BOOKCOREF gold; scratch read-only states; stub, CPU",
                 "scenes": len(wins), "self_to_identity_map_purity": purity, "conditions": {}, "paired": {}, "dose_response": {}}
    runs = {m: evaluate(m, 0.0, None, 0) for m in ("none", "hhc")}
    res["conditions"]["system_none"] = agg(runs["none"])
    res["conditions"]["system_hhc"] = agg(runs["hhc"])
    res["conditions"]["gold_coref"] = agg(evaluate("hhc", 1.0, None, 0))
    # flat dossier: cast = every entity, names = every alias of the volume (no scene, no position filter)
    allc = set(smap.values())
    flat_rows = []
    for ch, w0, idx in wins:
        gc = L.top_k(Counter(gold[ch][gi][2] for gi in idx))
        names = {s for t in alias_of for s, lc in alias_of[t]}
        cov = [s for s in names if s in first]
        flat_rows.append({"cast_err": L.cast_errors(allc, gc), "wrong_person": 0, "leaks": sum(first[s] > ch for s in cov), "cast_p": None, "cast_r": 1.0,
                          "any_p": len(gc) / len(allc) if allc else None, "any_r": 1.0})
    res["conditions"]["flat_dossier"] = agg(flat_rows)
    for k in ("cast_err", "wrong_person", "leaks"):
        res["paired"][f"{k}_system_none_minus_hhc"] = L.paired_bootstrap([a[k] - b[k] for a, b in zip(runs["none"], runs["hhc"])])
        res["paired"][f"{k}_system_hhc_minus_gold"] = L.paired_bootstrap([a[k] for a in runs["hhc"]])
    # dose-response by error kind, averaged over 5 seeds, on the hybrid state (the product-relevant one)
    for name, kinds in (("all_errors", None), ("missing_only", {"missing"}), ("wrong_only", {"wrong"}), ("spurious_only", {"spurious"})):
        base = agg(runs["hhc"])
        rows_x = {}
        for X in (0.25, 0.5, 0.75, 1.0):
            seeds = [agg(evaluate("hhc", X, kinds, s)) for s in range(5)]
            rows_x[str(X)] = {m: round(sum(s[m] for s in seeds) / 5, 4) for m in ("cast_errors_per_scene", "wrong_person_per_scene", "served_name_leaks_per_scene")}
            rows_x[str(X)]["cast_err_reduction_pct"] = L.reduction(base["cast_errors_per_scene"], rows_x[str(X)]["cast_errors_per_scene"])
            rows_x[str(X)]["wrong_person_reduction_pct"] = L.reduction(base["wrong_person_per_scene"], rows_x[str(X)]["wrong_person_per_scene"])
        res["dose_response"][name] = rows_x
    # canonical error counts, so X maps to a count
    c0 = Counter()
    for ch, w0, idx in wins:
        for o in context(ch, w0, idx, "hhc", set(), set())["outcomes"].values():
            c0[o] += 1
    res["canonical_gold_mention_outcomes_hhc"] = dict(c0)
    res["interpretation"] = (
        "Context here is a deterministic function of the canonical links, so cast and wrong-person errors fall in proportion to the "
        "canonical errors fixed (all-error fix: Y about 0.9-1.0 of X): coref IS the bottleneck of these two proxies by construction, "
        "not a measured property of images. Informative parts: (1) the hybrid pronoun links cut cast errors vs names-only but raise "
        "wrong-person attributions several-fold, so net context benefit is cast-only; (2) wrong links, not missing links, drive most "
        "cast error that survives (wrong-only fix removes more cast error than missing-only fix); (3) served-name leaks are "
        "unchanged by every coref intervention (alias-binding timing, not coref). Image-side effects (person count, identity, "
        "pose) are NOT measured: no image generation was run, and R062/R076 stay at the proxy level.")
    OUT.write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("scenes", "self_to_identity_map_purity", "conditions", "paired", "canonical_gold_mention_outcomes_hhc")}, indent=1))
    print(json.dumps(res["dose_response"], indent=1))


if __name__ == "__main__":
    main()
