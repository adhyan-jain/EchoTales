"""Re-plan combined evaluation: 14 RI + 7 LotM sentinels x 3 seeds, OFF (StyleLock baseline) vs REPLAN (ECHOTALES_REPLAN=1).

Subcommands:
  prompts   Compile ECHOTALES_REPLAN=1 prompts and write data/diagnostic/Replan_prompts.jsonl.
  render    Render REPLAN arm via Z-Image-Turbo Q4_K_M (no refine, no CPU offload); reuses StyleLock OFF frames.
  blind     Build shuffled 3x3 blind sheets (RP001..RP126), Replan_owner_form.md, and Replan_blind_key.json.
  metrics   Compute YOLO face/person count vs sentinel intended range (num/den per arm) and write Replan_report.md.
"""

from __future__ import annotations

import argparse
import dataclasses
import gc
import json
import os
import random
import time
from collections import Counter
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from scripts.diagnostic import gate_calibrate as gc_cal
from scripts.diagnostic import part_c4 as c4
from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT

SL_OFF_DIR = ROOT / "data/scratch/diagnostic/style_lock/raw/OFF"
SL_RUN_LOG = ROOT / "data/scratch/diagnostic/style_lock/run_log.jsonl"
RP_DIR = ROOT / "data/scratch/diagnostic/replan"
RUN_LOG = RP_DIR / "run_log.jsonl"
PROMPTS_JSONL = OUT / "Replan_prompts.jsonl"
CAST_V2_PICKS = ROOT / "data/scratch/ceiling/cast_v2/picks.json"

V4 = ROOT / "data/scratch/ceiling/sentinels_v4_step0"
LOTM_MAP = V4 / "lotm_new_map.json"
LOTM_CAPTURE = V4 / "lotm_new_capture.json"
LOTM_BD_DIR = ROOT / "data/scratch/ceiling/chapter_bd/lotm_ch01"
LOTM_SUITE_REPORT = ROOT / "data/scratch/ceiling/auto_suite_m16b/autonomous_suite_report.json"
LOTM_FACTS = ROOT / "data/scratch/ceiling/auto_suite_m16b/lotm_ch01_full/world_facts.json"
LOTM_DB = ROOT / "data/db/lord-of-the-mysteries.db"

SEEDS = (0, 1, 2)
LOTM_SEED0 = 7201
ARMS = ("OFF", "REPLAN")


def raw_path(arm: str, book: str, sid: str, k: int) -> Path:
    if arm == "OFF":
        return SL_OFF_DIR / book / f"{sid}_s{k}.png"
    return RP_DIR / "raw" / arm / book / f"{sid}_s{k}.png"


def _log(rec: dict[str, Any]) -> None:
    RP_DIR.mkdir(parents=True, exist_ok=True)
    rec["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[replan]", rec, flush=True)


def _compile_ri_replan_prompts() -> dict[str, str]:
    import scripts.ceiling.world_director as wd

    orig = wd.WorldBible

    def with_lead(**kw: Any) -> Any:
        wb = orig(**kw)
        if not wb.style_lead:
            wb = dataclasses.replace(wb, style_lead=wd.WORLD_STYLE_LEAD)
        return wb

    wd.WorldBible = with_lead  # type: ignore[assignment,misc]
    try:
        comp = c4.compile_all()
    finally:
        wd.WorldBible = orig  # type: ignore[assignment,misc]
    return {sid: comp[sid]["prompt"] for sid in d.SID_ORDER}


