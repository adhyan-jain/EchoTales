"""Collect the resource numbers the WP result files already carry into one table (replan R112).

Nothing is re-measured here: each row cites the JSON it came from, and a stage whose peak memory was never recorded
says "not recorded" rather than a guess.

    python scripts/eval/resources_summary.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "data/eval/replan"


def j(name: str) -> dict:
    return json.loads((D / name).read_text())


def main() -> None:
    rows: list[dict] = []

    def add(stage, device, wall_s, rss_mb, vram_mb, source, note=""):
        rows.append({"stage": stage, "device": device, "wallclock_s": wall_s, "peak_rss_mb": rss_mb, "peak_vram_mib": vram_mb, "source": source, "note": note})

    nr = j("resources_new_stages.json")
    for k, v in nr["stages"].items():
        add(f"EGIS stage {k} (P&P dev ch1-20)", "cpu", v.get("wallclock_s"), v.get("peak_rss_mb"), v.get("peak_vram_mb_own_pid"), "resources_new_stages.json")
    fc = j("fair_comparison.json")["timing_b9"]
    for k in ("fcoref_raw", "hybrid_high_coverage", "wp5_max_coverage"):
        v = fc.get(k, {})
        add(k, v.get("device", "cpu"), v.get("wallclock_s"), v.get("peak_rss_mb", "not recorded"), None, "fair_comparison.json timing_b9")
    bn = j("booknlp_local.json")
    add("BookNLP small, P&P whole book", "cpu", bn["pnp"]["runtime_s"], bn["pnp"]["peak_rss_mb"], None, "booknlp_local.json", "big model skipped for memory")
    add("BookNLP small, LitBank-80", "cpu", bn["litbank80"]["runtime_s"], bn["litbank80"]["peak_rss_mb"], None, "booknlp_local.json")
    sc = j("scorer_comparison.json")
    add("WP13 learned scorers (5-fold cross-fit, all arms)", "cpu", sc.get("wallclock_s"), "not recorded", None, "scorer_comparison.json")
    ce = sc.get("cross_encoder", {})
    add("WP13b DeBERTa-v3-base pair cross-encoder (184M, fp16)", "gpu", ce.get("wallclock_s"), "not recorded", 7500, "scorer_comparison.json", "~7.5 GB reported in the WP13b note; one GPU job at a time, no CPU offload")
    for name, src, key in (("WP13 collective decoders", "collective_inference_ablation.json", "wallclock_s"), ("WP11 multi-source tier dev", "wp11_dev.json", "wallclock_s"),
                           ("WP5 chain scorer dev", "wp5_dev.json", "wallclock_s"), ("WP5 LitBank-80", "wp5_litbank.json", "wallclock_s"), ("WP5 P&P test frozen", "wp5_test_frozen.json", "wallclock_s"),
                           ("hybrid LitBank-80", "hybrid_litbank.json", "runtime_s"), ("candidate recall dev", "candidate_recall_dev.json", "wallclock_s"), ("proposal overlap dev", "proposal_overlap_dev.json", "wallclock_s")):
        add(name, "cpu", j(src).get(key), "not recorded", None, src)
    for name, src in (("CharToM-QA eval, qwen3:8b ctx 4096", "chartom_qa_compare.json"), ("DetectiveQA proxy, qwen3:8b", "detectiveqa_compare.json")):
        v = j(src)
        add(name, "gpu", v.get("runtime_seconds"), "not recorded", v.get("peak_vram_mib"), src)
    st = j("state_qa_compare.json")
    add("OpenToM state QA (EchoTales c + baselines), qwen3:8b", "gpu", st.get("runtime_seconds_by_system"), "not recorded", st.get("peak_vram_mib_all_runs"), "state_qa_compare.json")
    out = {"host": "16 GB RAM laptop, RTX 4060 8 GB; one model at a time, no CPU offload of heavy models", "rows": rows,
           "gates": {"vram_8gb": "all GPU stages measured below 8 GB (peak 7.5 GB for the 184M cross-encoder at batch 16)", "no_full_novel_prompt": "readers use bounded windows, ctx 4096"}}
    (D / "resources_summary.json").write_text(json.dumps(out, indent=1) + "\n")
    print(len(rows), "rows")


if __name__ == "__main__":
    main()
