"""Re-plan item 1 (STYLE LOCK) diagnostic: 14 RI + 7 LotM sentinels x 3 seeds, OFF vs ON.

Subcommands:
  render    Render OFF (baseline) and ON (ECHOTALES_STYLE_LOCK=1) via Z-Image-Turbo Q4_K_M (no refine).
  blind     Build shuffled 3x3 blind sheets (SL001..SL126), StyleLock_owner_form.md, and StyleLock_blind_key.json.
  metrics   Compute cel-shading realism proxy (num/den per arm) and write StyleLock_report.md.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import random
import shutil
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from scripts.ceiling.style_lock import STYLE_LOCK_ANCHOR, scrub_realism_terms
from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import OUT, ROOT

SL_DIR = ROOT / "data/scratch/diagnostic/style_lock"
RUN_LOG = SL_DIR / "run_log.jsonl"
V4 = ROOT / "data/scratch/ceiling/sentinels_v4_step0"
RI_PROMPTS = V4 / "ri_prompts.json"
LOTM_PROMPTS = V4 / "lotm_new_prompts.json"
LOTM_MAP = V4 / "lotm_new_map.json"
BAKEOFF_A = ROOT / "data/scratch/diagnostic/bakeoff/raw/A"
BAKEOFF_LOG = ROOT / "data/scratch/diagnostic/bakeoff/run_log.jsonl"
SEEDS = (0, 1, 2)
LOTM_SEED0 = 7201
ARMS = ("OFF", "ON")


def raw_path(arm: str, book: str, sid: str, k: int) -> Path:
    return SL_DIR / "raw" / arm / book / f"{sid}_s{k}.png"


def _log(rec: dict[str, Any]) -> None:
    SL_DIR.mkdir(parents=True, exist_ok=True)
    rec["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with RUN_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    print("[style_lock]", rec, flush=True)


def _apply_lock(prompt: str) -> str:
    body = prompt.strip()
    if body.startswith(STYLE_LOCK_ANCHOR):
        body = body[len(STYLE_LOCK_ANCHOR):].strip()
    body = scrub_realism_terms(body)
    return f"{STYLE_LOCK_ANCHOR} {body}".strip() if body else STYLE_LOCK_ANCHOR


def _build_jobs(arm: str) -> list[tuple[str, str, int, str, tuple[int, int], int]]:
    ri = json.loads(RI_PROMPTS.read_text(encoding="utf-8"))
    lm_p = json.loads(LOTM_PROMPTS.read_text(encoding="utf-8"))
    lm_m = json.loads(LOTM_MAP.read_text(encoding="utf-8"))
    jobs: list[tuple[str, str, int, str, tuple[int, int], int]] = []
    for k in SEEDS:
        for sid in d.SID_ORDER:
            pr = ri[sid]["prompt"]
            if arm == "ON":
                pr = _apply_lock(pr)
            jobs.append(("ri", sid, k, pr, d.D1_PLAN[sid]["wh"], d.cand_seed(sid, k)))
        for idx, (sid, meta) in enumerate(lm_m.items()):
            pr = lm_p[sid]
            if arm == "ON":
                pr = _apply_lock(pr)
            jobs.append(("lotm", sid, k, pr, (int(meta["w"]), int(meta["h"])), LOTM_SEED0 + idx + k * 100))
    return jobs


def _reuse_bakeoff_ri_off() -> int:
    """Copy identical RI baseline arm-A frames from bakeoff/raw/A if all 42 exist."""
    if not BAKEOFF_A.exists():
        return 0
    copied = 0
    for k in SEEDS:
        for sid in d.SID_ORDER:
            src = BAKEOFF_A / f"{sid}_s{k}.png"
            dst = raw_path("OFF", "ri", sid, k)
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1
    if copied and BAKEOFF_LOG.exists():
        for line in BAKEOFF_LOG.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            if rec.get("arm") == "A" and rec.get("phase") == "image":
                _log({
                    "arm": "OFF",
                    "book": "ri",
                    "phase": "image",
                    "sid": rec["sid"],
                    "k": rec["k"],
                    "seconds": rec["seconds"],
                    "peak_alloc_gib": rec["peak_alloc_gib"],
                    "peak_reserved_gib": rec["peak_reserved_gib"],
                    "source": "bakeoff_A_reuse",
                })
    return copied


def cmd_render(_args: argparse.Namespace) -> None:
    import torch
    from diffusers import ZImagePipeline

    from scripts.ceiling import zimage_runner as zr

    zr.TRANSFORMER_FILE = "gguf/z-image-turbo-Q4_K_M.gguf"
    reused = _reuse_bakeoff_ri_off()
    if reused:
        print(f"[style_lock] reused {reused} identical RI OFF frames from bakeoff arm A", flush=True)

    for arm in ARMS:
        all_jobs = _build_jobs(arm)
        todo = [j for j in all_jobs if not raw_path(arm, j[0], j[1], j[2]).exists()]
        if not todo:
            print(f"[style_lock] arm {arm}: nothing to do", flush=True)
            continue

        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        embeds = zr.encode_prompts([j[3] for j in todo])
        _log({
            "arm": arm,
            "phase": "encode",
            "n": len(todo),
            "seconds": round(time.time() - t0, 1),
            "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
            "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
        })

        torch.cuda.reset_peak_memory_stats()
        t0 = time.time()
        transformer, vae, scheduler = zr._load_transformer_and_vae(zr.model_dir())
        _log({
            "arm": arm,
            "phase": "load",
            "seconds": round(time.time() - t0, 1),
            "alloc_gib": round(torch.cuda.memory_allocated() / 2**30, 2),
            "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
        })
        pipe = ZImagePipeline(scheduler=scheduler, vae=vae, text_encoder=None, tokenizer=None, transformer=transformer)

        for i, ((book, sid, k, _pr, (w, h), seed), emb) in enumerate(zip(todo, embeds, strict=True), 1):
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
            out_p = raw_path(arm, book, sid, k)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            img.save(out_p)
            _log({
                "arm": arm,
                "book": book,
                "phase": "image",
                "sid": sid,
                "k": k,
                "seconds": round(time.time() - t0, 2),
                "peak_alloc_gib": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                "peak_reserved_gib": round(torch.cuda.max_memory_reserved() / 2**30, 2),
                "i": f"{i}/{len(todo)}",
            })

        del pipe, transformer, vae
        gc.collect()
        torch.cuda.empty_cache()


def cmd_blind(_args: argparse.Namespace) -> None:
    items: list[tuple[str, str, str, int, Path]] = []
    for arm in ARMS:
        for book, sid, k, _pr, _wh, _sd in _build_jobs(arm):
            p = raw_path(arm, book, sid, k)
            if not p.exists():
                raise SystemExit(f"missing rendered frame: {p}")
            items.append((arm, book, sid, k, p))

    rng = random.Random(20261206)
    rng.shuffle(items)

    cols, rows_per_sheet = 3, 3
    per_sheet = cols * rows_per_sheet
    cell = (320, 384)
    cap, pad = 26, 8
    f = d.font(14)

    key: dict[str, dict[str, Any]] = {}
    form_lines = [
        "# Style Lock Owner Review Form (Blind)",
        "",
        "Review `data/diagnostic/StyleLock_sheet_01.png` through `StyleLock_sheet_14.png`.",
        "Each 3x3 sheet shows 9 tiles with tile IDs only (`SL001`..`SL126`).",
        "Score each tile: `P/F` (P = usable cel-shaded manhwa/anime panel, F = fail), `look 1-5`, and `note`.",
        "",
        "| tile | sheet | P/F | look 1-5 | note |",
        "|---|---|---|---|---|",
    ]

    for s_idx in range(0, len(items), per_sheet):
        chunk = items[s_idx:s_idx + per_sheet]
        sheet_num = s_idx // per_sheet + 1
        sheet_name = f"StyleLock_sheet_{sheet_num:02d}.png"
        W = pad + cols * (cell[0] + pad)
        H = pad + rows_per_sheet * (cell[1] + cap + pad)
        canvas = Image.new("RGB", (W, H), (18, 20, 24))
        dr = ImageDraw.Draw(canvas)

        for t_idx, (arm, book, sid, k, p) in enumerate(chunk):
            tile_num = s_idx + t_idx + 1
            tile_id = f"SL{tile_num:03d}"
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
            form_lines.append(f"| {tile_id} | {sheet_name} | | | |")

        canvas.save(OUT / sheet_name)

    (OUT / "StyleLock_owner_form.md").write_text("\n".join(form_lines) + "\n", encoding="utf-8")
    (OUT / "StyleLock_blind_key.json").write_text(
        json.dumps({"n_tiles": len(key), "seed": 20261206, "key": key}, indent=1),
        encoding="utf-8",
    )
    print(f"[style_lock] wrote {(len(items) + per_sheet - 1) // per_sheet} sheets, {len(key)} tiles", flush=True)


def _cel_realism_proxy(path: Path) -> dict[str, Any]:
    """Compute a simple cel-shading vs photoreal proxy from flat-pixel share and quantized colour count."""
    import numpy as np

    with Image.open(path) as im:
        rgb = im.convert("RGB")
        rgb.thumbnail((512, 512))
        arr = np.asarray(rgb, dtype=np.float32)

    gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    gx = np.abs(gray[:, 1:] - gray[:, :-1])
    gy = np.abs(gray[1:, :] - gray[:-1, :])
    grad = 0.5 * (gx[:-1, :] + gy[:, :-1])
    flat_ratio = float(np.mean(grad < 8.0))
    mean_grad = float(np.mean(grad))

    q = (arr.astype(np.uint8) >> 3).reshape(-1, 3)
    packed = (q[:, 0].astype(np.int32) << 10) | (q[:, 1].astype(np.int32) << 5) | q[:, 2].astype(np.int32)
    quant_colors = int(np.unique(packed).size)

    # Low flat_ratio + high quantized colour count indicates continuous photoreal shading rather than flat cel fills.
    is_photoreal = bool(flat_ratio < 0.72 and quant_colors > 1800)
    return {
        "flat_ratio": round(flat_ratio, 4),
        "mean_grad": round(mean_grad, 3),
        "quant_colors": quant_colors,
        "photoreal": is_photoreal,
    }


def _arm_timing(arm: str) -> dict[str, Any]:
    recs = [json.loads(x) for x in RUN_LOG.read_text(encoding="utf-8").splitlines()] if RUN_LOG.exists() else []
    imgs = [r for r in recs if r.get("arm") == arm and r.get("phase") == "image"]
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
    summary: dict[str, Any] = {"arms": {}}
    for arm in ARMS:
        per_book: dict[str, dict[str, Any]] = {}
        all_rows: list[dict[str, Any]] = []
        for book in ("ri", "lotm"):
            files = sorted((SL_DIR / "raw" / arm / book).glob("*.png"))
            rows = [_cel_realism_proxy(p) for p in files]
            all_rows.extend(rows)
            n_photo = sum(1 for r in rows if r["photoreal"])
            per_book[book] = {
                "photoreal_num": n_photo,
                "photoreal_den": len(rows),
                "mean_flat_ratio": round(sum(r["flat_ratio"] for r in rows) / len(rows), 4) if rows else 0.0,
                "mean_quant_colors": round(sum(r["quant_colors"] for r in rows) / len(rows), 1) if rows else 0.0,
            }
        n_photo_all = sum(1 for r in all_rows if r["photoreal"])
        summary["arms"][arm] = {
            "photoreal_num": n_photo_all,
            "photoreal_den": len(all_rows),
            "mean_flat_ratio": round(sum(r["flat_ratio"] for r in all_rows) / len(all_rows), 4) if all_rows else 0.0,
            "mean_quant_colors": round(sum(r["quant_colors"] for r in all_rows) / len(all_rows), 1) if all_rows else 0.0,
            "by_book": per_book,
            "timing": _arm_timing(arm),
        }

    (OUT / "StyleLock_metrics.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")

    lines = [
        "# Style Lock Evaluation (Re-plan Item 1)",
        "",
        "## Model Table",
        "| model | params | VRAM | licence | local |",
        "|---|---|---|---|---|",
        "| Z-Image-Turbo Q4_K_M | 6B | 5.63 GiB alloc / 7.26 GiB reserved | Apache-2.0 | yes |",
        "| Qwen3-4B (text encoder) | 4B | 2.71 GiB alloc (unloaded before denoise) | Apache-2.0 | yes |",
        "",
        "## Timing & Peak VRAM (14 RI + 7 LotM sentinels x 3 seeds = 63 frames/arm)",
        "| arm | frames | mean s/shot | median s/shot | peak alloc GiB | peak reserved GiB |",
        "|---|---|---|---|---|---|",
    ]
    for arm in ARMS:
        t = summary["arms"][arm]["timing"]
        lines.append(
            f"| {arm} | {t.get('n', 0)} | {t.get('mean_s', 'n/a')} | {t.get('median_s', 'n/a')} | "
            f"{t.get('peak_alloc_gib', 'n/a')} | {t.get('peak_reserved_gib', 'n/a')} |"
        )

    lines.extend([
        "",
        "## Realism Proxy (flat_ratio < 0.72 and quant_colors > 1800)",
        "| arm | total photoreal | RI photoreal | LotM photoreal | mean flat_ratio | mean quant_colors |",
        "|---|---|---|---|---|---|",
    ])
    for arm in ARMS:
        a = summary["arms"][arm]
        ri_b = a["by_book"]["ri"]
        lm_b = a["by_book"]["lotm"]
        lines.append(
            f"| {arm} | {a['photoreal_num']}/{a['photoreal_den']} | "
            f"{ri_b['photoreal_num']}/{ri_b['photoreal_den']} | "
            f"{lm_b['photoreal_num']}/{lm_b['photoreal_den']} | "
            f"{a['mean_flat_ratio']:.4f} | {a['mean_quant_colors']:.1f} |"
        )
    lines.append("")
    (OUT / "StyleLock_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, indent=1), flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("render")
    sub.add_parser("blind")
    sub.add_parser("metrics")
    args = ap.parse_args()
    {"render": cmd_render, "blind": cmd_blind, "metrics": cmd_metrics}[args.cmd](args)


if __name__ == "__main__":
    main()
