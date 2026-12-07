"""Render and image-check 4 LotM Ch 1 panels under genre-neutral staging (D74 two-genre check)."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from scripts.ceiling.scene_state import NovelVocab, SceneFacts, render_slot_phrases, staging
from scripts.ceiling.staging_image_gate import evaluate_image_staging
from scripts.ceiling.zimage_runner import RenderJob, render_t2i_batch

LOTM_PANEL_IDS = (
    "l01_waking_headache",
    "l04_mirror_zhou_linen",
    "l05_hermes_notebook",
    "l07_mirror_temple_wound",
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render 4 LotM Ch1 panels and run image-level staging checks")
    ap.add_argument("--prompts-json", default="data/scratch/ceiling/sentinels_v4_step0/lotm_new_prompts.json")
    ap.add_argument("--map-json", default="data/scratch/ceiling/sentinels_v4_step0/lotm_new_map.json")
    ap.add_argument("--out", default="data/scratch/ceiling/sentinels_v5_lotm")
    ap.add_argument("--seed-base", type=int, default=7700)
    args = ap.parse_args(argv)

    prompts = json.loads(Path(args.prompts_json).read_text(encoding="utf-8"))
    meta_map = json.loads(Path(args.map_json).read_text(encoding="utf-8"))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    vocab = NovelVocab(figures="figures", focus="the altar", garment="linen shirt")
    facts = SceneFacts(
        scene_id="lotm_ch01",
        time_of_day="night",
        scene_population="solo",
        arrangement="none",
        body_state="unharmed",
        location_id="bedroom",
    )

    jobs: list[RenderJob] = []
    states: dict[str, Any] = {}
    for idx, sid in enumerate(LOTM_PANEL_IDS):
        st = staging("medium", "protagonist", facts, sentinel_id=sid)
        states[sid] = st
        slots = render_slot_phrases(st, vocab=vocab)
        base_prompt = prompts[sid].strip()
        bg_clause = slots.get("background_people", "")
        full_prompt = f"{base_prompt} {bg_clause}.".strip() if bg_clause else base_prompt
        meta = meta_map[sid]
        jobs.append(
            RenderJob(
                prompt=full_prompt,
                out_path=out_dir / f"{sid}.png",
                width=int(meta["w"]),
                height=int(meta["h"]),
                seed=args.seed_base + idx,
            )
        )

    import torch

    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    render_t2i_batch(jobs)
    elapsed = time.time() - t0
    peak_vram_gb = (torch.cuda.max_memory_allocated() / (1024 ** 3)) if torch.cuda.is_available() else 0.0

    results = []
    for sid, job in zip(LOTM_PANEL_IDS, jobs, strict=True):
        chk = evaluate_image_staging(states[sid], job.out_path).to_dict()
        chk["path"] = str(job.out_path)
        results.append(chk)
        print(f"[lotm] {sid}: passed={chk['passed']} ({chk['detail']})", flush=True)

    report = {
        "panels": results,
        "metrics": {
            "sec_per_shot": round(elapsed / len(jobs), 2),
            "peak_vram_gb": round(peak_vram_gb, 2),
            "total_elapsed_s": round(elapsed, 2),
        },
    }
    (out_dir / "lotm_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
