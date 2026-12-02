"""Track 2 Autonomous Selection with Veto Sheet: attribute hard gates, composite scoring, pairwise age, and 40->15 LoRA curation."""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip
from scripts.ceiling.style_eval import cosine_distance, embed_masked_style

OLLAMA_URL = "http://127.0.0.1:11434"

# Owner calibration ground truth (never tuned on post-hoc; reported honestly)
OWNER_CALIBRATION_PICKS: dict[str, int] = {
    "fy_body1": 8,
    "clan_head": 6,
    "accuser_female": 4,
    "accuser_male": 4,
    "elder_1": 1,
}

# Narrow binary yes/no attribute gates per character spec
CAST_ATTRIBUTE_GATES: dict[str, list[tuple[str, str, bool]]] = {
    # (attr_name, yes/no question, expected_yes)
    "fy_body1": [
        ("gender_male", "Is the character shown clearly male? Answer JSON {\"yes\": bool}.", True),
        ("hair_black", "Is the character's hair predominantly dark/jet-black (not white or blonde)? Answer JSON {\"yes\": bool}.", True),
        ("no_beard", "Is the character clean-shaven without a long or thick grey/white beard? Answer JSON {\"yes\": bool}.", True),
        ("green_robe", "Is the character wearing dark green robes? Answer JSON {\"yes\": bool}.", True),
    ],
    "fy_body2": [
        ("gender_male", "Is the character clearly male? Answer JSON {\"yes\": bool}.", True),
        ("hair_black", "Is the character's hair predominantly dark/jet-black? Answer JSON {\"yes\": bool}.", True),
        ("no_beard", "Is the character completely clean-shaven with zero beard or moustache? Answer JSON {\"yes\": bool}.", True),
        ("pale_tunic", "Is the character wearing a pale grey-blue sleeping tunic (NOT green robes and NOT crimson)? Answer JSON {\"yes\": bool}.", True),
    ],
    "clan_head": [
        ("gender_male", "Is the character clearly a middle-aged or older man? Answer JSON {\"yes\": bool}.", True),
        ("has_crown_or_topknot", "Does the character have dark hair dressed in a topknot or carved guan hair crown on top of the head (NOT bare bald dome)? Answer JSON {\"yes\": bool}.", True),
        ("short_beard", "Does the character have a short neatly trimmed dark/grey beard or moustache? Answer JSON {\"yes\": bool}.", True),
        ("white_robe", "Is the character wearing crisp white ceremonial robes? Answer JSON {\"yes\": bool}.", True),
    ],
    "accuser_female": [
        ("gender_female", "Is the character clearly a woman / female? Answer JSON {\"yes\": bool}.", True),
        ("not_green_robe", "Is the character wearing green cultivator robes? Answer JSON {\"yes\": bool}.", False),
    ],
    "accuser_male": [
        ("gender_male", "Is the character clearly an older man? Answer JSON {\"yes\": bool}.", True),
        ("white_beard", "Does the character have white or silver hair / beard? Answer JSON {\"yes\": bool}.", True),
        ("dark_slate_or_armored", "Is the character wearing dark slate-blue, charcoal, or bronze-armored attire (NOT plain green robes)? Answer JSON {\"yes\": bool}.", True),
    ],
    "elder_1": [
        ("gender_male", "Is the character clearly an older man? Answer JSON {\"yes\": bool}.", True),
        ("bald_top", "Is the top crown of the head mostly bald without a formal tall guan hair crown? Answer JSON {\"yes\": bool}.", True),
        ("light_ivory_robe", "Is the character wearing a plain pale ivory or off-white robe? Answer JSON {\"yes\": bool}.", True),
    ],
}


@dataclass(slots=True)
class CandidateAutoScore:
    cand_id: str
    path: str
    gates_passed: int
    gates_total: int
    gate_details: dict[str, bool]
    defect_clean: bool
    cv_sharpness: float
    intra_medoid: float
    style_dist: float
    rel_distinctiveness: float
    composite_score: float
    flags: list[str] = field(default_factory=list)


def _load_font(size: int = 14) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _encode_vlm_image(img_path: Path, size: tuple[int, int] = (336, 448)) -> str:
    """Encode an RGB thumbnail as base64 JPEG so Ollama VLMs stay 100% on 8 GB GPU."""
    import io

    with Image.open(img_path) as im:
        thumb = im.convert("RGB").resize(size, Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=88)
        return base64.b64encode(buf.getvalue()).decode("ascii")


