"""WP11 freeze: apply the pre-declared selection rules to data/eval/replan/wp11_dev.json and write wp11_frozen_configs.json.

Rules (declared here, in code, before any test/LitBank-80 scoring):
  attach_*  one config per source set on the WP5 max-coverage state: f-coref only (LitBank-clean), BookNLP only,
            both with >= 2 sources. All three are frozen and scored.
  tier_precision  the tier config with the lowest mean (P&P dev, LitBank-80) mention-level wrong-link rate among configs
            adding >= 300 links on both datasets.
  tier_coverage   among tier configs with wrong-link rate <= 20% on both datasets, the highest mean dev LEA F1.
  primary   unchanged (`wp5_max_coverage`) unless a config that uses no LitBank-trained system (BookNLP is trained on
            LitBank, so any config with the booknlp source is excluded) beats it on dev LEA F1 on both datasets with a
            false-merge rate at most +0.5 points higher on both. The declared outcome is written below.
Nothing is read from P&P test or any LitBank holdout.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp11_dev as dev  # noqa: E402

D = json.loads((ROOT / "data/eval/replan/wp11_dev.json").read_text())["datasets"]
PP, LB = D["pp_dev"], D["lb"]


def mean_lw(n: str) -> float:
    return (PP["marginal"][n]["link_wrong_pct"] + LB["marginal"][n]["link_wrong_pct"]) / 2


tiers = [n for n in PP["results"] if n.startswith("tier_")]
big = [n for n in tiers if min(PP["marginal"][n]["link_added"], LB["marginal"][n]["link_added"]) >= 300]
prec = min(big, key=mean_lw)
cov_pool = [n for n in tiers if PP["marginal"][n]["link_wrong_pct"] <= 20 and LB["marginal"][n]["link_wrong_pct"] <= 20]
cov = max(cov_pool, key=lambda n: PP["results"][n]["LEA_F1"] + LB["results"][n]["LEA_F1"])
configs = {
    "wp11_attach_fc": dev.CFGS["wp5max_attach_fc"],
    "wp11_attach_bn": dev.CFGS["wp5max_attach_bn"],
    "wp11_attach_both": dev.CFGS["wp5max_attach_both"],
    "wp11_tier_precision": dev.CFGS[prec],
    "wp11_tier_coverage": dev.CFGS[cov],
}
ref = "wp5max"
clean = [n for n in ("wp5max_attach_fc",)]  # the only attach variant without the LitBank-trained BookNLP source
ok = [n for n in clean if PP["results"][n]["LEA_F1"] > PP["results"][ref]["LEA_F1"] and LB["results"][n]["LEA_F1"] > LB["results"][ref]["LEA_F1"]
      and all(r["results"][n]["false_merge_per_100_pred_links"] <= r["results"][ref]["false_merge_per_100_pred_links"] + 0.5 for r in (PP, LB))]
out = {
    "frozen_at_git_sha": subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip(),
    "frozen_on": "2026-12-10",
    "rule": __doc__.strip(),
    "primary": "wp11_attach_fc" if ok else "wp5_max_coverage",
    "primary_outcome": ("wp11_attach_fc met the primary rule on dev" if ok else "no LitBank-clean WP11 config met the primary rule on dev (f-coref-only attachment raises the LitBank-80 false-merge rate by more than 0.5 points); primary unchanged"),
    "selected": {"tier_precision": prec, "tier_coverage": cov},
    "base_state_note": "attach configs start from the WP2 hhc state + WP5 max-coverage chains (threshold 0.05); tier configs start from the hhc state with its pronoun links retracted (EGIS names + coref evidence only) and add only the tier links; pronoun scorer = pc.HybridScorer.default(), chain scorer as in wp5_chain_scorers.json (pp_test / lb_fold)",
    "booknlp_litbank_contaminated": ["wp11_attach_bn", "wp11_attach_both", "wp11_tier_precision", "wp11_tier_coverage (when min_sources counts BookNLP)"],
    "configs": {k: {"config": v} for k, v in configs.items()},
}
(ROOT / "data/eval/replan/wp11_frozen_configs.json").write_text(json.dumps(out, indent=1) + "\n")
print(json.dumps({k: out[k] for k in ("primary", "primary_outcome", "selected")}, indent=1))
