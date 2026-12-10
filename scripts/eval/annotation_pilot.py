"""Annotation pilot scoring: machine candidates vs independent human gold, plus reviewer effort.

No model is called here. Candidates are Studio-schema `mentions` records (JSONL, see
scripts/review/annotation_studio/import_candidates.py) produced elsewhere for LitBank documents
(`doc` = LitBank doc name) or P&P dev chapters (`chapter`). They are scored against gold the model
never saw: LitBank coref brat and the BOOKCOREF P&P annotations, via the loaders fair_compare.py
already uses (so alignment and clusters are identical to the fair comparison).

Mention P/R/F1: spans aligned by fair.align_unit (exact first, then IoU>=0.5), reported strict and relaxed.
Link P/R: coreference pairs among *aligned* mentions only, so a missed mention is charged once (to mention
recall), not a second time to link recall.

Reviewer effort comes from reviewed records in the candidates file / workspace: seconds_on_item and
edits per 100 records. Guards: the LitBank-20 holdout was spent and P&P ch21-61 is test; both are refused
unless --allow-spent is given, and the report says so.

Usage:
    python3 scripts/eval/annotation_pilot.py --dataset litbank --candidates c.jsonl [--review-file ws.json]
"""

from __future__ import annotations

import argparse
import itertools
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))

from echotales.pipeline.eval import fair  # noqa: E402
from echotales.pipeline.eval.annotation_records import (  # noqa: E402
    STATUS_REJECTED,
    STATUS_VERIFIED,
)

PP_TEST = (21, 61)


def _prf(tp: float, n_sys: int, n_gold: int) -> dict[str, float]:
    p = tp / n_sys if n_sys else 0.0
    r = tp / n_gold if n_gold else 0.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0}


def candidate_spans(cands: list[dict[str, Any]], unit_key: str) -> dict[object, list[tuple[int, int, str]]]:
    """{unit: [(start, end, cluster)]}; an unlinked candidate (no identity) is its own singleton cluster."""
    out: dict[object, list[tuple[int, int, str]]] = defaultdict(list)
    for i, c in enumerate(cands):
        if c.get("layer", "mentions") != "mentions":
            continue
        unit = str(c[unit_key]) if unit_key == "doc" else int(float(c["chapter"]))
        off = int(c["offset"])
        out[unit].append((off, off + len(c["surface"]), c.get("identity") or f"_single:{i}"))
    return dict(out)


def score_mentions(gold: fair.GoldSpans, sys_spans: fair.SysSpans) -> dict[str, Any]:
    """Mention and link P/R/F1 of candidate spans against gold over the units the gold covers."""
    units = {u: fair.align_unit(u, gold.get(u, []), sys_spans.get(u, []), relaxed=True) for u in gold}
    n_gold = sum(len(g) for g in gold.values())
    n_sys = sum(len(sys_spans.get(u, [])) for u in gold)
    exact = sum(ua.gold_kind["exact"] for ua in units.values())
    relaxed = exact + sum(ua.gold_kind["partial"] for ua in units.values())
    link_tp = link_sys = link_gold = 0
    for ua in units.values():
        gcl = dict(ua.gold)
        matched = [(gk, sc) for gk, sc, kind in ua.sys if kind != "lost"]
        for (ga, sa), (gb, sb) in itertools.combinations(matched, 2):
            same_gold = gcl[ga] == gcl[gb]
            same_sys = sa == sb
            link_sys += same_sys
            link_gold += same_gold
            link_tp += same_sys and same_gold
    return {
        "units": len(gold),
        "gold_mentions": n_gold,
        "candidate_mentions": n_sys,
        "mention_strict": _prf(exact, n_sys, n_gold),
        "mention_relaxed": _prf(relaxed, n_sys, n_gold),
        "link": {"pairs_candidate": link_sys, "pairs_gold_among_aligned": link_gold, "pairs_correct": link_tp,
                 "precision": link_tp / link_sys if link_sys else 0.0,
                 "recall": link_tp / link_gold if link_gold else 0.0},
    }


def review_effort(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Reviewer correction cost from reviewed machine-origin records (human_verified or rejected_machine)."""
    rev = [r for r in records if r.get("status") in (STATUS_VERIFIED, STATUS_REJECTED) and r.get("review")]
    if not rev:
        return {"reviewed": 0}
    secs = [float(r["review"].get("seconds_on_item", 0)) for r in rev]
    diffs = [len(r["review"].get("edit_diff") or {}) for r in rev]
    ok = [r for r in rev if r["status"] == STATUS_VERIFIED]
    return {
        "reviewed": len(rev),
        "approved_unchanged": sum(1 for r in ok if not r["review"].get("edit_diff")),
        "corrected": sum(1 for r in ok if r["review"].get("edit_diff")),
        "rejected": len(rev) - len(ok),
        "seconds_total": round(sum(secs), 1),
        "seconds_median": round(statistics.median(secs), 2),
        "seconds_mean": round(statistics.fmean(secs), 2),
        "edits_per_100_records": round(100 * sum(diffs) / len(rev), 1),
    }


def load_gold(dataset: str, cands: list[dict[str, Any]], allow_spent: bool) -> fair.GoldSpans:
    import fair_compare as fc  # scripts/eval: the loaders the published fair comparison uses

    if dataset == "litbank":
        docs = sorted({str(c["doc"]) for c in cands})
        spent = set(fc.lb_docs(holdout=True)) & set(docs)
        if spent and not allow_spent:
            raise SystemExit(f"refusing: LitBank-20 holdout already spent: {sorted(spent)} (use --allow-spent)")
        return fc.lb_gold(docs, "person")[0]
    chs = sorted({int(float(c["chapter"])) for c in cands})
    test = [c for c in chs if PP_TEST[0] <= c <= PP_TEST[1]]
    if test and not allow_spent:
        raise SystemExit(f"refusing: P&P chapters {test} are the frozen test split (use --allow-spent)")
    return fc.pp_gold(min(chs), max(chs))[1]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", choices=["litbank", "pp"], required=True)
    ap.add_argument("--candidates", type=Path, required=True)
    ap.add_argument("--review-file", type=Path, help="candidates JSONL with review stamps, for effort stats")
    ap.add_argument("--allow-spent", action="store_true")
    a = ap.parse_args(argv)
    cands = [json.loads(x) for x in a.candidates.read_text(encoding="utf-8").splitlines() if x.strip()]
    gold = load_gold(a.dataset, cands, a.allow_spent)
    rep: dict[str, Any] = {
        "dataset": a.dataset,
        "scores": score_mentions(gold, candidate_spans(cands, "doc" if a.dataset == "litbank" else "chapter")),
        "note": "candidates are machine output scored against independent human gold; not a gold artifact",
    }
    if a.review_file:
        rep["review_effort"] = review_effort(
            [json.loads(x) for x in a.review_file.read_text(encoding="utf-8").splitlines() if x.strip()]
        )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
