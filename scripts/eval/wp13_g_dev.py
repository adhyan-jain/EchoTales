"""WP13 Phase G dev: scorer comparison on P&P dev ch 1-20 + LitBank-80 (both EGIS-tuned), 5-fold grouped cross-fit.

Arms: current (fixed logistic, as shipped; in-sample on P&P dev, said so), logistic_base (same features, refit
cross-fitted), logistic_packet, gbdt_packet. The text cross-encoder arm is run by wp13_g_xenc.py only when the GPU gate
passes; this script records its status. Writes data/eval/replan/scorer_comparison.json (dev section).

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp13_g_dev.py
"""

from __future__ import annotations

import json
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp13_lib as L  # noqa: E402,N812

OUT = ROOT / "data/eval/replan/scorer_comparison.json"
XENC = {"status": "not attempted",
        "reason": "two blockers, checked 2026-12-10: (1) microsoft/deberta-v3-base is NOT in the local HF cache as weights: the snapshot holds config.json, "
                  "spm.model and tokenizer_config.json only (no safetensors/bin), so the plan's 'locally cached' premise is false and fetching it was not done "
                  "without the owner; (2) the GPU gate (>= 5 GB free) failed on every poll: ollama (qwen3:8b, another agent) held 5.5 GB, 2.4 GB free.",
        "to_run": "download microsoft/deberta-v3-base (MIT, 184M), wait for >= 5 GB free, fine-tune on the same grouped folds (rows are cached in data/scratch/replan/wp13/rows_*.pkl)"}
ADJ = {"status": "not attempted",
       "reason": "the gate was 'a clear ambiguous high-impact band the cheaper scorers leave'. None exists: no learned arm has a separable DIFFERENT region "
                 "(no threshold below which >= 30 mentions are <= 10% positive) and the SAME region reaches 90% precision on only 5-8% of mentions, so the "
                 "residue is most of the 7.3k labelled mentions, not a bounded band, and the best arm gains only +0.02 AUC over the shipped scorer. "
                 "An 8B pass over that residue at ctx 4096 is not a residue pass, and the GPU was held by another job."}
CH_THR = 0.05  # wp5_max_coverage chain threshold, the primary stack's chain layer


def summarise(name: str, rows, probs, ref_cov: dict[str, float]) -> dict:
    res: dict = {}
    for ds_kind, sel in (("pooled", lambda r: True), ("pp_dev", lambda r: r["ds"] == "pp_dev"), ("lb", lambda r: r["ds"] == "lb")):
        idx = [i for i, r in enumerate(rows) if sel(r)]
        rs = [rows[i] for i in idx]
        ps = [probs[i] for i in idx]
        picks = L.mention_picks(rs, ps)
        cand_pairs = [(r["label"], p) for r, p in zip(rs, ps, strict=True) if r["label"] is not None]
        d: dict = {"labelled_candidates": len(cand_pairs), "labelled_mentions": len(picks),
                   "unlabelled_candidates": sum(1 for r in rs if r["label"] is None),
                   "auc": L.auc(rs, ps), "ece_candidates": L.ece(cand_pairs),
                   "ece_picks": L.ece([(r["label"], p) for r, p in picks])}
        if picks:
            d["at_hhc_thr_0.15"] = L.decision_at(picks, L.HHC_THR)
            tgt = ref_cov[ds_kind]
            d["matched_coverage_to_current"] = {"target_coverage_pct": tgt, **L.decision_at(picks, L.thr_for_coverage(picks, tgt))}
            d["at_coverage"] = {str(c): L.decision_at(picks, L.thr_for_coverage(picks, c)) for c in (10, 25, 50, 75)}
            for p_t in (80, 90, 95):
                ok = [t for t in sorted({round(p, 3) for _r, p in picks}) if (a := L.decision_at(picks, t))["accepted"] >= 30 and (a["precision_pct"] or 0) >= p_t]
                d[f"max_coverage_at_precision_{p_t}"] = L.decision_at(picks, ok[0]) if ok else None
        res[ds_kind] = d
    return res