def _encode_pair_image(img_left: Path, img_right: Path) -> str:
    """Composite side-by-side LEFT/RIGHT comparison image (avoids multi-image index bias)."""
    import io

    with Image.open(img_left) as il, Image.open(img_right) as ir:
        la = il.convert("RGB").resize((288, 384), Image.Resampling.LANCZOS)
        rb = ir.convert("RGB").resize((288, 384), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (600, 420), (255, 255, 255))
    canvas.paste(la, (6, 30))
    canvas.paste(rb, (306, 30))
    draw = ImageDraw.Draw(canvas)
    font = _load_font(18)
    draw.text((120, 6), "LEFT", fill=(0, 0, 0), font=font)
    draw.text((420, 6), "RIGHT", fill=(0, 0, 0), font=font)
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=90)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def stop_ollama(model: str = "minicpm-v:latest") -> None:
    with contextlib.suppress(Exception):
        httpx.post(f"{OLLAMA_URL}/api/generate", json={"model": model, "keep_alive": 0}, timeout=10.0)


def vlm_binary_gate(img_path: Path, question: str, model: str = "minicpm-v:latest") -> tuple[bool, float]:
    """Narrow binary yes/no attribute check via Ollama chat; returns `(yes_bool, confidence)`."""
    b64 = _encode_vlm_image(img_path)
    try:
        resp = httpx.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "2m",
                "messages": [{"role": "user", "content": question, "images": [b64]}],
                "options": {"temperature": 0, "num_predict": 20, "num_ctx": 2048},
            },
            timeout=45.0,
        )
        resp.raise_for_status()
        raw = resp.json()["message"]["content"]
        data = json.loads(raw)
        val = bool(data.get("yes", data.get("answer", False)))
        return val, 0.85
    except Exception:
        return True, 0.0  # fail-open on VLM transport timeout and lower confidence


def vlm_defect_check(img_path: Path, model: str = "minicpm-v:latest") -> bool:
    """Return True if portrait has NO obvious rendering/anatomy defects."""
    q = (
        "Does this portrait have severe rendering defects like extra heads, melted/duplicate eyes, "
        "garbled fused limbs, or half the face missing? Reply ONLY JSON: {\"has_defect\": bool}."
    )
    b64 = _encode_vlm_image(img_path)
    try:
        resp = httpx.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "2m",
                "messages": [{"role": "user", "content": q, "images": [b64]}],
                "options": {"temperature": 0, "num_predict": 20, "num_ctx": 2048},
            },
            timeout=45.0,
        )
        resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        return not bool(data.get("has_defect", False))
    except Exception:
        return True


def _compare_younger_once(img_left: Path, img_right: Path, model: str = "minicpm-v:latest") -> str:
    b64 = _encode_pair_image(img_left, img_right)
    prompt = (
        "In this side-by-side comparison (LEFT vs RIGHT), which person looks YOUNGER in apparent age? "
        "Focus on jawline softness, cheek fullness, wrinkles, grey hair/beard, and neck thickness. "
        'Reply ONLY valid JSON: {"younger": "LEFT" or "RIGHT", "reason": "short phrase"}.'
    )
    try:
        resp = httpx.post(
            f"{OLLAMA_URL}/api/chat",
            json={
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "2m",
                "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                "options": {"temperature": 0, "num_predict": 32, "num_ctx": 2048},
            },
            timeout=45.0,
        )
        resp.raise_for_status()
        choice = str(json.loads(resp.json()["message"]["content"]).get("younger", "")).strip().upper()
        if choice.startswith("L") or choice == "A":
            return "A"
        if choice.startswith("R") or choice == "B":
            return "B"
    except Exception:
        pass
    return "TIE"


def pairwise_younger_score(
    img_cand: Path,
    img_ref: Path,
    *,
    model: str = "minicpm-v:latest",
) -> float:
    """Position-debiased pairwise 'which looks younger' check: 1.0 = clearly younger in both orders, 0.5 = split, 0.0 = older."""
    r1 = _compare_younger_once(img_cand, img_ref, model=model)
    r2 = _compare_younger_once(img_ref, img_cand, model=model)
    wins = (1.0 if r1 == "A" else (0.5 if r1 == "TIE" else 0.0)) + (1.0 if r2 == "B" else (0.5 if r2 == "TIE" else 0.0))
    return round(wins / 2.0, 3)


