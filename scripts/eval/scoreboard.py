"""Unified P&P coreference scoreboard: BookNLP, Maverick-XL (and EGIS spans) on one gold slice.

Why this exists: earlier comparisons mixed scorers and populations, and the
Maverick-XL numbers lived only in chat. Here every system is reduced to
`(chapter, char_start, char_end, cluster_id)` spans and scored by the single
`score_bookcoref` + `_wrong_merges` definition on a chosen chapter range.
Uncertainty is a chapter-level bootstrap (mentions inside a chapter and in one
entity are dependent, so chapters are the resampling unit; a resampled chapter
gets a fresh id so duplicates do not collapse). Pure CPU, no model calls.

Splits: `dev` = chapters 1-20 (tuning allowed), `test` = chapters >= 21
(frozen; historically exposed, so not a clean holdout).

BookNLP and Maverick expose no per-link confidence, so no risk-coverage curve
is built for them; matched-coverage comparison is EGIS-only by construction.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

from echotales.pipeline.eval.bookcoref import (
    load_bookcoref_record,
    score_bookcoref,
    split_into_chapters,
    to_gold_set,
)
from echotales.pipeline.eval.gold import GoldSet

sys.path.insert(0, str(Path(__file__).resolve().parent))
from egis_verify import _wrong_merges

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
PRED_DIR = ROOT / "data/external/bookcoref/predictions/off_the_shelf"
OUT_DIR = ROOT / "data/eval/scoreboard"
DOC = "pride_and_prejudice_1342"
NOVEL = "pride-and-prejudice"
SPLITS = {"dev": (1, 20), "test": (21, 10_000), "all": (1, 10_000)}
KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "MUC_F1", "B3_F1", "CEAFe_F1")


def _pred_record(name: str) -> dict:
    for line in (PRED_DIR / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
        if DOC in line[:80]:
            return json.loads(line)
    raise KeyError(name)


def _chapter_of(chapters: list, tok: int):
    for ch_num, lo, hi, _t, spans in chapters:
        if lo <= tok < hi:
            return ch_num, lo, hi, spans
    return None


def baseline_spans(name: str, chapters: list, ntok: int, lo_ch: int, hi_ch: int):
    rec = _pred_record(name)
    if rec.get(
        "characters"
    ):  # BookNLP: person clusters only (like-for-like with persons-only EGIS)
        clusters = {k: v for k, v in rec["characters"].items()}
    else:  # Maverick-XL ships only undifferentiated clusters (all entity types)
        clusters = {str(i): c for i, c in enumerate(rec["clusters"])}
    out = []
    for cid, mentions in clusters.items():
        for a, b in mentions:
            if a < 0 or b >= ntok or a > b:
                continue
            hit = _chapter_of(chapters, a)
            if hit is None:
                continue
            ch, lo, hi, cs = hit
            if lo_ch <= ch <= hi_ch and b < hi:
                out.append((ch, cs[a - lo][0], cs[b - lo][1], cid))
    return out


def _score(gold: GoldSet, meta, spans) -> dict:
    r = score_bookcoref(gold, meta, spans, mention_types=None, key_restricted=False)
    gm = {
        (int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity
        for m in gold.mentions
        if m.identity
    }
    sm = {(int(c), a, b): cl for c, a, b, cl in spans}
    wm = _wrong_merges(gm, sm)
    n_gold = max(len(gm), 1)
    linked = wm["linked"]
    # Mention detection: exact-span precision/recall against gold spans.
    exact = r["exact_span_matches"]
    r["mention_P"] = round(100 * exact / max(r["system_mentions"], 1), 2)
    r["mention_R"] = round(100 * exact / n_gold, 2)
    r["wrong_per_100_gold"] = round(100 * wm["wrong"] / n_gold, 2)
    r["wrong_per_100_linked"] = wm["rate_pct"]
    r["linked_coverage_pct"] = round(100 * linked / n_gold, 2)
    r["wrong_merges"] = wm
    return r


def _remap(gold: GoldSet, spans, chosen: list[int]):
    """Rebuild gold+spans over resampled chapters; each draw gets a unique chapter id."""
    import dataclasses

    by_ch_g: dict[int, list] = {}
    for m in gold.mentions:
        by_ch_g.setdefault(int(m.chapter), []).append(m)
    by_ch_s: dict[int, list] = {}
    for s in spans:
        by_ch_s.setdefault(int(s[0]), []).append(s)
    gm, sp = [], []
    for i, ch in enumerate(chosen):
        new = float(ch + 1000 * (i + 1))
        for m in by_ch_g.get(ch, []):
            gm.append(dataclasses.replace(m, chapter=new))
        for _c, a, b, cl in by_ch_s.get(ch, []):
            sp.append((new, a, b, cl))
    return GoldSet(novel_id=gold.novel_id, mentions=gm), sp


def bootstrap(gold, meta, spans, chapters, n, seed=7):
    rng = random.Random(seed)
    draws = []
    for _ in range(n):
        chosen = [rng.choice(chapters) for _ in chapters]
        g, s = _remap(gold, spans, chosen)
        draws.append(_score(g, meta, s))
    return draws


def halfsample(gold, meta, spans_by_sys: dict[str, list], chapters: list[int], n: int, seed: int = 11):
    """Duplicate-free resampling: score each system on a random half of the chapters, n times (shared draws).

    Why: with-replacement chapter resampling duplicates mentions inside book-wide clusters and was measured
    (data/eval/bootstrap_check_dev.json) to bias LEA F1 upward by +1.9 (BookNLP) and +5.2 (EGIS), enough to flip
    the sign of the paired difference. Half-sampling keeps real cross-chapter links; the spread is rescaled by
    sqrt(m/n) = sqrt(0.5) and the interval is centred on the full-data estimate.
    """
    rng = random.Random(seed)
    out: dict[str, list[dict]] = {k: [] for k in spans_by_sys}
    for _ in range(n):
        keep = set(rng.sample(chapters, len(chapters) // 2))
        g = GoldSet(novel_id=gold.novel_id, mentions=[m for m in gold.mentions if int(m.chapter) in keep])
        for k, sp in spans_by_sys.items():
            out[k].append(_score(g, meta, [x for x in sp if int(x[0]) in keep]))
    return out


def _ci(vals):
    v = sorted(vals)
    return [round(v[int(0.025 * (len(v) - 1))], 2), round(v[int(0.975 * (len(v) - 1))], 2)]


def run(systems: dict[str, list], split: str, n_boot: int) -> dict:
    lo, hi = SPLITS[split]
    doc = load_bookcoref_record(TEST, doc_key=DOC, sentences_jsonl=PRED_DIR / "booknlp.jsonl")
    gold_all, meta = to_gold_set(doc, novel_id=NOVEL)
    gold = GoldSet(novel_id=NOVEL, mentions=[m for m in gold_all.mentions if lo <= m.chapter <= hi])
    chs = sorted({int(m.chapter) for m in gold.mentions})
    out: dict = {
        "split": split,
        "chapters": [chs[0], chs[-1]],
        "n_chapters": len(chs),
        "bootstrap": n_boot,
        "systems": {},
    }
    boots = {}
    for name, spans in systems.items():
        point = _score(gold, meta, spans)
        entry = {"point": point}
        if n_boot:
            boots[name] = bootstrap(gold, meta, spans, chs, n_boot)
            entry["ci95"] = {
                k: _ci([d[k] for d in boots[name]])
                for k in (
                    *KEYS,
                    "mention_R",
                    "wrong_per_100_gold",
                    "wrong_per_100_linked",
                    "linked_coverage_pct",
                )
            }
        out["systems"][name] = entry
    names = list(systems)
    if n_boot and len(names) > 1:
        hs = halfsample(gold, meta, systems, chs, max(n_boot // 2, 40))
        out["paired_diff_halfsample"] = {}
        for other in names[1:]:
            ent = {}
            for k in ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "linked_coverage_pct"):
                d = [a[k] - b[k] for a, b in zip(hs[names[0]], hs[other], strict=True)]
                sd = statistics.stdev(d) * 0.5**0.5
                pd = out["systems"][names[0]]["point"][k] - out["systems"][other]["point"][k]
                ent[k] = {"point": round(pd, 2), "sd": round(sd, 2), "ci95": [round(pd - 1.96 * sd, 2), round(pd + 1.96 * sd, 2)]}
            out["paired_diff_halfsample"][f"{names[0]}-{other}"] = ent
        out["interval_note"] = "paired_diff_halfsample is the primary interval; with-replacement bootstrap is biased on cross-chapter clusters (bootstrap_check_dev.json)"
        out["paired_diff_vs_first"] = {}
        for other in names[1:]:
            out["paired_diff_vs_first"][f"{names[0]}-{other}"] = {
                k: {
                    "mean": round(
                        sum(a[k] - b[k] for a, b in zip(boots[names[0]], boots[other], strict=True)) / n_boot, 2
                    ),
                    "ci95": _ci([a[k] - b[k] for a, b in zip(boots[names[0]], boots[other], strict=True)]),
                }
                for k in ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "linked_coverage_pct")
            }
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=list(SPLITS), default="dev")
    ap.add_argument("--boot", type=int, default=200)
    ap.add_argument("--tag", default="", help="suffix for the output file, e.g. _balanced")
    ap.add_argument(
        "--egis-spans",
        action="append",
        help="label=path.json; JSON list of [chapter,start,end,cluster] from an EGIS run (repeatable)",
    )
    a = ap.parse_args()
    lo, hi = SPLITS[a.split]
    doc = load_bookcoref_record(TEST, doc_key=DOC, sentences_jsonl=PRED_DIR / "booknlp.jsonl")
    chapters = split_into_chapters(doc.tokens)
    systems = {}
    for spec in a.egis_spans or []:
        label, _, path = spec.partition("=")
        rows = json.loads(Path(path).read_text())
        systems[label] = [tuple(x) for x in rows if lo <= int(x[0]) <= hi]
    t0 = time.perf_counter()
    for n in ("booknlp", "maverick_xl"):
        systems[n] = baseline_spans(n, chapters, len(doc.tokens), lo, hi)
    res = run(systems, a.split, a.boot)
    res["note"] = (
        "booknlp=person clusters, maverick_xl=all clusters (no entity typing shipped); no confidences exposed by either"
    )
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"pnp_{a.split}{a.tag}.json"
    out.write_text(json.dumps(res, indent=2))
    for n, e in res["systems"].items():
        p = e["point"]
        print(
            n,
            {
                k: p[k]
                for k in (
                    *KEYS,
                    "mention_P",
                    "mention_R",
                    "wrong_per_100_gold",
                    "linked_coverage_pct",
                )
            },
        )
        if "ci95" in e:
            print("   CI LEA_F1", e["ci95"]["LEA_F1"], "CoNLL", e["ci95"]["CoNLL_F1"])
    print("wrote", out)


if __name__ == "__main__":
    main()
