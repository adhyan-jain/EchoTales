"""WP13 freeze: apply the pre-declared selection rules to the dev results and write wp13_frozen_configs.json.

Rules (declared here, in code, before any P&P test / LitBank-80 frozen scoring):
  G   the learned scorer with the higher pooled cross-fit AUC (ties: lower ECE) among logistic_packet / gbdt_packet,
      run at the threshold that matches the shipped scorer's pooled coverage (scorer_comparison.json), on the names-only
      state + pronoun tier + WP5 chains 0.05. It is frozen and scored whatever the dev verdict (B12); the dev verdict
      is recorded next to it.
  H   the best greedy config and the best beam config by the sum of dev LEA F1 over P&P dev and LitBank-80 among the
      non-independent grid points, local scorer = the shipped logistic at 0.15. Both frozen and scored whatever the verdict.
  primary  unchanged (WP11's declared primary); nothing in WP13 replaces it unless the verdict below says accepted.
Nothing is read from P&P test or the LitBank holdout.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
G = json.loads((ROOT / "data/eval/replan/scorer_comparison.json").read_text())
H = json.loads((ROOT / "data/eval/replan/collective_inference_ablation.json").read_text())["datasets"]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp13_h_dev as hd  # noqa: E402

arms = ("logistic_packet", "gbdt_packet")
best = max(arms, key=lambda m: (G["models"][m]["metrics"]["pooled"]["auc"], -G["models"][m]["metrics"]["pooled"]["ece_candidates"]))
thr = G["thresholds_at_matched_coverage"][best]
hres = {n: H["pp_dev"][n]["LEA_F1"] + H["lb"][n]["LEA_F1"] for n in hd.GRID if n != "independent"}
greedy = max((n for n in hres if hd.GRID[n][0] == "greedy"), key=hres.get)
beam = max((n for n in hres if hd.GRID[n][0] == "beam"), key=hres.get)
ind = {k: H[k]["independent"] for k in ("pp_dev", "lb")}


def gain(n: str, k: str) -> float:
    return round(H[k][n]["LEA_F1"] - ind[k]["LEA_F1"], 2)


def cat(n: str, k: str) -> int:
    return H[k][n]["links"]["catastrophic_merges_ge20_false_pairs"] - ind[k]["links"]["catastrophic_merges_ge20_false_pairs"]


verdict_h = {n: {"d_LEA_F1": {k: gain(n, k) for k in ("pp_dev", "lb")}, "d_catastrophic_merges": {k: cat(n, k) for k in ("pp_dev", "lb")},
                 "accepted": all(gain(n, k) >= 1.0 for k in ("pp_dev", "lb")) or all(gain(n, k) >= 0 and cat(n, k) < 0 for k in ("pp_dev", "lb"))}
             for n in (greedy, beam)}
cur = G["harness_dev"]
verdict_g = {"scorer": best, "d_pooled_auc_vs_current": round(G["models"][best]["metrics"]["pooled"]["auc"] - G["models"]["current"]["metrics"]["pooled"]["auc"], 4),
             "d_LEA_F1_vs_G_current": {k: round(cur[k][f"G_{best}"]["LEA_F1"] - cur[k]["G_current"]["LEA_F1"], 2) for k in ("pp_dev", "lb")},
             "note": "current is in-sample on P&P dev (fixed weights fitted on all of ch1-20), which favours it there"}
chains = hd.CH_THR
out = {
    "frozen_at_git_sha": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
    "frozen_on": "2026-12-10",
    "rule": __doc__.strip(),
    "primary": json.loads((ROOT / "data/eval/replan/wp11_frozen_configs.json").read_text())["primary"],
    "dev_verdict_G": verdict_g,
    "dev_verdict_H": verdict_h,
    "configs": {
        "wp13_g_" + best.replace("_packet", ""): {"config": {"scorer": best, "thr": thr, "chains": chains}},
        "wp13_h_greedy": {"config": {"scorer": "current", "thr": hd.THR, "chains": chains, "mode": "greedy", "weights": hd.GRID[greedy][1]}, "grid_point": greedy},
        "wp13_h_beam": {"config": {"scorer": "current", "thr": hd.THR, "chains": chains, "mode": "beam", "weights": hd.GRID[beam][1]}, "grid_point": beam},
    },
}
(ROOT / "data/eval/replan/wp13_frozen_configs.json").write_text(json.dumps(out, indent=1) + "\n")
print(json.dumps({k: out[k] for k in ("dev_verdict_G", "dev_verdict_H")}, indent=1))
print({k: v["config"] for k, v in out["configs"].items()})