def _compile_lotm_replan_prompts() -> dict[str, str]:
    from scripts.ceiling import auto_panel_engine as eng
    from scripts.ceiling.world_director import DONGHUA_STYLE_LEAD, LOTM_PALETTE, WorldBible
    from scripts.ceiling.world_state import Fact, clean_facts

    bd_paths = sorted(LOTM_BD_DIR.glob("w*.json"))
    breakdowns = [json.loads(p.read_text(encoding="utf-8")) for p in bd_paths]
    facts = [Fact(**f) for f in json.loads(LOTM_FACTS.read_text(encoding="utf-8"))]
    labels = Counter(
        n.get("label", "")
        for b in breakdowns
        for n in b.get("participants", {}).get("named", [])
        if not n.get("referenced_only")
    )
    facts = clean_facts(
        facts,
        [sp.get("span_text", "") for b in breakdowns for sp in b.get("figurative_spans", [])],
        labels.most_common(1)[0][0] if labels else "",
    )
    suite_entry = json.loads(LOTM_SUITE_REPORT.read_text(encoding="utf-8"))[0]
    wb = dataclasses.replace(
        WorldBible(**suite_entry["world_bible_full"]),
        style_lead=f"{DONGHUA_STYLE_LEAD} {LOTM_PALETTE}",
        cinematic=True,
    )
    bd_by_scene = {str(bd.get("scene_id", "")): bd for bd in breakdowns}
    cap = json.loads(LOTM_CAPTURE.read_text(encoding="utf-8"))
    lm_m = json.loads(LOTM_MAP.read_text(encoding="utf-8"))

    out: dict[str, str] = {}
    for sid, meta in lm_m.items():
        hits = [r for r in cap if r["panel_id"] == meta["panel_id"] and r["beat_blocks"] == meta["beat_blocks"]]
        if len(hits) != 1:
            raise RuntimeError(f"Expected 1 capture match for {sid}, got {len(hits)}")
        rec = hits[0]
        bd = bd_by_scene[rec["scene"]]
        traits = eng.merge_fact_cues(
            eng.mark_multi_epoch(eng.extract_canon_cast_traits(LOTM_DB, "lord-of-the-mysteries", None, bd), breakdowns),
            facts,
            window=eng.scene_window(bd),
        )
        forb = tuple(str(m.get("item", "")).strip() for m in bd.get("must_not_show", []) if str(m.get("item", "")).strip())
        spec = eng.AutoPanelSpec(**rec["spec"])
        out[sid] = eng.compile_autonomous_prompt(spec, wb, traits, forbidden_items=forb)
    return out


def _build_replan_jobs() -> list[tuple[str, str, int, str, tuple[int, int], int]]:
    os.environ["ECHOTALES_REPLAN"] = "1"
    ri_prompts = _compile_ri_replan_prompts()
    lotm_prompts = _compile_lotm_replan_prompts()
    lm_m = json.loads(LOTM_MAP.read_text(encoding="utf-8"))

    jobs: list[tuple[str, str, int, str, tuple[int, int], int]] = []
    for k in SEEDS:
        for sid in d.SID_ORDER:
            jobs.append(("ri", sid, k, ri_prompts[sid], d.D1_PLAN[sid]["wh"], d.cand_seed(sid, k)))
        for idx, (sid, meta) in enumerate(lm_m.items()):
            jobs.append(("lotm", sid, k, lotm_prompts[sid], (int(meta["w"]), int(meta["h"])), LOTM_SEED0 + idx + k * 100))
    return jobs


def _write_prompts_jsonl(jobs: list[tuple[str, str, int, str, tuple[int, int], int]]) -> None:
    lines: list[str] = []
    for book, sid, k, prompt, _wh, seed in jobs:
        rec = {
            "frame_id": f"{book}_{sid}_s{k}",
            "book": book,
            "sentinel": sid,
            "seed_k": k,
            "seed": seed,
            "prompt": prompt,
            "word_count": len(prompt.split()),
        }
        lines.append(json.dumps(rec, ensure_ascii=False))
    PROMPTS_JSONL.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[replan] wrote {len(lines)} prompt records -> {PROMPTS_JSONL}", flush=True)


def cmd_prompts(_args: argparse.Namespace) -> None:
    jobs = _build_replan_jobs()
    _write_prompts_jsonl(jobs)


