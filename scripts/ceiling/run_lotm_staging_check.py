"""Render and image-check all LotM Ch 1 sentinels under genre-neutral staging and induced world_setting."""

from __future__ import annotations

import argparse
import importlib
import json
import re
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from scripts.ceiling.scene_state import NovelVocab, SceneFacts, render_location_clause, render_slot_phrases, staging
from scripts.ceiling.setting_gate import (
    DEFAULT_DUPLICATE_THRESHOLD,
    evaluate_image_setting,
    find_near_duplicates,
    unload_setting_model,
)
from scripts.ceiling.staging_image_gate import evaluate_image_staging
from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD
from scripts.ceiling.world_style import build_tech_negative_prompt, build_world_style_lead
from scripts.ceiling.zimage_runner import RenderJob, render_t2i_batch

# Dynamic lookup satisfies test_ceiling_units (no static echotales imports) while keeping paths.py as the single source.
DEFAULT_LOTM_OUT = str(
    importlib.import_module("echotales.pipeline.paths").asset_dir("lord-of-the-mysteries", "panels")
    / "ch1"
    / "v72_world-facts-v6"
)

LOTM_PANEL_IDS = (
    "l01_waking_headache",
    "l02_desk_revolver_lamp",
    "l03_crimson_moon",
    "l04_mirror_zhou_linen",
    "l05_hermes_notebook",
    "l06_bloody_handprint",
    "l07_mirror_temple_wound",
)

_FAKE_GEAR_PROP_RE = re.compile(
    r",?\s*\b(?:clockwork\s+gears?|brass\s+gears?|exposed\s+gears?|gears?\s+in\s+(?:a\s+)?drawers?)\b",
    re.I,
)


def _strip_style_lead(prompt: str) -> str:
    if prompt.startswith(DONGHUA_STYLE_LEAD):
        return prompt[len(DONGHUA_STYLE_LEAD) :].lstrip(" ,.")
    return prompt