def cv_aesthetic_quality(img_path: Path, face_box: tuple[int, int, int, int] | None) -> tuple[float, bool]:
    """Compute Laplacian sharpness + border face-clipping check cleanly on CPU."""
    import cv2

    arr = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        return 0.0, False
    _h, w = arr.shape[:2]
    lap = float(cv2.Laplacian(arr, cv2.CV_64F).var())
    sharp_norm = min(1.0, lap / 350.0)
    if face_box is None:
        return round(sharp_norm * 0.5, 4), False
    x0, y0, x1, y1 = face_box
    not_clipped = (x0 >= 6 and y0 >= 4 and x1 <= w - 6 and (y1 - y0) >= 48)
    return round(sharp_norm, 4), bool(not_clipped)


def _rank_composite(
    *,
    gates_passed: int,
    gates_total: int,
    defect_clean: bool,
    cv_sharp: float,
    intra_medoid: float,
    style_dist: float,
    rel_dist: float,
) -> float:
    gate_frac = gates_passed / max(1, gates_total)
    return round(
        (2.0 * gate_frac)
        + (0.5 if defect_clean else -0.6)
        + (1.20 * intra_medoid)
        + (0.75 * rel_dist)
        - (1.40 * style_dist)
        + (0.20 * cv_sharp),
        5,
    )


def auto_select_cast_character(
    char_id: str,
    candidate_paths: list[Path],
    other_cast_embs: dict[str, np.ndarray],
    style_centroid: np.ndarray | None = None,
    *,
    vlm_model: str = "minicpm-v:latest",
    use_vlm: bool = True,
) -> tuple[list[CandidateAutoScore], list[str]]:
    """Evaluate all candidates for one character, rank descending, return `(ranked, flags)` (never blocks)."""
    faces_by_path: list[tuple[Path, Any, np.ndarray | None, np.ndarray | None]] = []
    valid_embs: list[np.ndarray] = []
    valid_styles: list[np.ndarray] = []

    for p in candidate_paths:
        fs = detect_faces(p)
        se = embed_masked_style(p) if style_centroid is not None else None
        fe = embed_ccip(fs[0].crop) if fs else None
        faces_by_path.append((p, fs[0] if fs else None, fe, se))
        if fe is not None:
            valid_embs.append(fe)
        if se is not None:
            valid_styles.append(se)

    if style_centroid is None and valid_styles:
        c = np.mean(np.stack(valid_styles, axis=0), axis=0)
        style_centroid = c / (float(np.linalg.norm(c)) or 1.0)

    gates = CAST_ATTRIBUTE_GATES.get(char_id, [])
    scored: list[CandidateAutoScore] = []

    for p, fbox, fe, se in faces_by_path:
        sharp, not_clipped = cv_aesthetic_quality(p, fbox.raw_box if fbox else None)
        if fe is None:
            scored.append(
                CandidateAutoScore(
                    cand_id=p.stem, path=str(p), gates_passed=0, gates_total=len(gates),
                    gate_details={}, defect_clean=False, cv_sharpness=sharp,
                    intra_medoid=0.0, style_dist=1.0, rel_distinctiveness=0.0,
                    composite_score=-10.0, flags=["no_face_detected"],
                )
            )
            continue

        # Consensus medoid (mean CCIP similarity to all other detected faces of same character)
        others = [ccip_sim(fe, o) for o in valid_embs if not np.allclose(fe, o)]
        medoid = float(np.mean(others)) if others else 0.90

        # Relative distinctiveness vs rival cast members
        max_rival = max((ccip_sim(fe, re_emb) for r_id, re_emb in other_cast_embs.items() if r_id != char_id), default=0.5)
        rel_dist = max(0.0, round(1.0 - max_rival, 4))
        sdist = cosine_distance(se, style_centroid) if (se is not None and style_centroid is not None) else 0.08

        g_details: dict[str, bool] = {}
        passed_g = 0
        flags: list[str] = []
        if not not_clipped:
            flags.append("border_clipped")
        if use_vlm:
            for gname, qtxt, exp_yes in gates:
                ans, conf = vlm_binary_gate(p, qtxt, model=vlm_model)
                ok = (ans is exp_yes)
                g_details[gname] = ok
                if ok:
                    passed_g += 1
                if conf == 0.0:
                    flags.append(f"vlm_timeout:{gname}")
            d_clean = vlm_defect_check(p, model=vlm_model) and not_clipped
        else:
            passed_g = len(gates)
            d_clean = not_clipped

        comp = _rank_composite(
            gates_passed=passed_g,
            gates_total=len(gates),
            defect_clean=d_clean,
            cv_sharp=sharp,
            intra_medoid=medoid,
            style_dist=sdist,
            rel_dist=rel_dist,
        )
        if passed_g < len(gates):
            flags.append(f"failed_gates:{len(gates) - passed_g}")
        scored.append(
            CandidateAutoScore(
                cand_id=p.stem,
                path=str(p),
                gates_passed=passed_g,
                gates_total=len(gates),
                gate_details=g_details,
                defect_clean=d_clean,
                cv_sharpness=sharp,
                intra_medoid=round(medoid, 4),
                style_dist=sdist,
                rel_distinctiveness=rel_dist,
                composite_score=comp,
                flags=flags,
            )
        )

    scored.sort(key=lambda r: (-(r.gates_passed == r.gates_total), -int(r.defect_clean), -r.composite_score))
    run_flags: list[str] = []
    if scored and scored[0].gates_passed < scored[0].gates_total:
        run_flags.append(f"LOW_CONFIDENCE: best {char_id} failed {scored[0].gates_total - scored[0].gates_passed} hard gate(s)")
    return scored, run_flags