def bands(rows, probs) -> dict:
    picks = L.mention_picks(rows, probs)
    ts = sorted({round(p, 3) for _r, p in picks})
    hi = next((t for t in ts if (a := L.decision_at(picks, t))["accepted"] >= 30 and (a["precision_pct"] or 0) >= 90), None)
    lo = None
    for t in ts:
        below = [(r, p) for r, p in picks if p < t]
        if len(below) >= 30 and sum(r["label"] for r, _ in below) / len(below) <= 0.10:
            lo = t
    if hi is None or lo is None or lo >= hi:
        return {"hi_same": hi, "lo_different": lo, "note": "no separated band"}
    mid = [(r, p) for r, p in picks if lo <= p < hi]
    pos = sum(r["label"] for r, _ in mid)
    return {"hi_same": hi, "lo_different": lo, "same_pct": round(100 * sum(p >= hi for _r, p in picks) / len(picks), 2),
            "different_pct": round(100 * sum(p < lo for _r, p in picks) / len(picks), 2),
            "unresolved_pct": round(100 * len(mid) / len(picks), 2), "unresolved_mentions": len(mid),
            "unresolved_positive_rate_pct": round(100 * pos / len(mid), 2) if mid else None,
            "unresolved_false_pairs_if_linked": sum(r["false_pairs"] for r, _ in mid if r["label"] == 0)}


def main() -> None:
    t0 = time.perf_counter()
    dsets, rows = {}, []
    for kind in ("pp_dev", "lb"):
        ds, r = L.build_rows(kind)
        dsets[kind] = ds
        rows.extend(r)
        print(kind, "rows", len(r), "labelled", sum(1 for x in r if x["label"] is not None), f"{time.perf_counter() - t0:.0f}s", flush=True)
    probs, models = L.crossfit(rows)
    fold = L.fold_of_group(rows)
    # reference coverage: what the shipped scorer accepts at its frozen hhc threshold, per slice
    ref = {}
    for k, sel in (("pooled", None), ("pp_dev", "pp_dev"), ("lb", "lb")):
        idx = [i for i, r in enumerate(rows) if sel is None or r["ds"] == sel]
        picks = L.mention_picks([rows[i] for i in idx], [probs["current"][i] for i in idx])
        ref[k] = L.decision_at(picks, L.HHC_THR)["coverage_pct"]
    res: dict = {"label": "Phase G dev: P&P ch1-20 + LitBank-80 (i%5!=0), both EGIS-tuned; grouped 5-fold cross-fit (P&P by chapter, LitBank by document). "
                          "`current` is the shipped fixed logistic fitted on all P&P dev, so it is in-sample on P&P dev (favours it).",
                 "git_sha": L.git_sha(), "label_rule": L.__doc__.split("\n\n")[1], "models": {}, "reference_coverage_pct_current_at_0.15": ref}
    for name in probs:
        res["models"][name] = {"metrics": summarise(name, rows, probs[name], ref), "bands": bands(rows, probs[name])}
        print(name, json.dumps(res["models"][name]["metrics"]["pooled"]["matched_coverage_to_current"]), flush=True)
    (L.WORK / "g_dev_probs.pkl").write_bytes(pickle.dumps({"probs": probs}))

    # harness-level LEA / exact false merges through the real write path, on the same cross-fit models
    chain_thr = CH_THR
    harness: dict = {}
    for kind, ds in dsets.items():
        harness[kind] = {}
        ds.run  # noqa: B018
        base_cfgs = {"wp5max_reference": {"base": "hhc", "chains": chain_thr}}
        for n, c in base_cfgs.items():
            harness[kind][n] = ds.score(n, c)
        pooled_picks = {m: L.mention_picks(rows, probs[m]) for m in probs}
        for m in probs:
            thr_cov = L.thr_for_coverage(pooled_picks[m], ref["pooled"]) if m != "current" else L.HHC_THR
            cfg = {"base": "none", "tier": {"min_sources": 1, "thr": round(thr_cov, 4)}, "chains": chain_thr}
            if kind == "pp_dev":
                fs = L.FoldScorer(models[m], fold, "pp_dev")
                units = L.units_of(ds, cfg, lambda _d, fs=fs: fs)
            else:
                units = L.units_of(ds, cfg, lambda d, m=m: models[m][L.fold_get(fold, f"lb:{d.uid}")])
            harness[kind][f"G_{m}"] = L.score_units(ds, f"G_{m}", units, cfg)
            print(kind, m, {k: harness[kind][f"G_{m}"][k] for k in ("LEA_F1", "false_merge_per_100_pred_links", "pred_links")}, f"{time.perf_counter() - t0:.0f}s", flush=True)
    res["harness_dev"] = harness
    res["thresholds_at_matched_coverage"] = {m: round(L.thr_for_coverage(L.mention_picks(rows, probs[m]), ref["pooled"]), 4) for m in probs if m != "current"}
    res["cross_encoder"] = XENC
    res["llm_adjudicator"] = ADJ
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    L.dump(OUT, res)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
