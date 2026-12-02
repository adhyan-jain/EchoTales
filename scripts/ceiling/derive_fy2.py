"""Step 1B v3 standalone `fy_body2` generator: 24 fresh teen txt2img + optional face-only transfer (no VLM age gate)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.ceiling.specs import (
    CHARACTER_SPECS,
    FANG_YUAN_FACE_DNA,
    FY2_TEEN_VARIATIONS,
    LOCKED_STYLE_PREFIX,
)
from scripts.ceiling.style_eval import (
    DEFAULT_IDENTITY_GROUPS,
    cosine_distance,
    embed_masked_style,
    rescore_v66_and_v68_relative,
)
from scripts.ceiling.zimage_runner import (
    RenderJob,
    generate_fy2_face_transfer_candidates,
    render_t2i_batch,
)

CONFIRMED_ADULTS: dict[str, Path] = {
    "fy_body1": Path("data/scratch/ceiling/cast_v2/fy_body1/08.png"),
    "clan_head": Path("data/scratch/ceiling/cast_v2/clan_head/06.png"),
    "accuser_female": Path("data/scratch/ceiling/cast_v2/accuser_female/04.png"),
    "accuser_male": Path("data/scratch/ceiling/cast_v2/accuser_male/04.png"),
    "elder_1": Path("data/scratch/ceiling/cast_v2/elder_1/01.png"),
}

DEFAULT_OUT = Path("data/scratch/ceiling/cast_v2/fy_body2_v3")


def _load_font(size: int = 16) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _fy2_prompt(angle: str, light: str, expr: str, hair_cue: str) -> str:
    fy2 = CHARACTER_SPECS["fy_body2"]
    return (
        f"{LOCKED_STYLE_PREFIX} "
        f"Single character only, {angle}, {light}. "
        f"{fy2.label}: {fy2.age} {fy2.gender}, {fy2.face_shape}, "
        f"{hair_cue} (NOT long waist-length adult hair), {fy2.facial_hair}, "
        f"{fy2.build}, {expr}. "
        f"Wearing {fy2.attire}. {fy2.negative_notes}"
    ).strip()


def _pick_best_row(cands: list[dict[str, Any]], k: int = 6) -> list[dict[str, Any]]:
    valid = [c for c in cands if c.get("face_detected") and c.get("ccip_to_fy1") is not None]
    in_band = [c for c in valid if c["in_ccip_band"]]
    out_band = [c for c in valid if not c["in_ccip_band"]]

    def rank_in(c: dict[str, Any]) -> tuple[float, float]:
        return (round(float(c["style_dist"]) + 0.5 * abs(float(c["ccip_to_fy1"]) - 0.89), 5), -float(c["ccip_to_fy1"]))

    def band_dist(v: float) -> float:
        if 0.85 <= v <= 0.93:
            return 0.0
        return min(abs(v - 0.85), abs(v - 0.93))

    in_band.sort(key=rank_in)
    out_band.sort(key=lambda c: (round(band_dist(float(c["ccip_to_fy1"])), 4), float(c["style_dist"])))
    return (in_band + out_band)[:k]


def _build_best6_row(best6: list[dict[str, Any]], out_path: Path, thumb_w: int = 280, thumb_h: int = 380) -> Path:
    font_hdr = _load_font(16)
    font_sub = _load_font(12)
    pad = 14
    hdr_h = 46
    w = pad + max(1, len(best6)) * (thumb_w + pad)
    h = hdr_h + thumb_h + pad * 2
    canvas = Image.new("RGB", (w, h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    draw.text(
        (pad, 10),
        "fy_body2 (15yo Fang Yuan) — TOP 6 CANDIDATES BY CCIP [0.85, 0.93] + STYLE LOCK (NO VLM GATE)",
        fill=(245, 245, 245),
        font=font_hdr,
    )

    for i, rec in enumerate(best6):
        x0 = pad + i * (thumb_w + pad)
        tile = Image.new("RGB", (thumb_w, thumb_h), (40, 42, 48))
        with Image.open(rec["path"]) as im:
            fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
        tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
        td = ImageDraw.Draw(tile)
        band_col = (24, 118, 52) if rec["in_ccip_band"] else (168, 102, 24)
        td.rectangle([0, 0, thumb_w, 44], fill=band_col)
        td.text((8, 4), f"#{i + 1}: {rec['label']}", fill=(255, 255, 255), font=font_hdr)
        band_tag = "IN [0.85,0.93]" if rec["in_ccip_band"] else "OUT"
        td.text((8, 24), f"CCIP={rec['ccip_to_fy1']:.4f} | sd={rec['style_dist']:.3f} [{band_tag}]", fill=(230, 245, 230), font=font_sub)
        canvas.paste(tile, (x0, hdr_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def _build_all_grid(
    t2i_recs: list[dict[str, Any]],
    xfer_recs: list[dict[str, Any]],
    best_labels: set[str],
    out_path: Path,
    thumb_w: int = 195,
    thumb_h: int = 260,
) -> Path:
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    cols = 6
    pad = 10
    hdr_h = 34
    t2i_rows = (len(t2i_recs) + cols - 1) // cols
    xfer_rows = (len(xfer_recs) + cols - 1) // cols if xfer_recs else 0
    total_rows = t2i_rows + (xfer_rows + 1 if xfer_rows else 0)
    w = pad + cols * (thumb_w + pad)
    h = pad + hdr_h + total_rows * (thumb_h + pad) + (26 if xfer_rows else 0)

    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    draw.text((pad, 8), "fy_body2 v3 — 24 Fresh txt2img + 6 Face-Only Transfer Candidates (No VLM Gate)", fill=(245, 245, 245), font=font_hdr)

    def paste_tile(rec: dict[str, Any], x0: int, y0: int) -> None:
        tile = Image.new("RGB", (thumb_w, thumb_h), (42, 44, 50))
        if Path(rec["path"]).exists():
            with Image.open(rec["path"]) as im:
                fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
            tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
        td = ImageDraw.Draw(tile)
        cval = rec.get("ccip_to_fy1")
        is_best = rec["label"] in best_labels
        col = (212, 145, 24) if is_best else ((24, 108, 46) if rec.get("in_ccip_band") else ((55, 78, 120) if rec.get("face_detected") else (150, 40, 40)))
        td.rectangle([0, 0, thumb_w, 22], fill=col)
        badge = f"{rec['label']} c={cval:.3f} sd={rec['style_dist']:.3f}" if cval is not None else f"{rec['label']} noface"
        td.text((4, 4), badge[:30], fill=(255, 255, 255), font=font_sub)
        if is_best:
            td.rectangle([0, 0, thumb_w - 1, thumb_h - 1], outline=(255, 205, 55), width=4)
        canvas.paste(tile, (x0, y0))

    y_cur = pad + hdr_h
    for idx, rec in enumerate(t2i_recs):
        r, c = divmod(idx, cols)
        paste_tile(rec, pad + c * (thumb_w + pad), y_cur + r * (thumb_h + pad))
    y_cur += t2i_rows * (thumb_h + pad) + 14

    if xfer_recs:
        draw.text((pad, y_cur), "Optional Face-Only Transfer (fy_body1 #08 aged-down crop -> teen bases -> 0.30 refine):", fill=(210, 225, 245), font=font_hdr)
        y_cur += 24
        for idx, rec in enumerate(xfer_recs):
            r, c = divmod(idx, cols)
            paste_tile(rec, pad + c * (thumb_w + pad), y_cur + r * (thumb_h + pad))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Generate 24 fresh teen txt2img + optional face-transfer fy_body2 candidates.")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--width", type=int, default=576)
    ap.add_argument("--height", type=int, default=768)
    ap.add_argument("--skip-transfer", action="store_true")
    ap.add_argument("--crop-strength", type=float, default=0.52)
    ap.add_argument("--refine-strength", type=float, default=0.30)
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    fy1_path = CONFIRMED_ADULTS["fy_body1"]
    fy1_faces = detect_faces(fy1_path)
    if not fy1_faces:
        raise RuntimeError(f"No face detected in confirmed fy_body1 ref: {fy1_path}")
    fy1_emb = embed_ccip(fy1_faces[0].crop)

    # Compute masked-CLIP centroid from the 5 confirmed adult picks for style lock alignment
    adult_styles = [embed_masked_style(p) for p in CONFIRMED_ADULTS.values()]
    centroid = np.mean(np.stack(adult_styles, axis=0), axis=0)
    centroid = centroid / (float(np.linalg.norm(centroid)) or 1.0)

    # Step 1: 24 fresh txt2img teen candidates under LOCKED_STYLE_PREFIX
    t2i_jobs: list[RenderJob] = []
    for idx, (ang, light, expr, hair_cue) in enumerate(FY2_TEEN_VARIATIONS, 1):
        prompt = _fy2_prompt(ang, light, expr, hair_cue)
        t2i_jobs.append(
            RenderJob(
                prompt=prompt,
                out_path=out_dir / f"t2i_{idx:02d}.png",
                width=args.width,
                height=args.height,
                seed=CHARACTER_SPECS["fy_body2"].seed_base + 5000 + idx * 19,
            )
        )
    render_t2i_batch(t2i_jobs)

    t2i_recs: list[dict[str, Any]] = []
    for idx, job in enumerate(t2i_jobs, 1):
        faces = detect_faces(job.out_path)
        sdist = cosine_distance(embed_masked_style(job.out_path), centroid)
        if faces:
            c_val = ccip_sim(embed_ccip(faces[0].crop), fy1_emb)
            rec = {
                "kind": "t2i",
                "idx": idx,
                "label": f"t2i#{idx:02d}",
                "path": str(job.out_path),
                "face_detected": True,
                "conf": round(faces[0].confidence, 3),
                "face_box": list(faces[0].raw_box),
                "ccip_to_fy1": round(c_val, 4),
                "in_ccip_band": bool(0.85 <= c_val <= 0.93),
                "style_dist": sdist,
                "prompt": job.prompt,
            }
        else:
            rec = {
                "kind": "t2i",
                "idx": idx,
                "label": f"t2i#{idx:02d}",
                "path": str(job.out_path),
                "face_detected": False,
                "conf": 0.0,
                "face_box": None,
                "ccip_to_fy1": None,
                "in_ccip_band": False,
                "style_dist": sdist,
                "prompt": job.prompt,
            }
        t2i_recs.append(rec)

    # Step 2: Optional face-only transfer onto best teen bases
    xfer_recs: list[dict[str, Any]] = []
    if not args.skip_transfer:
        face_valid = [r for r in t2i_recs if r["face_detected"] and r["face_box"] is not None]
        # Prefer bases whose style matches cleanly and whose identity either sits just under 0.85 or inside band
        face_valid.sort(
            key=lambda r: (
                0 if 0.72 <= float(r["ccip_to_fy1"]) <= 0.88 else 1,
                round(float(r["style_dist"]) + abs(float(r["ccip_to_fy1"]) - 0.82) * 0.4, 4),
            )
        )
        chosen_bases = face_valid[:6]
        crop_prompt = (
            f"{LOCKED_STYLE_PREFIX} Close-up portrait crop aged down to a 15-year-old adolescent teenager boy, "
            f"{FANG_YUAN_FACE_DNA}, softer rounder youthful cheeks, less defined softer boyish jaw, "
            f"unlined clear jade-fair teenager skin, clear bright dark eyes."
        )
        refine_prompts = [b["prompt"] for b in chosen_bases]
        raw_xf = generate_fy2_face_transfer_candidates(
            fy1_path,
            fy1_faces[0].raw_box,
            chosen_bases,
            crop_prompt=crop_prompt,
            refine_prompts=refine_prompts,
            out_dir=out_dir,
            crop_strength=args.crop_strength,
            refine_strength=args.refine_strength,
        )
        for xr in raw_xf:
            xp = Path(xr["path"])
            faces = detect_faces(xp)
            sdist = cosine_distance(embed_masked_style(xp), centroid)
            c_val = ccip_sim(embed_ccip(faces[0].crop), fy1_emb) if faces else None
            xfer_recs.append({
                "kind": "xfer",
                "idx": xr["idx"],
                "source_t2i_idx": xr["source_t2i_idx"],
                "label": f"xf#{xr['idx']:02d}(t{xr['source_t2i_idx']:02d})",
                "path": str(xp),
                "face_detected": bool(faces),
                "conf": round(faces[0].confidence, 3) if faces else 0.0,
                "ccip_to_fy1": round(c_val, 4) if c_val is not None else None,
                "in_ccip_band": bool(c_val is not None and 0.85 <= c_val <= 0.93),
                "style_dist": sdist,
            })

    all_cands = t2i_recs + xfer_recs
    best6 = _pick_best_row(all_cands, k=6)
    best_labels = {r["label"] for r in best6}

    best6_sheet = _build_best6_row(best6, out_dir / "fy_body2_best6_row.png")
    all_sheet = _build_all_grid(t2i_recs, xfer_recs, best_labels, out_dir / "fy_body2_all_sheet.png")

    # Rescore v66/v68 under grouped Fang Yuan metric (provisional top-1 fy_body2 + 5 confirmed adults)
    provisional_picks = {**CONFIRMED_ADULTS, "fy_body2": Path(best6[0]["path"])}
    rescore = rescore_v66_and_v68_relative(
        provisional_picks,
        out_path=out_dir.parent / "relative_rescore_v66_v68_grouped.json",
        identity_groups=DEFAULT_IDENTITY_GROUPS,
    )

    lines = [
        "### fy_body2 v3 Candidates (24 Fresh txt2img + 6 Face-Only Transfer, NO VLM Age Gate)",
        "",
        f"In [0.85, 0.93] band: {sum(1 for r in t2i_recs if r['in_ccip_band'])}/24 txt2img, "
        f"{sum(1 for r in xfer_recs if r['in_ccip_band'])}/{len(xfer_recs)} face-transfer.",
        "",
        "| Rank | Candidate | CCIP to fy_body1 #08 | Band [0.85, 0.93] | Style Dist | Path |",
        "|---|---|---|---|---|---|",
    ]
    for i, r in enumerate(best6, 1):
        lines.append(f"| **#{i}** | {r['label']} | `{r['ccip_to_fy1']:.4f}` | {r['in_ccip_band']} | `{r['style_dist']:.4f}` | `{r['path']}` |")
    lines.extend(["", "#### Full Pool Summary", "", "| Candidate | CCIP to fy_body1 #08 | In Band | Style Dist |", "|---|---|---|---|"])
    for r in all_cands:
        lines.append(f"| {r['label']} | {r['ccip_to_fy1']} | {r['in_ccip_band']} | {r['style_dist']} |")
    table_md = "\n".join(lines) + "\n"
    (out_dir / "fy2_candidates_table.md").write_text(table_md)

    (out_dir / "fy2_candidates.json").write_text(json.dumps({
        "confirmed_adults": {k: str(v) for k, v in CONFIRMED_ADULTS.items()},
        "best6": best6,
        "t2i": t2i_recs,
        "xfer": xfer_recs,
        "grouped_rescore_summary": {
            "provisional_fy2": best6[0]["path"] if best6 else None,
            "v66_phase1": f"{rescore['v66_phase1']['passed']}/{rescore['v66_phase1']['tested']}",
            "v68_baseline": f"{rescore['v68_baseline']['passed']}/{rescore['v68_baseline']['tested']}",
        },
        "artifacts": {
            "best6_row": str(best6_sheet),
            "all_sheet": str(all_sheet),
            "table_md": str(out_dir / "fy2_candidates_table.md"),
            "grouped_rescore_json": str(out_dir.parent / "relative_rescore_v66_v68_grouped.json"),
        },
    }, indent=2))

    print("\n" + table_md)
    print(f"Grouped rescore (fy_body1+fy_body2=fang_yuan, margin>=0.05 vs non-FY): v66={rescore['v66_phase1']['passed']}/{rescore['v66_phase1']['tested']}, v68={rescore['v68_baseline']['passed']}/{rescore['v68_baseline']['tested']}")
    print(f"Best-6 row -> {best6_sheet}\nFull sheet -> {all_sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
