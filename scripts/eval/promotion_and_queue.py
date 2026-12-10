"""R032 wrong canonical promotion and R033 review-queue size on P&P dev ch 1-20.

Promoted link = a mention placed in a non-singleton cluster. Wrong = its cluster's majority gold entity differs (the
scoreboard's majority-gold proxy, `proposal_overlap.outcomes`). EGIS writes no per-link confidence to its span dumps,
so the high-confidence slice for EGIS is the set of links already present at the strictest operating point; the exact
top-quartile slice is only definable for the WP2 hybrid, which keeps a risk-coverage curve. Queue = items a reviewer
would have to settle: pronouns left unresolved (singleton) plus the open review_item rows.
"""

from __future__ import annotations

import collections
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import proposal_overlap as po  # noqa: E402

FINAL = ROOT / "data/scratch/final"
OUT = ROOT / "data/eval/replan/promotion_and_queue_dev.json"
POINTS = ("none", "high_precision", "balanced", "experimental")


def pct(n, d):
    return round(100 * n / d, 2) if d else None


def main() -> None:
    t0 = time.perf_counter()
    doc, chapters = po.dev_chapters()
    text = {int(c[0]): c[3] for c in chapters}
    gold = po.Gold(doc)
    spans = {p: [tuple(x) for x in json.loads((FINAL / f"dev_{p}.json").read_text()) if 1 <= int(x[0]) <= 20] for p in POINTS}
    outc = {p: po.outcomes(gold, spans[p])[0] for p in POINTS}
    linked_keys = {p: {(int(c), a, b) for c, a, b, cl in spans[p] if not cl.startswith("__single__")} for p in POINTS}
    res: dict = {"split": "P&P dev ch1-20", "egis": {}, "hybrid": {}}
    prev = None
    for p in POINTS:
        o = outc[p]
        c = sum(v == "c" for v in o.values())
        w = sum(v == "w" for v in o.values())
        ent = {
            "promoted_with_judgeable_gold": c + w, "wrong": w, "wrong_pct_of_promoted": pct(w, c + w),
            "wrong_per_100_gold": pct(w, len(gold.keys)),
        }
        if prev is not None:
            base = outc[prev]
            added = [k for k in gold.keys if o[k] != "u" and base[k] == "u"]
            aw = sum(o[k] == "w" for k in added)
            ent["links_added_vs_previous_point"] = {"previous": prev, "gold_mentions_newly_linked": len(added), "wrong": aw, "wrong_pct": pct(aw, len(added))}
        if p != "none":
            slice_keys = [k for k in gold.keys if (k in linked_keys["high_precision"]) and o[k] != "u"]
            sw = sum(o[k] == "w" for k in slice_keys)
            ent["strictest_point_slice"] = {"definition": "links already present at the high_precision point (no per-link confidence is stored for EGIS)",
                                            "n": len(slice_keys), "wrong_pct": pct(sw, len(slice_keys))}
        # review queue, gold-free
        per_ch: dict[int, dict[str, int]] = collections.defaultdict(lambda: {"unresolved_pronouns": 0, "linked": 0})
        for c_, a, b, cl in spans[p]:
            surf = text[int(c_)][a:b].casefold()
            if cl.startswith("__single__") and surf in po.PRONOUNS:
                per_ch[int(c_)]["unresolved_pronouns"] += 1
            elif not cl.startswith("__single__"):
                per_ch[int(c_)]["linked"] += 1
        up = [per_ch[ch]["unresolved_pronouns"] for ch in range(1, 21)]
        ent["review_queue"] = {
            "unresolved_pronouns_total": sum(up), "per_chapter_mean": round(sum(up) / 20, 1),
            "per_chapter_min": min(up), "per_chapter_max": max(up), "per_chapter": up,
            "open_review_items": 5,  # data/scratch/final/dev.db review_item: 5 merge suggestions (suggestion only)
        }
        res["egis"][p] = ent
        prev = p
    h = json.loads((ROOT / "data/eval/replan/hybrid_dev.json").read_text())
    curve = {r["threshold"]: r for r in h["risk_coverage_curve"]}
    n_un = h["n_pronouns_unresolved"]
    top = curve[0.05]["links_added"]
    q_thr = min(curve, key=lambda t: abs(curve[t]["links_added"] - top / 4))
    def row(t):
        r = curve[t]
        return {"threshold": t, "links_promoted": r["links_added"], "wrong_pct_of_added_with_gold": round(100 - r["added_link_precision_pct"], 1),
                "wrong_per_100_linked_all": r["wrong_per_100_linked"], "deferred_unresolved_pronouns_total": n_un - r["links_added"],
                "deferred_per_chapter_mean": round((n_un - r["links_added"]) / 20, 1)}
    res["hybrid"] = {
        "source": "data/eval/replan/hybrid_dev.json (WP2, dev, scorer cross-fitted)",
        "operating_points": {n: row(t) for n, t in h["operating_points"].items()},
        "top_confidence_quartile": {"definition": "threshold whose cumulative link count is closest to 25% of the links at threshold 0.05",
                                    **row(q_thr), "cumulative_share_of_links_pct": pct(curve[q_thr]["links_added"], top)},
        "top_190_links_ge_0.95": row(0.95),
        "note": "deferred = pronouns the hybrid left unresolved (n_pronouns_unresolved minus links added); per-chapter exact counts need per-link output, so the mean over 20 chapters is given",
    }
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1))
    for p, e in res["egis"].items():
        print(p, e["wrong_pct_of_promoted"], e.get("strictest_point_slice", {}).get("wrong_pct"), e["review_queue"]["per_chapter_mean"])
    print(json.dumps(res["hybrid"]["top_confidence_quartile"]), json.dumps(res["hybrid"]["operating_points"]))


if __name__ == "__main__":
    main()
