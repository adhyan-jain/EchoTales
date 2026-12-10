"""WP11 dev tuning (P&P dev ch 1-20 + the 80 exposed LitBank docs), all through the fair harness (headline shared-person view).

Measures: (a) chain-nominal attachment variants on top of the WP5 max-coverage state; (b) the multi-source
high-confidence pronoun tier (>= k of discourse / f-coref / BookNLP agree and the checker passes) on the retracted
(EGIS-names-only) state, as the *marginal* exact pairwise false-merge rate of the promoted links against the R032
target of < 2%. Writes data/eval/replan/wp11_dev.json; picks nothing (wp11_freeze.py reads it).

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp11_dev.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp11_lib as w  # noqa: E402

OUT = ROOT / "data/eval/replan/wp11_dev.json"
WP5_MAX = 0.05  # wp5_frozen_configs.json wp5_max_coverage threshold
TIER_THR = [0.0, 0.15, 0.3, 0.5, 0.7, 0.85]

CFGS: dict[str, dict] = {
    "hhc": {"base": "hhc"},
    "none": {"base": "none"},
    "wp5max": {"base": "hhc", "chains": WP5_MAX},
    "wp5max_attach_fc": {"base": "hhc", "chains": WP5_MAX, "attach": {"sources": ["fcoref"], "min_sources": 1}},
    "wp5max_attach_bn": {"base": "hhc", "chains": WP5_MAX, "attach": {"sources": ["booknlp"], "min_sources": 1}},
    "wp5max_attach_either": {"base": "hhc", "chains": WP5_MAX, "attach": {"sources": ["fcoref", "booknlp"], "min_sources": 1}},
    "wp5max_attach_both": {"base": "hhc", "chains": WP5_MAX, "attach": {"sources": ["fcoref", "booknlp"], "min_sources": 2}},
    "hhc_attach_either": {"base": "hhc", "attach": {"sources": ["fcoref", "booknlp"], "min_sources": 1}},
}
for k in (1, 2, 3):
    for t in TIER_THR:
        CFGS[f"tier_k{k}_p{t}"] = {"base": "none", "tier": {"min_sources": k, "thr": t}}


def main() -> None:
    t0 = time.perf_counter()
    res: dict = {"label": "dev: P&P ch1-20 (tuning split) + LitBank-80 i%5!=0 (EGIS-tuned, exposed); LitBank pronoun scorer fixed (not fitted on LitBank), chain scorer cross-fitted by doc parity", "datasets": {}}
    for kind in ("pp_dev", "lb"):
        ds = w.Dataset(kind).build()
        ds.load()
        print(kind, "loaded", f"{time.perf_counter() - t0:.0f}s", flush=True)
        for name, cfg in CFGS.items():
            ds.score(name, cfg)
            print(kind, name, {k: ds.results[name][k] for k in ("LEA_F1", "false_merge_per_100_pred_links", "pred_links", "linking_coverage_pct")}, f"{time.perf_counter() - t0:.0f}s", flush=True)
        marg = {n: ds.marginal(n, "none") for n in CFGS if n.startswith("tier_")}
        marg.update({n: ds.marginal(n, "wp5max") for n in CFGS if "attach" in n and n.startswith("wp5max_")})
        marg["hhc_attach_either"] = ds.marginal("hhc_attach_either", "hhc")
        marg["hhc_vs_none"] = ds.marginal("hhc", "none")
        res["datasets"][kind] = {"results": ds.results, "marginal": marg, "headline_view": ds.run.headline}
        OUT.write_text(json.dumps(res, indent=1) + "\n")
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