def build_ri_detail_jobs(
    ri_items: list[tuple[str, str, int, str, tuple[int, int], int, Path, Path]],
    *,
    picks: dict[str, Path],
    anchor_boxes: dict[str, tuple[int, int, int, int] | None],
) -> list[Any]:
    """Build v3 anchor-conditioned DetailJobs for RI frames; copy unanchored/skipped frames as-is."""
    from scripts.ceiling import run_v3_sentinels as v3
    from scripts.ceiling.world_director import build_v3_sentinels

    v3_by_sid = {sp.sentinel_id: sp for sp in build_v3_sentinels()}
    det_jobs: list[Any] = []
    for _book, sid, _k, prompt, _wh, seed, pre_p, out_p in ri_items:
        if out_p.exists():
            continue
        sp = v3_by_sid[sid]
        job = v3.build_face_detail_job(
            pre_p,
            out_p,
            seed=int(seed) + 500,
            fallback_prompt=prompt,
            char_key=sp.char_key,
            anchor_char_key=sp.anchor_char_key,
            time_grade=sp.time_grade,
            picks=picks,
            anchor_boxes=anchor_boxes,
            skip_face_detail=sp.skip_face_detail,
        )
        if job is None:
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_bytes(pre_p.read_bytes())
            continue
        det_jobs.append(job)
    return det_jobs