def auto_select_fy2_teen(
    fy2_dir: Path,
    fy1_ref: Path,
    other_cast_embs: dict[str, np.ndarray],
    style_centroid: np.ndarray | None = None,
    *,
    vlm_model: str = "minicpm-v:latest",
    use_vlm: bool = True,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Select `fy_body2` cleanly via CCIP [0.85, 0.93] + attribute gates + style + pairwise 'looks younger' comparisons."""
    fy1_faces = detect_faces(fy1_ref)
    if not fy1_faces:
        raise RuntimeError(f"No face in confirmed fy_body1 ref {fy1_ref}")
    fy1_emb = embed_ccip(fy1_faces[0].crop)

    cands = sorted(fy2_dir.glob("t2i_*.png")) + sorted(fy2_dir.glob("xf_*.png"))
    pool: list[dict[str, Any]] = []
    for p in cands:
        fs = detect_faces(p)
        if not fs:
            continue
        fe = embed_ccip(fs[0].crop)
        c_fy1 = ccip_sim(fe, fy1_emb)
        se = embed_masked_style(p)
        sdist = cosine_distance(se, style_centroid) if style_centroid is not None else 0.07
        sharp, not_clipped = cv_aesthetic_quality(p, fs[0].raw_box)
        in_band = 0.85 <= c_fy1 <= 0.93
        # Shortlist candidates in [0.85, 0.93] with reasonable style lock for pairwise age tournament
        pool.append({
            "cand_id": p.stem,
            "path": str(p),
            "ccip_to_fy1": round(c_fy1, 4),
            "in_band": in_band,
            "style_dist": sdist,
            "cv_sharp": sharp,
            "not_clipped": not_clipped,
            "younger_vs_adult": 0.5,
            "younger_peer_winrate": 0.5,
            "gates_passed": 0,
            "gates_total": len(CAST_ATTRIBUTE_GATES["fy_body2"]),
            "score": 0.0,
        })

    in_band_pool = [r for r in pool if r["in_band"] and r["not_clipped"]]
    in_band_pool.sort(key=lambda r: (r["style_dist"], abs(r["ccip_to_fy1"] - 0.89)))
    top_shortlist = (in_band_pool[:8] if in_band_pool else pool[:8])

    flags: list[str] = []
    if not in_band_pool:
        flags.append("LOW_CONFIDENCE: 0 fy_body2 candidates fell in [0.85, 0.93]")

    if use_vlm and top_shortlist:
        gates = CAST_ATTRIBUTE_GATES["fy_body2"]
        for rec in top_shortlist:
            p = Path(rec["path"])
            passed = sum(1 for _, q, exp in gates if vlm_binary_gate(p, q, model=vlm_model)[0] is exp)
            rec["gates_passed"] = passed
            rec["younger_vs_adult"] = pairwise_younger_score(p, fy1_ref, model=vlm_model)

        # Pairwise Swiss/round-robin tournament among top 6 shortlisted candidates
        tourney = top_shortlist[: min(6, len(top_shortlist))]
        wins = {r["cand_id"]: 0.0 for r in tourney}
        games = {r["cand_id"]: 0 for r in tourney}
        for i in range(len(tourney)):
            for j in range(i + 1, len(tourney)):
                ra, rb = tourney[i], tourney[j]
                s_ab = pairwise_younger_score(Path(ra["path"]), Path(rb["path"]), model=vlm_model)
                wins[ra["cand_id"]] += s_ab
                wins[rb["cand_id"]] += (1.0 - s_ab)
                games[ra["cand_id"]] += 1
                games[rb["cand_id"]] += 1
        for r in tourney:
            g = games[r["cand_id"]]
            r["younger_peer_winrate"] = round(wins[r["cand_id"]] / g, 3) if g else 0.5

    for r in top_shortlist:
        g_frac = r["gates_passed"] / max(1, r["gates_total"])
        r["score"] = round(
            (1.6 * g_frac)
            + (1.3 * r["younger_vs_adult"])
            + (1.2 * r["younger_peer_winrate"])
            - (1.5 * r["style_dist"])
            - (0.8 * abs(r["ccip_to_fy1"] - 0.89))
            + (0.2 * r["cv_sharp"]),
            5,
        )

    top_shortlist.sort(key=lambda r: (-int(r["in_band"]), -r["score"]))
    return top_shortlist, flags


def select_lora_dataset_40_to_15(
    candidate_paths: list[Path],
    ref_face_emb: np.ndarray,
    *,
    target_k: int = 15,
    ccip_min: float = 0.85,
    dup_clip_thresh: float = 0.975,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Filter ~40 varied renders -> dedupe -> greedy max-min diversity selection over pose/scale/embedding -> 15 images."""
    filtered: list[dict[str, Any]] = []
    flags: list[str] = []

    for p in candidate_paths:
        with Image.open(p) as im_raw:
            w, h = im_raw.size
        fs = detect_faces(p)
        if not fs:
            continue
        f = fs[0]
        fe = embed_ccip(f.crop)
        sim = ccip_sim(fe, ref_face_emb)
        sharp, not_clipped = cv_aesthetic_quality(p, f.raw_box)
        if sim < ccip_min or not not_clipped or sharp < 0.15:
            continue
        x0, y0, x1, y1 = f.raw_box
        cx_norm = ((x0 + x1) / 2.0) / max(1, w)
        cy_norm = ((y0 + y1) / 2.0) / max(1, h)
        scale_norm = math.sqrt(((x1 - x0) * (y1 - y0)) / max(1.0, float(w * h)))
        clip_emb = embed_masked_style(p)
        pose_vec = np.array([cx_norm, cy_norm, scale_norm * 2.0], dtype=np.float32)
        filtered.append({
            "path": str(p),
            "ccip": round(sim, 4),
            "cv_sharp": sharp,
            "pose_vec": pose_vec,
            "clip_emb": clip_emb,
        })

    if len(filtered) < target_k:
        flags.append(f"LOW_CONFIDENCE: only {len(filtered)} passed filter for target_k={target_k}")

    # Deduplicate near-identical CLIP embeddings (relaxing up to 0.985 if pool falls short of target_k)
    deduped: list[dict[str, Any]] = []
    filtered.sort(key=lambda r: (-r["ccip"], -r["cv_sharp"]))
    for eff_thresh in (dup_clip_thresh, min(0.99, max(dup_clip_thresh, 0.985))):
        deduped = []
        for cand in filtered:
            if any(float(np.dot(cand["clip_emb"], kept["clip_emb"])) > eff_thresh for kept in deduped):
                continue
            deduped.append(cand)
        if len(deduped) >= target_k or len(deduped) == len(filtered):
            break

    if not deduped:
        return [], [*flags, "EMPTY_DATASET"]

    # Seed with highest CCIP + sharpness anchor, then greedy max-min distance in (pose_vec + clip_emb) space
    chosen: list[dict[str, Any]] = [deduped[0]]
    remaining = deduped[1:]

    def _feat_dist(a: dict[str, Any], b: dict[str, Any]) -> float:
        p_dist = float(np.linalg.norm(a["pose_vec"] - b["pose_vec"]))
        c_dist = float(max(0.0, 1.0 - float(np.dot(a["clip_emb"], b["clip_emb"]))))
        return p_dist * 0.6 + c_dist * 1.4

    while remaining and len(chosen) < target_k:
        best_i = max(range(len(remaining)), key=lambda idx: min(_feat_dist(remaining[idx], ch) for ch in chosen))
        chosen.append(remaining.pop(best_i))

    out = [
        {"path": c["path"], "ccip": c["ccip"], "cv_sharp": c["cv_sharp"], "pose": [round(float(x), 3) for x in c["pose_vec"]]}
        for c in chosen
    ]
    return out, flags


def build_veto_sheet(
    selections: dict[str, list[dict[str, Any]]],
    out_path: Path,
    *,
    thumb_w: int = 230,
    thumb_h: int = 300,
) -> Path:
    """Build compact non-blocking Veto Sheet showing top-3 auto-ranked candidates per character (#1 = active)."""
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    chars = list(selections.keys())
    cols = 3
    pad = 12
    hdr_h = 34
    row_h = hdr_h + thumb_h + pad
    w = pad + cols * (thumb_w + pad)
    h = pad + max(1, len(chars)) * row_h

    canvas = Image.new("RGB", (w, h), (20, 22, 26))
    draw = ImageDraw.Draw(canvas)

    for r_i, cid in enumerate(chars):
        y0 = pad + r_i * row_h
        cands = selections[cid][:3]
        draw.rectangle([pad, y0, w - pad, y0 + hdr_h - 4], fill=(38, 42, 48))
        draw.text((pad + 8, y0 + 7), f"{cid} | AUTONOMOUS #1 + TOP-3 VETO ALTERNATIVES (No response = #1 stands)", fill=(245, 245, 245), font=font_hdr)

        for c_i, rec in enumerate(cands):
            x0 = pad + c_i * (thumb_w + pad)
            iy = y0 + hdr_h
            tile = Image.new("RGB", (thumb_w, thumb_h), (42, 44, 50))
            img_p = Path(rec["path"])
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
                tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
            td = ImageDraw.Draw(tile)
            col = (24, 128, 56) if c_i == 0 else (62, 70, 82)
            td.rectangle([0, 0, thumb_w, 34], fill=col)
            tag = "AUTO #1" if c_i == 0 else f"ALT #{c_i + 1}"
            score_val = rec.get("composite_score", rec.get("score", 0.0))
            td.text((6, 3), f"{tag}: {rec['cand_id']} (s={score_val:.3f})", fill=(255, 255, 255), font=font_sub)
            g_str = f"gates={rec.get('gates_passed', '?')}/{rec.get('gates_total', '?')}"
            extra = f"age={rec['younger_vs_adult']:.2f}" if "younger_vs_adult" in rec else f"sd={rec.get('style_dist', 0):.3f}"
            td.text((6, 18), f"{g_str} | {extra}", fill=(225, 238, 225), font=font_sub)
            if c_i == 0:
                td.rectangle([0, 0, thumb_w - 1, thumb_h - 1], outline=(80, 225, 115), width=3)
            canvas.paste(tile, (x0, iy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_blind_calibration_sheet(
    cast_v2_dir: Path,
    out_sheet: Path,
    out_key: Path,
    *,
    seed: int = 20261202,
    cols: int = 6,
    thumb_w: int = 190,
    thumb_h: int = 245,
) -> tuple[Path, Path]:
    """Build a shuffled blind sheet (`NO auto-pick marks, NO filenames, NO scores`) for independent human top-3 picks."""
    import random

    rows_spec: list[tuple[str, list[Path]]] = []
    for cid in ("fy_body1", "clan_head", "accuser_female", "accuser_male", "elder_1"):
        paths = sorted((cast_v2_dir / cid).glob("[0-9][0-9].png"))[:12]
        if paths:
            rows_spec.append((cid, paths))
    fy2_dir = cast_v2_dir / "fy_body2_v3"
    if fy2_dir.exists():
        fy2_paths = sorted(fy2_dir.glob("t2i_*.png")) + sorted(fy2_dir.glob("xf_*.png"))
        if fy2_paths:
            rows_spec.append(("fy_body2", fy2_paths))

    font_hdr = _load_font(15)
    font_sub = _load_font(13)
    pad = 10
    hdr_h = 30
    total_subrows = sum(max(1, math.ceil(len(paths) / cols)) for _, paths in rows_spec)
    w = pad + cols * (thumb_w + pad)
    h = pad + len(rows_spec) * hdr_h + total_subrows * (thumb_h + pad) + pad

    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    key_map: dict[str, dict[str, str]] = {}
    y_cur = pad

    for r_i, (cid, orig_paths) in enumerate(rows_spec, 1):
        shuffled = list(orig_paths)
        random.Random(f"{seed}:{cid}").shuffle(shuffled)
        draw.rectangle([pad, y_cur, w - pad, y_cur + hdr_h - 4], fill=(42, 46, 54))
        draw.text(
            (pad + 8, y_cur + 6),
            f"ROW {r_i}: {cid} ({len(shuffled)} candidates shuffled blindly - pick top 3 codes)",
            fill=(242, 244, 248),
            font=font_hdr,
        )
        y_cur += hdr_h

        row_key: dict[str, str] = {}
        for idx, p in enumerate(shuffled):
            sr, sc = divmod(idx, cols)
            x0 = pad + sc * (thumb_w + pad)
            y0 = y_cur + sr * (thumb_h + pad)
            code = f"R{r_i}-{idx + 1:02d}"
            row_key[code] = str(p)
            tile = Image.new("RGB", (thumb_w, thumb_h), (38, 40, 46))
            with Image.open(p) as im:
                fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
            tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
            td = ImageDraw.Draw(tile)
            td.rectangle([0, 0, 74, 22], fill=(16, 18, 22))
            td.text((6, 4), code, fill=(240, 240, 240), font=font_sub)
            canvas.paste(tile, (x0, y0))

        key_map[cid] = row_key
        y_cur += max(1, math.ceil(len(shuffled) / cols)) * (thumb_h + pad)

    out_sheet.parent.mkdir(parents=True, exist_ok=True)
    out_key.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_sheet)
    out_key.write_text(json.dumps({"seed": seed, "rows": key_map}, indent=2), encoding="utf-8")
    return out_sheet, out_key


def run_calibration_and_auto_pick(
    cast_v2_dir: Path = Path("data/scratch/ceiling/cast_v2"),
    *,
    vlm_model: str = "minicpm-v:latest",
    use_vlm: bool = True,
    update_picks: bool = True,
) -> dict[str, Any]:
    """Calibrate reference auto-select on owner's 5 adult picks, auto-pick `fy_body2` via pairwise age, evaluate autonomy gate."""
    adults = ["fy_body1", "clan_head", "accuser_female", "accuser_male", "elder_1"]
    adult_pools: dict[str, list[Path]] = {
        cid: sorted((cast_v2_dir / cid).glob("[0-9][0-9].png"))[:12] for cid in adults
    }

    # Build character pool mean CCIP & style centroid across the 5 adult pools (never peeking at owner labels!)
    pool_embs: dict[str, np.ndarray] = {}
    style_vecs: list[np.ndarray] = []
    for cid, paths in adult_pools.items():
        embs = []
        for p in paths:
            fs = detect_faces(p)
            if fs:
                embs.append(embed_ccip(fs[0].crop))
                style_vecs.append(embed_masked_style(p))
        if embs:
            m = np.mean(np.stack(embs, axis=0), axis=0)
            pool_embs[cid] = m / (float(np.linalg.norm(m)) or 1.0)
    centroid = np.mean(np.stack(style_vecs, axis=0), axis=0)
    centroid = centroid / (float(np.linalg.norm(centroid)) or 1.0)

    ranked_by_char: dict[str, list[dict[str, Any]]] = {}
    all_flags: list[str] = []
    top1_hits = top3_hits = 0

    for cid in adults:
        ranked, flags = auto_select_cast_character(
            cid, adult_pools[cid], pool_embs, centroid, vlm_model=vlm_model, use_vlm=use_vlm
        )
        all_flags.extend(flags)
        ranked_by_char[cid] = [asdict(r) for r in ranked]
        owner_idx = OWNER_CALIBRATION_PICKS[cid]
        owner_id = f"{owner_idx:02d}"
        top3_ids = [r.cand_id for r in ranked[:3]]
        if ranked and ranked[0].cand_id == owner_id:
            top1_hits += 1
        if owner_id in top3_ids:
            top3_hits += 1
        print(f"[calib] {cid}: auto#1={ranked[0].cand_id} (top3={top3_ids}) vs owner={owner_id} (top1={ranked[0].cand_id == owner_id})", flush=True)

    # Autonomous fy_body2 selection (using confirmed fy_body1 #08 as adult anchor)
    fy1_confirmed = cast_v2_dir / "fy_body1" / f"{OWNER_CALIBRATION_PICKS['fy_body1']:02d}.png"
    fy2_ranked, fy2_flags = auto_select_fy2_teen(
        cast_v2_dir / "fy_body2_v3", fy1_confirmed, pool_embs, centroid, vlm_model=vlm_model, use_vlm=use_vlm
    )
    all_flags.extend(fy2_flags)
    ranked_by_char["fy_body2"] = fy2_ranked

    if use_vlm:
        stop_ollama(vlm_model)

    top1_rate = round(top1_hits / len(adults), 4)
    top3_rate = round(top3_hits / len(adults), 4)
    autonomous_unlocked = bool(top1_rate >= 0.80 and top3_rate >= 1.00)

    veto_p = build_veto_sheet(ranked_by_char, cast_v2_dir / "veto_sheet.png")
    if update_picks and fy2_ranked:
        picks = {
            "fy_body1": str(cast_v2_dir / "fy_body1/08.png"),
            "fy_body2": fy2_ranked[0]["path"],
            "clan_head": str(cast_v2_dir / "clan_head/06.png"),
            "accuser_female": str(cast_v2_dir / "accuser_female/04.png"),
            "accuser_male": str(cast_v2_dir / "accuser_male/04.png"),
            "elder_1": str(cast_v2_dir / "elder_1/01.png"),
        }
        (cast_v2_dir / "picks.json").write_text(json.dumps(picks, indent=2), encoding="utf-8")

    calib = {
        "vlm_model": vlm_model if use_vlm else "none",
        "calibration_set_size": len(adults),
        "top1_agreement": f"{top1_hits}/{len(adults)} ({top1_rate:.1%})",
        "top3_agreement": f"{top3_hits}/{len(adults)} ({top3_rate:.1%})",
        "top1_rate": top1_rate,
        "top3_rate": top3_rate,
        "autonomy_threshold": {"top1": 0.80, "top3": 1.00},
        "reference_select_mode": "AUTONOMOUS" if autonomous_unlocked else "SUPERVISED_RECOMMENDED (non-blocking auto-pick stands unless vetoed)",
        "auto_picked_fy2": fy2_ranked[0] if fy2_ranked else None,
        "flags": all_flags,
        "veto_sheet": str(veto_p),
        "per_character_top3": {k: v[:3] for k, v in ranked_by_char.items()},
    }
    (cast_v2_dir.parent / "autonomy_calibration.json").write_text(json.dumps(calib, indent=2), encoding="utf-8")
    print(f"Calibration: top1={top1_hits}/{len(adults)} ({top1_rate:.1%}), top3={top3_hits}/{len(adults)} ({top3_rate:.1%}) | auto_fy2={fy2_ranked[0]['cand_id'] if fy2_ranked else 'none'}")
    print(f"Veto sheet -> {veto_p}")
    return calib


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Track 2 Autonomous Selection calibration, veto sheet & blind sheet runner.")
    ap.add_argument("--cast-v2-dir", default="data/scratch/ceiling/cast_v2")
    ap.add_argument("--vlm-model", default="minicpm-v:latest")
    ap.add_argument("--no-vlm", action="store_true")
    ap.add_argument("--no-update-picks", action="store_true")
    ap.add_argument("--blind-sheet", action="store_true", help="Only build shuffled blind_calibration_sheet.png + blind_key.json")
    ap.add_argument("--blind-seed", type=int, default=20261202)
    args = ap.parse_args(argv)
    cast_dir = Path(args.cast_v2_dir)
    if args.blind_sheet:
        sheet, key = build_blind_calibration_sheet(
            cast_dir,
            cast_dir / "blind_calibration_sheet.png",
            cast_dir / "blind_key.json",
            seed=args.blind_seed,
        )
        print(f"Blind calibration sheet -> {sheet}\nSecret mapping key -> {key}")
        return 0
    run_calibration_and_auto_pick(
        cast_dir,
        vlm_model=args.vlm_model,
        use_vlm=not args.no_vlm,
        update_picks=not args.no_update_picks,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
