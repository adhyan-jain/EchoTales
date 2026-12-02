"""Step 1 v2 standalone ceiling cast generator: style-locked 6-pick + derived fy_body2 + relative rescore."""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.ceiling.specs import (
    CHARACTER_SPECS,
    FANG_YUAN_FACE_DNA,
    LOCKED_STYLE_PREFIX,
    PORTRAIT_VARIATIONS,
)
from scripts.ceiling.style_eval import (
    cosine_distance,
    embed_masked_style,
    rescore_v66_and_v68_relative,
)
from scripts.ceiling.zimage_runner import RenderJob, derive_epoch_reference, render_t2i_batch

DEFAULT_OUT = Path("data/scratch/ceiling/cast_v2")
LEGACY_FY1_07 = Path("data/scratch/ceiling/cast/fy_body1/07.png")
ADULT_ORDER = ["fy_body1", "clan_head", "accuser_female", "accuser_male", "elder_1"]
ALL_ORDER = ["fy_body1", "fy_body2", "clan_head", "accuser_female", "accuser_male", "elder_1"]


def _load_font(size: int = 16) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _vlm_age_band(img_path: Path, model: str = "qwen2.5vl:3b") -> dict[str, Any]:
    """Query local Ollama VLM for apparent age category (`child`/`teen`/`young_adult`/`middle_aged`/`elder`)."""
    b64 = base64.b64encode(Path(img_path).read_bytes()).decode("ascii")
    prompt = (
        "Inspect ONLY the character's facial maturity, jawline, eyes, and build in this portrait. "
        "Reply strictly in JSON with keys: "
        '{"age_band": one of ["child", "teen", "young_adult", "middle_aged", "elder"], '
        '"is_teenager_approx_15": bool, "reason": "short phrase"}'
    )
    try:
        resp = httpx.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "2m",
                "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                "options": {"temperature": 0, "num_predict": 64, "num_ctx": 1024},
            },
            timeout=90.0,
        )
        resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        band = str(data.get("age_band") or "unknown").lower()
        is_teen = bool(data.get("is_teenager_approx_15") or band in ("teen", "child"))
        return {"age_band": band, "is_teen": is_teen, "reason": str(data.get("reason") or "")[:60]}
    except Exception as exc:
        return {"age_band": "error", "is_teen": False, "reason": str(exc)[:60]}


def _stop_ollama(model: str = "qwen2.5vl:3b") -> None:
    with contextlib.suppress(Exception):
        httpx.post("http://127.0.0.1:11434/api/generate", json={"model": model, "keep_alive": 0}, timeout=10.0)