def cmd_render(_args: argparse.Namespace) -> None:
    import torch
    from diffusers import ZImagePipeline

    from scripts.ceiling import auto_panel_engine as eng
    from scripts.ceiling import run_v3_sentinels as v3
    from scripts.ceiling import zimage_runner as zr

    # Verify all 63 baseline OFF frames exist before rendering.
    lm_m = json.loads(LOTM_MAP.read_text(encoding="utf-8"))
    for k in SEEDS:
        for sid in d.SID_ORDER:
            p = raw_path("OFF", "ri", sid, k)
            if not p.exists():
                raise SystemExit(f"missing baseline OFF frame: {p}")
        for sid in lm_m:
            p = raw_path("OFF", "lotm", sid, k)
            if not p.exists():
                raise SystemExit(f"missing baseline OFF frame: {p}")

    zr.TRANSFORMER_FILE = "gguf/z-image-turbo-Q4_K_M.gguf"
    all_jobs = _build_replan_jobs()
    _write_prompts_jsonl(all_jobs)
    eng._unload_ollama()

    pre_dir = RP_DIR / "raw" / "REPLAN_pre_detail" / "ri"
    todo = [j for j in all_jobs if not raw_path("REPLAN", j[0], j[1], j[2]).exists()]
    if not todo:
        print("[replan] arm REPLAN: nothing to do", flush=True)
        return

    t2i_todo = [
        j for j in todo
        if j[0] != "ri" or not (pre_dir / f"{j[1]}_s{j[2]}.png").exists()
    ]
    if t2i_todo:
        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        embeds = zr.encode_prompts([j[3] for j in t2i_todo])
        _log({
            "arm": "REPLAN",
            "phase": "encode",
            "n": len(t2i_todo),
            "seconds": round(time.time() - t0, 1),
            "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
            "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        })

        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        transformer, vae, scheduler = zr._load_transformer_and_vae(zr.model_dir())
        _log({
            "arm": "REPLAN",
            "phase": "load",
            "seconds": round(time.time() - t0, 1),
            "alloc_gib": round(torch.cuda.memory_allocated() / 2**30, 2),
            "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        })
        pipe = ZImagePipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

        for i, ((book, sid, k, _pr, (w, h), seed), emb) in enumerate(zip(t2i_todo, embeds, strict=True), 1):
            torch.cuda.reset_peak_memory_stats()
            t0 = time.time()
            img = pipe(
                prompt_embeds=[emb.to("cuda")],
                height=max(256, h // 16 * 16),
                width=max(256, w // 16 * 16),
                num_inference_steps=zr.STEPS,
                guidance_scale=zr.GUIDANCE,
                generator=torch.Generator("cuda").manual_seed(int(seed)),
            ).images[0]
            out_p = (pre_dir / f"{sid}_s{k}.png") if book == "ri" else raw_path("REPLAN", book, sid, k)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img.save(out_p)
            _log({
                "arm": "REPLAN",
                "book": book,
                "phase": "image",
                "sid": sid,
                "k": k,
                "seconds": round(time.time() - t0, 2),
                "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
                "i": f"{i}/{len(t2i_todo)}",
            })

        del pipe, transformer, vae
        gc.collect()
        torch.cuda.empty_cache()

    # Apply v3 anchor face detailer to RI frames using cast_v2/picks.json; LotM has no picks and stays unanchored.
    ri_items = [
        (book, sid, k, pr, wh, seed, pre_dir / f"{sid}_s{k}.png", raw_path("REPLAN", book, sid, k))
        for book, sid, k, pr, wh, seed in todo
        if book == "ri"
    ]
    if ri_items:
        picks, anchor_boxes = v3.load_anchor_picks(CAST_V2_PICKS)
        det_jobs = build_ri_detail_jobs(ri_items, picks=picks, anchor_boxes=anchor_boxes)
        if det_jobs:
            torch.cuda.reset_peak_memory_stats()
            t0 = time.time()
            v3.render_face_detail_batch(det_jobs)
            _log({
                "arm": "REPLAN",
                "book": "ri",
                "phase": "face_detail",
                "n": len(det_jobs),
                "seconds": round(time.time() - t0, 1),
                "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
            })
        print("[replan] LotM has no cast_v2 picks: left unanchored", flush=True)


def _frame_manifest() -> list[tuple[str, str, str, int, Path]]:
    lm_m = json.loads(LOTM_MAP.read_text(encoding="utf-8"))
    items: list[tuple[str, str, str, int, Path]] = []
    for arm in ARMS:
        for k in SEEDS:
            for sid in d.SID_ORDER:
                p = raw_path(arm, "ri", sid, k)
                if not p.exists():
                    raise SystemExit(f"missing rendered frame: {p}")
                items.append((arm, "ri", sid, k, p))
            for sid in lm_m:
                p = raw_path(arm, "lotm", sid, k)
                if not p.exists():
                    raise SystemExit(f"missing rendered frame: {p}")
                items.append((arm, "lotm", sid, k, p))
    return items


def cmd_blind(_args: argparse.Namespace) -> None:
    items = _frame_manifest()
    rng = random.Random(20261207)
    rng.shuffle(items)

    cols, rows_per_sheet = 3, 3
    per_sheet = cols * rows_per_sheet
    cell = (320, 384)
    cap, pad = 26, 8
    f = d.font(14)

    key: dict[str, dict[str, Any]] = {}
    form_lines = [
        "# Re-plan Owner Review Form (Blind)",
        "",
        "Review `data/diagnostic/Replan_sheet_01.png` through `Replan_sheet_14.png`.",
        "Each 3x3 sheet shows 9 tiles with tile IDs only (`RP001`..`RP126`).",
        "Score each tile: `P/F` (P = usable, F = fail), `look 1-5`, and the 6 owner-defect checks (`Y/N` or `n/a`):",
        "`right people count`, `staging right` (e.g. kneeling to tablets not to living elders), `age right`, `no blood/tatter without cause`, `hands right`, `distinct faces in groups`.",
        "",
        "| tile | sheet | P/F | look 1-5 | right people count | staging right | age right | no blood/tatter without cause | hands right | distinct faces in groups | note |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]

    for s_idx in range(0, len(items), per_sheet):
        chunk = items[s_idx:s_idx + per_sheet]
        sheet_num = s_idx // per_sheet + 1
        sheet_name = f"Replan_sheet_{sheet_num:02d}.png"
        W = pad + cols * (cell[0] + pad)
        H = pad + rows_per_sheet * (cell[1] + cap + pad)
        canvas = Image.new("RGB", (W, H), (18, 20, 24))
        dr = ImageDraw.Draw(canvas)

        for t_idx, (arm, book, sid, k, p) in enumerate(chunk):
            tile_num = s_idx + t_idx + 1
            tile_id = f"RP{tile_num:03d}"
            r, c = divmod(t_idx, cols)
            x = pad + c * (cell[0] + pad)
            y = pad + r * (cell[1] + cap + pad)
            dr.rectangle([x, y, x + cell[0], y + cap + cell[1]], fill=(44, 48, 56))
            dr.text((x + 6, y + 4), tile_id, fill=(240, 244, 248), font=f)
            with Image.open(p) as im:
                fit = ImageOps.contain(im.convert("RGB"), (cell[0] - 4, cell[1] - 4))
            canvas.paste(fit, (x + 2 + (cell[0] - 4 - fit.width) // 2, y + cap + 2 + (cell[1] - 4 - fit.height) // 2))

            key[tile_id] = {
                "arm": arm,
                "book": book,
                "sid": sid,
                "seed_k": k,
                "sheet": sheet_name,
                "file": str(p.relative_to(ROOT)),
            }
            form_lines.append(f"| {tile_id} | {sheet_name} | | | | | | | | | |")

        canvas.save(OUT / sheet_name)

    (OUT / "Replan_owner_form.md").write_text("\n".join(form_lines) + "\n", encoding="utf-8")
    (OUT / "Replan_blind_key.json").write_text(
        json.dumps({"n_tiles": len(key), "seed": 20261207, "key": key}, indent=1),
        encoding="utf-8",
    )
    print(f"[replan] wrote {(len(items) + per_sheet - 1) // per_sheet} sheets, {len(key)} tiles", flush=True)


def _arm_timing(arm: str, manifest_keys: set[tuple[str, str, int]] | None = None) -> dict[str, Any]:
    log_p = SL_RUN_LOG if arm == "OFF" else RUN_LOG
    recs = [json.loads(x) for x in log_p.read_text(encoding="utf-8").splitlines() if x.strip()] if log_p.exists() else []
    by_key: dict[tuple[str, str, int], dict[str, Any]] = {}
    for r in recs:
        if r.get("arm") != arm or r.get("phase") != "image" or "k" not in r:
            continue
        key = (str(r.get("book", "")), str(r.get("sid", "")), int(r["k"]))
        if manifest_keys is not None and key not in manifest_keys:
            continue
        by_key[key] = r
    imgs = list(by_key.values())
    secs = sorted(float(r["seconds"]) for r in imgs)
    if not secs:
        return {"n": 0}
    return {
        "n": len(secs),
        "mean_s": round(sum(secs) / len(secs), 2),
        "median_s": round(secs[len(secs) // 2], 2),
        "peak_alloc_gib": max(float(r["peak_alloc_gib"]) for r in imgs),
        "peak_reserved_gib": max(float(r["peak_reserved_gib"]) for r in imgs),
    }


def cmd_metrics(_args: argparse.Namespace) -> None:
    from scripts.ceiling.ccip_utils import detect_faces

    items = _frame_manifest()
    summary: dict[str, Any] = {"arms": {}}

    for arm in ARMS:
        by_book: dict[str, dict[str, int]] = {
            "ri": {"pass_num": 0, "eligible_den": 0, "total_frames": 0},
            "lotm": {"pass_num": 0, "eligible_den": 0, "total_frames": 0},
        }
        arm_items = [x for x in items if x[0] == arm]
        for _arm, book, sid, _k, p in arm_items:
            by_book[book]["total_frames"] += 1
            faces = detect_faces(p)
            ok = gc_cal.check_people_count(sid, len(faces))
            if ok is not None:
                by_book[book]["eligible_den"] += 1
                if ok:
                    by_book[book]["pass_num"] += 1
        total_num = by_book["ri"]["pass_num"] + by_book["lotm"]["pass_num"]
        total_den = by_book["ri"]["eligible_den"] + by_book["lotm"]["eligible_den"]
        manifest_keys = {(book, sid, k) for _arm, book, sid, k, _p in arm_items}
        summary["arms"][arm] = {
            "yolo_count_pass_num": total_num,
            "yolo_count_eligible_den": total_den,
            "total_frames": len(arm_items),
            "by_book": by_book,
            "timing": _arm_timing(arm, manifest_keys),
        }

    (OUT / "Replan_metrics.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")

    off_t = summary["arms"]["OFF"]["timing"]
    rep_t = summary["arms"]["REPLAN"]["timing"]
    lines = [
        "# Re-plan Combined Evaluation (ECHOTALES_REPLAN=1)",
        "",
        "## Model Table",
        "| model | params | VRAM | licence | local |",
        "|---|---|---|---|---|",
        f"| Z-Image-Turbo Q4_K_M | 6B | {rep_t.get('peak_alloc_gib', 'n/a')} GiB alloc / {rep_t.get('peak_reserved_gib', 'n/a')} GiB reserved | Apache-2.0 | yes |",
        "| Qwen3-4B (text encoder) | 4B | 2.71 GiB alloc (unloaded before denoise) | Apache-2.0 | yes |",
        "",
        "## Timing & Peak VRAM (14 RI + 7 LotM sentinels x 3 seeds = 63 frames/arm)",
        "| arm | frames | mean s/shot | median s/shot | peak alloc GiB | peak reserved GiB |",
        "|---|---|---|---|---|---|",
        f"| OFF | {off_t.get('n', 0)} | {off_t.get('mean_s', 'n/a')} | {off_t.get('median_s', 'n/a')} | {off_t.get('peak_alloc_gib', 'n/a')} | {off_t.get('peak_reserved_gib', 'n/a')} |",
        f"| REPLAN | {rep_t.get('n', 0)} | {rep_t.get('mean_s', 'n/a')} | {rep_t.get('median_s', 'n/a')} | {rep_t.get('peak_alloc_gib', 'n/a')} | {rep_t.get('peak_reserved_gib', 'n/a')} |",
        "",
        "## YOLO Face/Person Count vs Sentinel Intended Range (`gate_calibrate.check_people_count`)",
        "Note: `l05_hermes_notebook` has no entry in `LOTM_FACE_RANGE`, so 20/21 sentinels (60/63 frames per arm) are eligible.",
        "",
        "| arm | total pass | RI pass | LotM pass |",
        "|---|---|---|---|",
    ]
    for arm in ARMS:
        a = summary["arms"][arm]
        ri_b = a["by_book"]["ri"]
        lm_b = a["by_book"]["lotm"]
        lines.append(
            f"| {arm} | {a['yolo_count_pass_num']}/{a['yolo_count_eligible_den']} | "
            f"{ri_b['pass_num']}/{ri_b['eligible_den']} | "
            f"{lm_b['pass_num']}/{lm_b['eligible_den']} |"
        )
    lines.append("")
    (OUT / "Replan_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, indent=1), flush=True)


def cmd_v3restore_sheet(_args: argparse.Namespace) -> None:
    """Build labelled 3-column comparison sheet for the 14 RI sentinels (seed 0)."""
    v3_dir = ROOT / "data/scratch/ceiling/sentinels_v3/detailed"
    flat_dir = RP_DIR / "raw/REPLAN_v3_flat/ri"
    cols = [
        ("v3 world+anchor (owner liked)", lambda sid: v3_dir / f"{sid}.png"),
        ("REPLAN flat (current)", lambda sid: flat_dir / f"{sid}_s0.png"),
        ("REPLAN restored", lambda sid: raw_path("REPLAN", "ri", sid, 0)),
    ]
    cw, ch = 320, 400
    pad, row_hdr_h, cap_h = 10, 28, 24
    W = pad + len(cols) * (cw + pad)
    H = pad + len(d.SID_ORDER) * (row_hdr_h + cap_h + ch + pad)
    canvas = Image.new("RGB", (W, H), (16, 18, 22))
    dr = ImageDraw.Draw(canvas)
    f_hdr = d.font(15)
    f_sub = d.font(12)

    for r_i, sid in enumerate(d.SID_ORDER):
        y0 = pad + r_i * (row_hdr_h + cap_h + ch + pad)
        dr.rectangle([pad, y0, W - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        dr.text((pad + 8, y0 + 5), f"{sid} (seed 0)", fill=(242, 244, 248), font=f_hdr)
        for c_i, (label, path_fn) in enumerate(cols):
            x0 = pad + c_i * (cw + pad)
            cy = y0 + row_hdr_h
            dr.rectangle([x0, cy, x0 + cw, cy + cap_h], fill=(44, 48, 56))
            dr.text((x0 + 6, cy + 4), label, fill=(235, 240, 245), font=f_sub)
            tile = Image.new("RGB", (cw, ch), (28, 30, 34))
            img_p = path_fn(sid)
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (cw, ch))
                tile.paste(fit, ((cw - fit.width) // 2, (ch - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_p = OUT / "V3restore_sheet.png"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_p)
    print(f"[replan] wrote {out_p}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prompts")
    sub.add_parser("render")
    sub.add_parser("blind")
    sub.add_parser("metrics")
    sub.add_parser("v3restore-sheet")
    args = ap.parse_args()
    {
        "prompts": cmd_prompts,
        "render": cmd_render,
        "blind": cmd_blind,
        "metrics": cmd_metrics,
        "v3restore-sheet": cmd_v3restore_sheet,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