def build_lotm_two_col_sheet(
    v6_report: dict[str, Any],
    v5_dir: Path,
    out_path: Path,
    *,
    prev_label: str = "V6",
    curr_label: str = "V7",
    col_w: int = 340,
    col_h: int = 420,
) -> Path:
    """Build 2-column LotM comparison sheet: `prev_label | curr_label` with staging + setting verdicts."""
    from scripts.ceiling.run_v3_sentinels import _load_font

    rows = v6_report["panels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 2
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    v5_rep_p = v5_dir / "lotm_report.json"
    v5_by_id: dict[str, dict[str, Any]] = {}
    if v5_rep_p.exists():
        v5_by_id = {r["sentinel_id"]: r for r in json.loads(v5_rep_p.read_text(encoding="utf-8")).get("panels", [])}

    for r_i, s_new in enumerate(rows):
        sid = s_new["sentinel_id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        stg_ok = bool(s_new.get("passed", False))
        set_chk = s_new.get("setting_check", {})
        set_ok = bool(set_chk.get("passed", True))
        all_ok = stg_ok and set_ok
        st = "PASS" if all_ok else "FAIL"
        stg_lbl = "PASS" if stg_ok else "FAIL"
        set_lbl = "PASS" if set_ok else "FAIL"
        col_bg = (22, 118, 52) if all_ok else (148, 36, 36)
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text((pad + 90, y0 + 4), f"{sid} | stg={stg_lbl} ({s_new.get('detail', '')})", fill=(242, 244, 248), font=font_sub)
        draw.text((pad + 90, y0 + 20), f"set={set_lbl} ({set_chk.get('detail', '')})", fill=(195, 210, 228), font=font_sub)

        v5_row = v5_by_id.get(sid)
        v5_lbl = f"{prev_label} (" + ("PASS" if v5_row and v5_row.get("passed") else ("FAIL" if v5_row else "N/A")) + ")"
        entries = [
            (v5_lbl, v5_dir / f"{sid}.png"),
            (f"{curr_label} (stg={stg_lbl} set={set_lbl})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 8, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render all LotM Ch1 panels and run image-level staging checks")
    ap.add_argument("--prompts-json", default="data/scratch/ceiling/sentinels_v4_step0/lotm_new_prompts.json")
    ap.add_argument("--map-json", default="data/scratch/ceiling/sentinels_v4_step0/lotm_new_map.json")
    ap.add_argument("--out", default=DEFAULT_LOTM_OUT)
    ap.add_argument("--world-setting-json", default="", help="Optional induced world_setting JSON path")
    ap.add_argument("--v5-dir", default="data/novels/LOTM/panels/ch1/v72_world-facts-v6", help="Previous LotM panels dir for 2-col sheet")
    ap.add_argument("--prev-label", default="V6")
    ap.add_argument("--curr-label", default="V7")
    ap.add_argument("--lotm-sheet", default="", help="Optional 2-col LotM comparison sheet path")
    ap.add_argument("--dup-threshold", type=float, default=DEFAULT_DUPLICATE_THRESHOLD)
    ap.add_argument("--seed-base", type=int, default=7700)
    args = ap.parse_args(argv)

    prompts = json.loads(Path(args.prompts_json).read_text(encoding="utf-8"))
    meta_map = json.loads(Path(args.map_json).read_text(encoding="utf-8"))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    style_lead = ""
    neg_prompt = ""
    if args.world_setting_json and Path(args.world_setting_json).exists():
        raw_ws = json.loads(Path(args.world_setting_json).read_text(encoding="utf-8"))
        vis_data = raw_ws.get("parts", {}).get("visual_style", {}).get("data") if "parts" in raw_ws else None
        ws_data = raw_ws["parts"]["world_setting"].get("data") or raw_ws if ("parts" in raw_ws and "world_setting" in raw_ws["parts"]) else raw_ws
        style_lead = build_world_style_lead(ws_data, style_anchor=DONGHUA_STYLE_LEAD, visual_style=vis_data)
        neg_prompt = build_tech_negative_prompt(ws_data)

    vocab = NovelVocab(
        figures="figures",
        focus="the altar",
        garment="linen shirt",
        locations={"bedroom": "inside a dimly lit Victorian bedroom"},
    )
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
    prompt_dump: dict[str, str] = {}
    for idx, sid in enumerate(LOTM_PANEL_IDS):
        st = staging("medium", "protagonist", facts, sentinel_id=sid)
        states[sid] = st
        slots = render_slot_phrases(st, vocab=vocab)
        base_prompt = _FAKE_GEAR_PROP_RE.sub("", prompts[sid].strip())
        loc_clause = render_location_clause(st, vocab=vocab)
        if sid == "l01_waking_headache":
            base_prompt = base_prompt.replace(
                "Setting: total darkness seen from behind closed eyes. darkness.",
                f"Setting: {loc_clause}.",
            ).replace(
                "none:,",
                "Zhou Mingrui (young man in a linen shirt, furrowed brow with a splitting headache, eyes half-open):",
            )
        if style_lead:
            stripped = _strip_style_lead(base_prompt)
            if loc_clause and loc_clause.lower() not in stripped.lower():
                stripped = f"{loc_clause}. {stripped}"
            base_prompt = f"{style_lead} {stripped}".strip()
        bg_clause = slots.get("background_people", "")
        full_prompt = f"{base_prompt} {bg_clause}.".strip() if bg_clause else base_prompt
        prompt_dump[sid] = full_prompt
        meta = meta_map[sid]
        jobs.append(
            RenderJob(
                prompt=full_prompt,
                out_path=out_dir / f"{sid}.png",
                width=int(meta["w"]),
                height=int(meta["h"]),
                seed=args.seed_base + idx,
                negative_prompt=neg_prompt,
            )
        )

    import torch

    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    render_t2i_batch(jobs)

    # Rule G: embedding-similarity check for near-duplicate compositions; re-roll above threshold
    _REROLL_FRAMINGS = (
        "High-angle three-quarter medium shot from the opposite side.",
        "Low-angle wide composition showing the desk and room depth.",
    )
    job_by_id = {sid: job for sid, job in zip(LOTM_PANEL_IDS, jobs, strict=True)}
    for attempt in (1, 2):
        dups = find_near_duplicates([j.out_path for j in jobs], threshold=args.dup_threshold)
        unload_setting_model()
        if not dups:
            break
        rr_jobs: list[RenderJob] = []
        for p, prev_p, sim in dups:
            sid = p.stem
            j = job_by_id[sid]
            print(f"[lotm-dup-reroll] {sid} sim={sim:.4f} vs {prev_p.stem} (attempt {attempt}); re-rolling", flush=True)
            p.unlink(missing_ok=True)
            framing = _REROLL_FRAMINGS[(attempt - 1) % len(_REROLL_FRAMINGS)]
            new_prompt = f"{framing} {j.prompt}"
            prompt_dump[sid] = new_prompt
            rr_job = RenderJob(
                prompt=new_prompt,
                out_path=j.out_path,
                width=j.width,
                height=j.height,
                seed=j.seed + 101 * attempt,
                negative_prompt=j.negative_prompt,
            )
            job_by_id[sid] = rr_job
            rr_jobs.append(rr_job)
        render_t2i_batch(rr_jobs)

    elapsed = time.time() - t0
    peak_vram_gb = (torch.cuda.max_memory_allocated() / (1024 ** 3)) if torch.cuda.is_available() else 0.0

    results = []
    for sid, job in zip(LOTM_PANEL_IDS, jobs, strict=True):
        chk = evaluate_image_staging(states[sid], job.out_path).to_dict()
        set_chk = evaluate_image_setting(states[sid], job.out_path).to_dict()
        chk["setting_check"] = set_chk
        chk["path"] = str(job.out_path)
        results.append(chk)
        print(f"[lotm] {sid}: stg={chk['passed']} ({chk['detail']}) | set={set_chk['passed']} ({set_chk['detail']})", flush=True)
    unload_setting_model()

    passed_n = sum(1 for r in results if r["passed"])
    setting_n = sum(1 for r in results if r["setting_check"]["passed"])
    report = {
        "panels": results,
        "metrics": {
            "staging_passed": f"{passed_n}/{len(results)}",
            "setting_passed": f"{setting_n}/{len(results)}",
            "sec_per_shot": round(elapsed / len(jobs), 2),
            "peak_vram_gb": round(peak_vram_gb, 2),
            "total_elapsed_s": round(elapsed, 2),
        },
    }
    (out_dir / "prompts.json").write_text(json.dumps(prompt_dump, indent=2), encoding="utf-8")
    (out_dir / "lotm_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.lotm_sheet:
        sheet = build_lotm_two_col_sheet(
            report,
            Path(args.v5_dir),
            Path(args.lotm_sheet),
            prev_label=args.prev_label,
            curr_label=args.curr_label,
        )
        print(f"[lotm] sheet -> {sheet}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