def build_cast_sheet(
    records: dict[str, list[dict[str, Any]]],
    picks_idx: dict[str, int],
    out_path: Path,
    *,
    thumb_w: int = 190,
    thumb_h: int = 250,
) -> Path:
    font_hdr = _load_font(16)
    font_sub = _load_font(11)
    max_cols = max(len(records[cid]) for cid in ALL_ORDER)
    pad = 10
    hdr_h = 44
    row_h = hdr_h + thumb_h + pad
    w = pad + max_cols * (thumb_w + pad)
    h = pad + len(ALL_ORDER) * row_h

    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)

    for r_i, cid in enumerate(ALL_ORDER):
        spec = CHARACTER_SPECS[cid]
        y0 = pad + r_i * row_h
        draw.rectangle([pad, y0, w - pad, y0 + hdr_h - 6], fill=(38, 41, 48))
        draw.text((pad + 10, y0 + 3), f"{cid} | {spec.label} ({spec.age}, {spec.gender}) — {spec.face_shape[:82]}", fill=(245, 245, 245), font=font_hdr)
        draw.text((pad + 10, y0 + 23), f"Attire: {spec.attire[:155]}", fill=(180, 195, 215), font=font_sub)

        iy = y0 + hdr_h
        for c_i, rec in enumerate(records[cid]):
            x0 = pad + c_i * (thumb_w + pad)
            tile = Image.new("RGB", (thumb_w, thumb_h), (42, 44, 50))
            img_p = Path(rec["path"])
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
                tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
            td = ImageDraw.Draw(tile)
            is_pick = picks_idx.get(cid) == rec["idx"]
            if cid == "fy_body2":
                ccip1 = rec.get("ccip_to_fy1")
                vlm_age = rec.get("vlm_age_band", "?")
                badge = f"[{rec['idx']:02d}] s={rec.get('strength', 0):.2f} c={ccip1:.2f} {vlm_age}" if ccip1 else f"[{rec['idx']:02d}] noface"
            else:
                intra = rec.get("intra_mean")
                sdist = rec.get("style_dist")
                extra = "#13(prev07)" if rec["idx"] == 13 else f"{rec['idx']:02d}"
                badge = f"[{extra}] id={intra:.2f} sd={sdist:.3f}" if (intra is not None and sdist is not None) else f"[{extra}] noface"
            col = (212, 145, 24) if is_pick else ((24, 108, 46) if rec.get("face_detected") else (150, 40, 40))
            td.rectangle([0, 0, thumb_w, 22], fill=col)
            td.text((4, 4), badge[:30], fill=(255, 255, 255), font=font_sub)
            if is_pick:
                td.rectangle([0, 0, thumb_w - 1, thumb_h - 1], outline=(255, 205, 55), width=4)
            canvas.paste(tile, (x0, iy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_selected_row_sheet(
    picks_rec: dict[str, dict[str, Any]],
    out_path: Path,
    *,
    thumb_w: int = 280,
    thumb_h: int = 380,
) -> Path:
    font_hdr = _load_font(16)
    font_sub = _load_font(12)
    pad = 14
    hdr_h = 46
    w = pad + len(ALL_ORDER) * (thumb_w + pad)
    h = hdr_h + thumb_h + pad * 2
    canvas = Image.new("RGB", (w, h), (18, 20, 24))
    draw = ImageDraw.Draw(canvas)
    draw.text((pad, 10), "LOCKED STYLE + DERIVED EPOCH — JOINTLY SELECTED 6 CAST PICKS", fill=(245, 245, 245), font=font_hdr)

    for c_i, cid in enumerate(ALL_ORDER):
        rec = picks_rec[cid]
        x0 = pad + c_i * (thumb_w + pad)
        tile = Image.new("RGB", (thumb_w, thumb_h), (40, 42, 48))
        with Image.open(rec["path"]) as im:
            fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
        tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
        td = ImageDraw.Draw(tile)
        td.rectangle([0, 0, thumb_w, 42], fill=(20, 92, 44))
        td.text((8, 4), f"{cid} [#{rec['idx']:02d}]", fill=(255, 255, 255), font=font_hdr)
        if cid == "fy_body2":
            sub = f"ccip_fy1={rec.get('ccip_to_fy1', 0):.3f} | vlm={rec.get('vlm_age_band')} | sd={rec.get('style_dist', 0):.3f}"
        else:
            sub = f"intra={rec.get('intra_mean', 0):.3f} | sd={rec.get('style_dist', 0):.3f}"
        td.text((8, 23), sub[:42], fill=(220, 240, 225), font=font_sub)
        canvas.paste(tile, (x0, hdr_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def _markdown_matrix(title: str, names: list[str], mat: dict[str, dict[str, float | None]], fmt: str = ".3f") -> str:
    lines = [f"### {title}", "", "| Character | " + " | ".join(names) + " |", "|---|" + "|".join("---" for _ in names) + "|"]
    for a in names:
        cells = []
        for b in names:
            v = mat.get(a, {}).get(b)
            cells.append(f"{v:{fmt}}" if v is not None else "-")
        lines.append(f"| **{a}** | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Step 1 v2: style-locked 6-pick + derived fy_body2 + relative rescore.")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--width", type=int, default=576)
    ap.add_argument("--height", type=int, default=768)
    ap.add_argument("--no-vlm", action="store_true")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    # Step 1A: Render 12 new candidates under LOCKED_STYLE_PREFIX for all 5 adult/elder characters (+ #13 for fy_body1)
    jobs: list[RenderJob] = []
    for cid in ADULT_ORDER:
        spec = CHARACTER_SPECS[cid]
        for idx, (ang, light, expr) in enumerate(PORTRAIT_VARIATIONS):
            out_p = out_dir / cid / f"{idx + 1:02d}.png"
            jobs.append(RenderJob(prompt=spec.portrait_prompt(ang, light, expr), out_path=out_p, width=args.width, height=args.height, seed=spec.seed_base + idx * 17))
    render_t2i_batch(jobs)

    # Keep prior fy_body1/07.png in pool as candidate #13
    fy1_13 = out_dir / "fy_body1" / "13.png"
    fy1_13.parent.mkdir(parents=True, exist_ok=True)
    if LEGACY_FY1_07.exists() and not fy1_13.exists():
        shutil.copy2(LEGACY_FY1_07, fy1_13)

    # Build record lists and compute YOLO+CCIP + masked-CLIP style embeddings for 5 adult chars
    records: dict[str, list[dict[str, Any]]] = {cid: [] for cid in ALL_ORDER}
    face_embs: dict[str, list[np.ndarray | None]] = {cid: [] for cid in ALL_ORDER}
    style_embs: dict[str, list[np.ndarray | None]] = {cid: [] for cid in ALL_ORDER}

    for cid in ADULT_ORDER:
        max_n = 13 if (cid == "fy_body1" and fy1_13.exists()) else len(PORTRAIT_VARIATIONS)
        for idx in range(max_n):
            p = out_dir / cid / f"{idx + 1:02d}.png"
            faces = detect_faces(p)
            se = embed_masked_style(p)
            style_embs[cid].append(se)
            if faces:
                fe = embed_ccip(faces[0].crop)
                face_embs[cid].append(fe)
                records[cid].append({"idx": idx + 1, "path": str(p), "face_detected": True, "conf": round(faces[0].confidence, 3), "intra_mean": None, "style_dist": None})
            else:
                face_embs[cid].append(None)
                records[cid].append({"idx": idx + 1, "path": str(p), "face_detected": False, "conf": 0.0, "intra_mean": None, "style_dist": None})

        # Compute intra-char CCIP on newly style-locked 1..12 (excluding external #13 centroid bias, though #13 is scored against 1..12)
        valid_12 = [(k, e) for k, e in enumerate(face_embs[cid][:12]) if e is not None]
        for k, ek in [(i, e) for i, e in enumerate(face_embs[cid]) if e is not None]:
            others = [ccip_sim(ek, eb) for m, eb in valid_12 if m != k]
            if others:
                records[cid][k]["intra_mean"] = round(float(np.mean(others)), 4)

    # Compute shared style centroid across new style-locked 1..12 adult candidates with detected faces
    centroid_pool = [
        style_embs[cid][k]
        for cid in ADULT_ORDER
        for k in range(12)
        if face_embs[cid][k] is not None and style_embs[cid][k] is not None
    ]
    centroid = np.mean(np.stack(centroid_pool, axis=0), axis=0)
    centroid = centroid / (float(np.linalg.norm(centroid)) or 1.0)

    # Joint style-centroid + identity selection for all 5 adult characters
    picks_idx: dict[str, int] = {}
    picks_rec: dict[str, dict[str, Any]] = {}
    for cid in ADULT_ORDER:
        for k, se in enumerate(style_embs[cid]):
            if se is not None:
                records[cid][k]["style_dist"] = cosine_distance(se, centroid)
        eligible = [r for r in records[cid] if r["face_detected"] and r["intra_mean"] is not None]
        # Keep top half by identity score, then pick minimum style distance to shared centroid
        eligible.sort(key=lambda r: -(r["intra_mean"] or 0.0))
        top_id_band = eligible[: max(4, len(eligible) // 2)]
        best = min(top_id_band, key=lambda r: (r["style_dist"] or 9.0, -(r["intra_mean"] or 0.0)))
        picks_idx[cid] = best["idx"]
        picks_rec[cid] = best

    chosen_fy1_path = Path(picks_rec["fy_body1"]["path"])
    chosen_fy1_emb = face_embs["fy_body1"][picks_rec["fy_body1"]["idx"] - 1]
    print(f"[cast_v2] chosen style-locked fy_body1 = #{picks_rec['fy_body1']['idx']:02d} (style_dist={picks_rec['fy_body1']['style_dist']}, intra={picks_rec['fy_body1']['intra_mean']})")

    # Step 1B: Derive fy_body2 12 candidates from chosen style-locked fy_body1 via ZImageImg2ImgPipeline (0.55..0.70)
    fy2_spec = CHARACTER_SPECS["fy_body2"]
    derive_recs = derive_epoch_reference(
        chosen_fy1_path,
        age_delta="Age-down to a 15-year-old adolescent teenage boy with softer unlined cheeks, youthful slim teen jaw and neck, clear bright eyes",
        attire=fy2_spec.attire,
        face_dna=FANG_YUAN_FACE_DNA,
        style_prefix=LOCKED_STYLE_PREFIX,
        out_dir=out_dir / "fy_body2",
        width=args.width,
        height=args.height,
        seed_base=fy2_spec.seed_base,
    )

    for rec in derive_recs:
        p = Path(rec["path"])
        faces = detect_faces(p)
        se = embed_masked_style(p)
        sdist = cosine_distance(se, centroid)
        style_embs["fy_body2"].append(se)
        if faces and chosen_fy1_emb is not None:
            fe = embed_ccip(faces[0].crop)
            face_embs["fy_body2"].append(fe)
            c_fy1 = ccip_sim(fe, chosen_fy1_emb)
            face_detected = True
            conf = round(faces[0].confidence, 3)
        else:
            face_embs["fy_body2"].append(None)
            c_fy1 = None
            face_detected = False
            conf = 0.0
        vlm = {"age_band": "unverified", "is_teen": False, "reason": "no-vlm"} if args.no_vlm else _vlm_age_band(p)
        records["fy_body2"].append({
            **rec,
            "face_detected": face_detected,
            "conf": conf,
            "ccip_to_fy1": round(c_fy1, 4) if c_fy1 is not None else None,
            "in_ccip_band": bool(c_fy1 is not None and 0.85 <= c_fy1 <= 0.93),
            "vlm_age_band": vlm["age_band"],
            "vlm_is_teen": vlm["is_teen"],
            "vlm_reason": vlm["reason"],
            "style_dist": sdist,
        })
    if not args.no_vlm:
        _stop_ollama()

    # Select best fy_body2 candidate: CCIP in [0.85, 0.93] AND VLM apparent age = teen, tie-break by style distance
    fy2_cands = [r for r in records["fy_body2"] if r["face_detected"] and r["ccip_to_fy1"] is not None]
    fy2_tier1 = [r for r in fy2_cands if r["in_ccip_band"] and r["vlm_is_teen"]]
    fy2_tier2 = [r for r in fy2_cands if r["vlm_is_teen"]]
    fy2_tier3 = [r for r in fy2_cands if r["in_ccip_band"]]
    if fy2_tier1:
        best_fy2 = min(fy2_tier1, key=lambda r: (r["style_dist"], abs(r["ccip_to_fy1"] - 0.89)))
    elif fy2_tier2:
        best_fy2 = min(fy2_tier2, key=lambda r: (min(abs(r["ccip_to_fy1"] - 0.85), abs(r["ccip_to_fy1"] - 0.93)), r["style_dist"]))
    elif fy2_tier3:
        best_fy2 = min(fy2_tier3, key=lambda r: (r["style_dist"], abs(r["ccip_to_fy1"] - 0.89)))
    else:
        best_fy2 = min(fy2_cands, key=lambda r: (abs((r["ccip_to_fy1"] or 0.0) - 0.89), r["style_dist"]))
    picks_idx["fy_body2"] = best_fy2["idx"]
    picks_rec["fy_body2"] = best_fy2

    # Compute 6x6 CCIP & masked-CLIP style-distance matrices on selected 6 picks + across 12-pools
    pick_ccip_mat: dict[str, dict[str, float | None]] = {c: {} for c in ALL_ORDER}
    pick_style_mat: dict[str, dict[str, float | None]] = {c: {} for c in ALL_ORDER}
    pool_ccip_mean: dict[str, dict[str, float | None]] = {c: {} for c in ALL_ORDER}

    for ca in ALL_ORDER:
        ia = picks_idx[ca] - 1
        fea, sea = face_embs[ca][ia], style_embs[ca][ia]
        for cb in ALL_ORDER:
            ib = picks_idx[cb] - 1
            feb, seb = face_embs[cb][ib], style_embs[cb][ib]
            pick_ccip_mat[ca][cb] = round(ccip_sim(fea, feb), 4) if (fea is not None and feb is not None) else None
            pick_style_mat[ca][cb] = cosine_distance(sea, seb) if (sea is not None and seb is not None) else None
            va = [e for e in face_embs[ca][:12] if e is not None]
            vb = [e for e in face_embs[cb][:12] if e is not None]
            if va and vb:
                pool_ccip_mean[ca][cb] = round(float(np.mean([ccip_sim(x, y) for xi, x in enumerate(va) for yi, y in enumerate(vb) if not (ca == cb and xi == yi)])), 4)
            else:
                pool_ccip_mean[ca][cb] = None

    # Build visuals and save reports
    cast_sheet = build_cast_sheet(records, picks_idx, out_dir / "cast_sheet_v2.png")
    sel_sheet = build_selected_row_sheet(picks_rec, out_dir / "selected_row.png")

    picked_paths = {cid: Path(picks_rec[cid]["path"]) for cid in ALL_ORDER}
    (out_dir / "picks.json").write_text(json.dumps({k: str(v) for k, v in picked_paths.items()}, indent=2))
    rescore = rescore_v66_and_v68_relative(picked_paths, out_path=out_dir / "relative_rescore_v66_v68.json")

    style_md = _markdown_matrix("Masked CLIP Style-Distance Matrix (Selected 6 Picks, 0=identical style)", ALL_ORDER, pick_style_mat, ".4f")
    ccip_md = (
        _markdown_matrix("Picked-6 Pairwise CCIP Matrix (1-to-1)", ALL_ORDER, pick_ccip_mat, ".4f")
        + "\n"
        + _markdown_matrix("12-Candidate Pool Mean CCIP Matrix", ALL_ORDER, pool_ccip_mean, ".4f")
    )
    fy2_lines = ["### fy_body2 Epoch Derivation Candidates (`derive_epoch_reference` from fy_body1)", "", "| # | Strength | CCIP to fy_body1 | Band [0.85,0.93] | VLM Age | Style Dist |", "|---|---|---|---|---|---|"]
    for r in records["fy_body2"]:
        mark = " **PICK**" if r["idx"] == picks_idx["fy_body2"] else ""
        fy2_lines.append(f"| {r['idx']:02d}{mark} | {r['strength']:.2f} | {r['ccip_to_fy1']} | {r['in_ccip_band']} | {r['vlm_age_band']} ({r['vlm_reason']}) | {r['style_dist']} |")
    fy2_md = "\n".join(fy2_lines) + "\n"

    (out_dir / "style_matrix.md").write_text(style_md)
    (out_dir / "ccip_matrix.md").write_text(ccip_md)
    (out_dir / "fy_body2_epoch_table.md").write_text(fy2_md)
    (out_dir / "summary.json").write_text(json.dumps({
        "picks_idx": picks_idx,
        "picks_rec": picks_rec,
        "fy1_13_stats": records["fy_body1"][12] if len(records["fy_body1"]) > 12 else None,
        "pick_style_mat": pick_style_mat,
        "pick_ccip_mat": pick_ccip_mat,
        "pool_ccip_mean": pool_ccip_mean,
        "relative_rescore_summary": {
            "v66_phase1": f"{rescore['v66_phase1']['passed']}/{rescore['v66_phase1']['tested']}",
            "v68_baseline": f"{rescore['v68_baseline']['passed']}/{rescore['v68_baseline']['tested']}",
        },
        "artifacts": {
            "cast_sheet_v2": str(cast_sheet),
            "selected_row": str(sel_sheet),
            "picks_json": str(out_dir / "picks.json"),
            "relative_rescore": str(out_dir / "relative_rescore_v66_v68.json"),
        },
    }, indent=2))

    print("\n" + style_md + "\n" + ccip_md + "\n" + fy2_md)
    print(f"Relative rescore: v66={rescore['v66_phase1']['passed']}/{rescore['v66_phase1']['tested']}, v68={rescore['v68_baseline']['passed']}/{rescore['v68_baseline']['tested']}")
    print(f"Outputs -> {sel_sheet} , {cast_sheet}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
