"""Add a risk-coverage view to fair_comparison.json (replan R055); nothing is re-scored.

Two parts, each labelled with its split:
  * `threshold_curve`: the primary config's own sweep over the chain threshold on P&P dev and LitBank-80 (both
    tuning splits, from wp5_dev.json): linked-mention coverage vs wrong links per 100 linked mentions.
  * `operating_points`: every system's (coverage, exact false-merge per 100 predicted links) from the fair harness on
    each dataset view, so a system that wins by linking less is visible as a point lower and to the left, not as a win.

    python scripts/eval/risk_coverage.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "data/eval/replan"


def points(res: dict) -> dict:
    out = {}
    for ds, v in res["datasets"].items():
        view = v["headline_scope_view"]
        out[ds] = {"label": v["label"], "view": view, "points": {s: {"coverage_pct": r["scope_views"][view]["linking_coverage_pct"], "false_merge_per_100_pred_links": r["scope_views"][view]["false_merge_per_100_pred_links"],
                                                                    "LEA_F1": r["scope_views"][view]["LEA_F1"]} for s, r in v["systems"].items()}}
    return out


def main() -> None:
    fc = json.loads((D / "fair_comparison.json").read_text())
    w5 = json.loads((D / "wp5_dev.json").read_text())
    curve = [{"threshold": c["threshold"], **{f"{k}_{m}": c[k][m] for k in ("pp", "lb") for m in ("linked_coverage_pct", "wrong_per_100_linked", "LEA_F1")}} for c in w5["curve"]]
    fc["risk_coverage"] = {
        "threshold_curve": {"split": "tuning: P&P dev ch1-20 and LitBank-80 (EGIS-tuned)", "source": "wp5_dev.json", "rows": curve},
        "operating_points": points(fc),
        "note": "coverage here is the fair harness's linking coverage; the threshold curve uses the WP5 runner's own wrong-per-100-linked proxy, so the two are not on one axis",
    }
    (D / "fair_comparison.json").write_text(json.dumps(fc, indent=1) + "\n")
    fh = D / "final_holdout_litbank20.json"
    if fh.exists():
        h = json.loads(fh.read_text())
        h["risk_coverage"] = {"operating_points": points(h)}
        fh.write_text(json.dumps(h, indent=1) + "\n")
    print("ok", len(curve), "curve rows")


if __name__ == "__main__":
    main()
