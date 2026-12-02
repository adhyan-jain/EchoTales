"""Masked style embedding (CLIP ViT-L), style distance matrix, relative identity scoring, and v66/v68 rescoring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from scripts.ceiling.ccip_utils import ccip_sim, detect_faces, embed_ccip

_CLIP_REPO = "openai/clip-vit-large-patch14"
_CLIP_CACHE: dict[str, Any] = {}

DEFAULT_IDENTITY_GROUPS: dict[str, str] = {
    "fy_body1": "fang_yuan",
    "fy_body2": "fang_yuan",
}

# Canonical expected/forbidden cast keys per gold sentinel (shared with run_sentinels.py and rescore).
SENTINEL_CAST_MAP: dict[str, tuple[list[str], list[str]]] = {
    "s01_accuser1": (["accuser_male"], ["fy_body1", "clan_head"]),
    "s02_accuser4_female": (["accuser_female"], ["fy_body1"]),
    "s03_fy_cliff_calm": (["fy_body1"], ["clan_head"]),
    "s04_fy_laughing": (["fy_body1"], ["clan_head"]),
    "s05_crowd_reaction_laugh": ([], ["fy_body1"]),
    "s06_energy_surge_boom": (["fy_body1"], ["clan_head"]),
    "s07_clan_head_prayer": (["clan_head"], ["fy_body1", "fy_body2"]),
    "s08_elders_kowtow": ([], []),
    "s09_corridor_elder": (["elder_1"], ["clan_head", "fy_body1"]),
    "s10_bai_ning_bing_inset": ([], ["clan_head", "fy_body1"]),
    "s11_clan_head_window": (["clan_head"], ["fy_body1", "fy_body2"]),
    "s12_reborn_eyes_match_cut": (["fy_body2"], ["clan_head"]),
    "s13_young_palms_fist": (["fy_body2"], ["clan_head"]),
    "s14_reborn_window": (["fy_body2"], ["clan_head"]),
}


def _group_of(cid: str, identity_groups: dict[str, str] | None) -> str:
    if not identity_groups:
        return cid
    return identity_groups.get(cid, cid)


def _group_scores(scores: dict[str, float], identity_groups: dict[str, str] | None) -> list[tuple[str, float, str]]:
    """Aggregate raw per-ref scores into `(group, max_sim, winning_ref_id)` sorted descending."""
    best_by_group: dict[str, tuple[float, str]] = {}
    for cid, sim in scores.items():
        grp = _group_of(cid, identity_groups)
        prev = best_by_group.get(grp)
        if prev is None or sim > prev[0]:
            best_by_group[grp] = (sim, cid)
    return sorted(((g, s, c) for g, (s, c) in best_by_group.items()), key=lambda t: -t[1])


def _get_clip():
    if "clip" not in _CLIP_CACHE:
        import torch
        from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection

        proc = CLIPImageProcessor.from_pretrained(_CLIP_REPO, local_files_only=True)
        mod = CLIPVisionModelWithProjection.from_pretrained(_CLIP_REPO, local_files_only=True)
        device = "cpu"
        mod.eval().to(torch.device(device))
        _CLIP_CACHE["clip"] = (proc, mod, device)
    return _CLIP_CACHE["clip"]


def mask_face_and_background(img_path: str | Path, *, border_frac: float = 0.14) -> Image.Image:
    """Mask out YOLO face box(es) and outer background band so style embedding measures linework/shading/drapery."""
    with Image.open(img_path) as raw:
        im = raw.convert("RGB")
    w, h = im.size
    faces = detect_faces(img_path)
    masked = im.copy()
    draw = ImageDraw.Draw(masked)
    neutral = (128, 128, 128)
    bx = int(w * border_frac)
    by = int(h * 0.06)
    # Mask outer edges / studio backdrop
    draw.rectangle([0, 0, bx, h], fill=neutral)
    draw.rectangle([w - bx, 0, w, h], fill=neutral)
    draw.rectangle([0, 0, w, by], fill=neutral)
    # Mask detected face box(es) with small margin so identity features do not dominate style score
    for f in faces:
        fx0, fy0, fx1, fy1 = f.raw_box
        pad_x = max(4, int((fx1 - fx0) * 0.12))
        pad_y = max(4, int((fy1 - fy0) * 0.12))
        draw.rectangle([max(0, fx0 - pad_x), max(0, fy0 - pad_y), min(w, fx1 + pad_x), min(h, fy1 + pad_y)], fill=neutral)
    return masked


def embed_masked_style(img_path: str | Path) -> np.ndarray:
    """Compute L2-normalized CLIP ViT-L embedding on the face+border masked image."""
    import torch

    proc, mod, device = _get_clip()
    masked = mask_face_and_background(img_path)
    inputs = proc(images=masked, return_tensors="pt")
    pix = inputs["pixel_values"].to(torch.device(device))
    with torch.no_grad():
        emb = mod(pixel_values=pix).image_embeds[0].detach().cpu().numpy().astype(np.float32)
    norm = float(np.linalg.norm(emb)) or 1.0
    return emb / norm


def cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    return round(float(max(0.0, 1.0 - float(np.dot(a, b)))), 5)


def relative_identity_eval(
    face_embs: list[np.ndarray],
    expected_ids: list[str],
    candidate_refs: dict[str, np.ndarray],
    *,
    margin: float = 0.05,
    identity_groups: dict[str, str] | None = DEFAULT_IDENTITY_GROUPS,
) -> dict[str, Any]:
    """Relative group identity: expected group wins argmax across cast groups AND beats runner-up group by >= margin.

    By default `fy_body1` and `fy_body2` form one `fang_yuan` identity group so margin >= 0.05 is required
    only against non-Fang-Yuan cast; epoch accuracy is checked separately via story position and hair/attire.
    """
    if not candidate_refs:
        return {"status": "UNVERIFIED", "reason": "empty candidate_refs"}
    if not face_embs:
        return {"status": "FAIL" if expected_ids else "SKIPPED", "reason": "0 faces detected"}

    exp_groups = {_group_of(eid, identity_groups) for eid in expected_ids}
    best_overall: dict[str, Any] | None = None
    any_expected_pass = False
    for f_idx, fe in enumerate(face_embs):
        scores = {cid: float(ccip_sim(fe, ref_e)) for cid, ref_e in candidate_refs.items()}
        ranked_raw = sorted(scores.items(), key=lambda kv: -kv[1])
        ranked_grp = _group_scores(scores, identity_groups)

        top_grp, top_grp_s, top_raw_id = ranked_grp[0]
        if len(ranked_grp) > 1:
            run_grp, run_grp_s, run_raw_id = ranked_grp[1]
        else:
            run_grp, run_grp_s, run_raw_id = ("none", 0.0, "none")
        gap = round(top_grp_s - run_grp_s, 4)

        exp_char_best = max((scores[eid] for eid in expected_ids if eid in scores), default=None)
        exp_grp_best = max((s for g, s, _ in ranked_grp if g in exp_groups), default=None)

        matched_expected = bool(exp_groups and top_grp in exp_groups and gap >= margin)
        if matched_expected:
            any_expected_pass = True
        rec = {
            "face_idx": f_idx,
            "argmax_group": top_grp,
            "argmax_id": top_raw_id,
            "argmax_score": round(top_grp_s, 4),
            "runner_up_group": run_grp,
            "runner_up_id": run_raw_id,
            "runner_up_score": round(run_grp_s, 4),
            "margin": gap,
            "expected_best_score": round(exp_grp_best, 4) if exp_grp_best is not None else None,
            "expected_char_score": round(exp_char_best, 4) if exp_char_best is not None else None,
            "matched_expected": matched_expected,
            "all_scores": {k: round(v, 4) for k, v in ranked_raw},
            "group_scores": {g: round(s, 4) for g, s, _ in ranked_grp},
        }
        if best_overall is None or (
            matched_expected and not best_overall["matched_expected"]
        ) or (
            matched_expected == best_overall["matched_expected"]
            and (exp_grp_best or 0.0) > (best_overall["expected_best_score"] or 0.0)
        ):
            best_overall = rec

    if not expected_ids:
        return {"status": "SKIPPED", "detail": best_overall}

    assert best_overall is not None
    return {
        "status": "PASS" if any_expected_pass else "FAIL",
        "argmax_group": best_overall["argmax_group"],
        "argmax_id": best_overall["argmax_id"],
        "argmax_score": best_overall["argmax_score"],
        "runner_up_group": best_overall["runner_up_group"],
        "runner_up_id": best_overall["runner_up_id"],
        "runner_up_score": best_overall["runner_up_score"],
        "margin": best_overall["margin"],
        "expected_best_score": best_overall["expected_best_score"],
        "expected_char_score": best_overall["expected_char_score"],
        "reason": "ok" if any_expected_pass else (
            f"argmax={best_overall['argmax_group']}/{best_overall['argmax_id']} ({best_overall['argmax_score']}) "
            f"vs {best_overall['runner_up_group']} margin={best_overall['margin']:.3f} < {margin}"
            if best_overall["argmax_group"] in exp_groups
            else f"wrong argmax={best_overall['argmax_group']}/{best_overall['argmax_id']} ({best_overall['argmax_score']}) beat {sorted(exp_groups)}"
        ),
        "group_scores": best_overall["group_scores"],
        "all_scores": best_overall["all_scores"],
    }


def relative_identity_crowd_excl(
    face_embs: list[np.ndarray],
    forbidden_ids: list[str],
    candidate_refs: dict[str, np.ndarray],
    *,
    margin: float = 0.05,
    identity_groups: dict[str, str] | None = DEFAULT_IDENTITY_GROUPS,
) -> dict[str, Any]:
    """For crowd / unnamed panels where forbidden named cast group(s) must NOT win relative identity."""
    if not face_embs:
        return {"status": "FAIL", "reason": "0 faces detected"}
    forb_groups = {_group_of(fid, identity_groups) for fid in forbidden_ids}
    face_tops: list[tuple[float, str, str]] = []
    for f_idx, fe in enumerate(face_embs):
        scores = {cid: float(ccip_sim(fe, ref_e)) for cid, ref_e in candidate_refs.items()}
        ranked_grp = _group_scores(scores, identity_groups)
        top_grp, top_s, top_raw_id = ranked_grp[0]
        runner_s = ranked_grp[1][1] if len(ranked_grp) > 1 else 0.0
        gap = round(top_s - runner_s, 4)
        face_tops.append((round(top_s, 4), top_grp, top_raw_id))
        if top_grp in forb_groups and gap >= margin:
            return {
                "status": "FAIL",
                "argmax_group": top_grp,
                "argmax_id": top_raw_id,
                "argmax_score": round(top_s, 4),
                "margin": gap,
                "reason": f"face[{f_idx}] confidently matched forbidden {top_grp}/{top_raw_id} (margin={gap:.3f})",
            }
    return {
        "status": "PASS",
        "reason": f"no forbidden group won argmax+margin across {len(face_embs)} face(s)",
        "face_tops": face_tops,
    }


def rescore_v66_and_v68_relative(
    picked_refs: dict[str, Path],
    v68_report_path: Path = Path("data/eval/v68_baseline/sentinel_report.json"),
    out_path: Path = Path("data/scratch/ceiling/cast_v2/relative_rescore_v66_v68.json"),
    *,
    margin: float = 0.05,
    identity_groups: dict[str, str] | None = DEFAULT_IDENTITY_GROUPS,
) -> dict[str, Any]:
    """Re-score v66_phase1 and v68_baseline sentinel images under grouped relative identity (margin >= 0.05)."""
    ref_embs: dict[str, np.ndarray] = {}
    for cid, rp in picked_refs.items():
        fs = detect_faces(rp)
        crop = fs[0].crop if fs else Image.open(rp).convert("RGB")
        ref_embs[cid] = embed_ccip(crop)

    rep = json.loads(v68_report_path.read_text())
    results: dict[str, dict[str, Any]] = {"v66_phase1": {}, "v68_baseline": {}}

    for run_name, key in [("v66_phase1", "v66_image"), ("v68_baseline", "image")]:
        passed = tested = 0
        rows = []
        for s in rep.get("sentinels", []):
            sid = s["id"]
            img_str = s.get(key)
            exp_ids, forb_ids = SENTINEL_CAST_MAP.get(sid, ([], []))
            if not exp_ids and not forb_ids:
                rows.append({"id": sid, "status": "SKIPPED", "reason": "no named/forbidden cast"})
                continue
            if not img_str or not Path(img_str).exists():
                tested += 1
                rows.append({"id": sid, "status": "FAIL", "reason": "image missing"})
                continue
            faces = detect_faces(img_str)
            fembs = [embed_ccip(f.crop) for f in faces]
            tested += 1
            if exp_ids:
                res = relative_identity_eval(
                    fembs, exp_ids, ref_embs, margin=margin, identity_groups=identity_groups
                )
            else:
                res = relative_identity_crowd_excl(
                    fembs, forb_ids, ref_embs, margin=margin, identity_groups=identity_groups
                )
            if res["status"] == "PASS":
                passed += 1
            rows.append({"id": sid, **res})
        results[run_name] = {
            "passed": passed,
            "tested": tested,
            "margin": margin,
            "identity_groups": identity_groups or {},
            "sentinels": rows,
        }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2))
    return results
