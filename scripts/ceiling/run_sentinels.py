"""Parts 2a/2b standalone sentinel ceiling test runner (run AFTER owner finalizes cast picks).

1. Loads selected reference portraits (`data/scratch/ceiling/cast_v2/picks.json`).
2. Renders 4 candidates per sentinel from `scripts/ceiling/specs.py` (zero SFX, zero captions on faces).
3. Runs YOLO face crop -> 768-1024px face detailer (denoise 0.35-0.50 + optional character LoRA + feathered paste-back).
4. Scores all 4 candidates with grouped relative identity (`fy_body1` + `fy_body2` = `fang_yuan` group,
   margin >= 0.05 against non-Fang-Yuan cast) + VLM gender/prop checks (no uncalibrated age gate),
   picks winner per sentinel, and builds `v66 | v68 | 2a text-only` comparison sheet.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import httpx
import yaml
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.auto_select import _encode_vlm_image, stop_ollama
from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.specs import CHARACTER_SPECS, SentinelPromptSpec, build_sentinel_prompts
from scripts.ceiling.style_eval import (
    DEFAULT_IDENTITY_GROUPS,
    SENTINEL_CAST_MAP,
    relative_identity_crowd_excl,
    relative_identity_eval,
)
from scripts.ceiling.zimage_runner import (
    DetailJob,
    RenderJob,
    render_face_detail_batch,
    render_t2i_batch,
)

DEFAULT_OUT = Path("data/scratch/ceiling/sentinels_2a")
DEFAULT_PICKS = Path("data/scratch/ceiling/cast_v2/picks.json")
DEFAULT_SPEC = Path("data/gold/sentinels/ri_ch1.yaml")
DEFAULT_V66_DIR = Path("data/novels/RI/panels/ch1/v66_phase1")
DEFAULT_V68_DIR = Path("data/novels/RI/panels/ch1/v68_baseline/ch1_storyboard")
DEFAULT_V68_REPORT = Path("data/eval/v68_baseline/sentinel_report.json")


def _load_font(size: int = 16) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def _vlm_check(
    img_path: Path,
    expected_gender: str,
    forbidden_props: list[str],
    model: str = "minicpm-v:latest",
    expected_setting: str = "",
    check_collage: bool = False,
    creature_hint: str = "",
) -> dict[str, Any]:
    setting_q = expected_setting.strip()
    creature_q = creature_hint.strip()
    if (
        expected_gender not in ("male", "female")
        and not forbidden_props
        and not setting_q
        and not check_collage
        and not creature_q
    ):
        return {}
    b64 = _encode_vlm_image(img_path, size=(448, 512))
    forb = ", ".join(forbidden_props) if forbidden_props else "none"
    fields = [
        f'"gender_match": bool (expected main character gender: "{expected_gender or "any"}")',
        f'"forbidden_prop_visible": bool (is "{forb}" drawn physically?)',
    ]
    if setting_q:
        fields.append(f'"setting_match": bool (does the scene match setting: "{setting_q}"?)')
    if check_collage:
        fields.append('"multi_panel": bool (is the image a montage, collage, character sheet, or split panels?)')
    if creature_q:
        fields.append(f'"oversized_creature": bool (is the creature "{creature_q}" drawn larger than described?)')
    prompt = "Inspect this comic panel strictly and reply ONLY with JSON:\n{" + ", ".join(fields) + "}"
    has_extra = bool(setting_q or check_collage or creature_q)
    try:
        resp = httpx.post(
            "http://127.0.0.1:11434/api/chat",
            json={
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "2m",
                "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                "options": {"temperature": 0, "num_predict": 80 if has_extra else 48, "num_ctx": 1024},
            },
            timeout=90.0,
        )
        resp.raise_for_status()
        data = json.loads(resp.json()["message"]["content"])
        out: dict[str, Any] = {}
        if expected_gender in ("male", "female"):
            out["wrong_gender"] = "PASS" if data.get("gender_match") is not False else "FAIL"
        if forbidden_props:
            out["prop_error"] = "PASS" if data.get("forbidden_prop_visible") is not True else "FAIL"
        if setting_q:
            out["setting_error"] = "PASS" if data.get("setting_match") is not False else "FAIL"
        if check_collage:
            out["collage_error"] = "PASS" if data.get("multi_panel") is not True else "FAIL"
        if creature_q:
            out["scale_error"] = "PASS" if data.get("oversized_creature") is not True else "FAIL"
        return out
    except Exception as exc:
        return {"vlm_error": str(exc)}


def build_three_way_sheet(
    rows: list[dict[str, Any]],
    out_path: Path,
    *,
    col_label: str = "2a text-only",
    thumb_w: int = 340,
    thumb_h: int = 300,
) -> Path:
    font_hdr = _load_font(15)
    font_sub = _load_font(12)
    pad = 12
    hdr_h = 44
    col_w = thumb_w + pad
    w = pad + 3 * col_w
    row_h = hdr_h + thumb_h + pad
    h = pad + max(1, len(rows)) * row_h

    canvas = Image.new("RGB", (w, h), (22, 24, 28))
    draw = ImageDraw.Draw(canvas)
    colors = {"PASS": (40, 150, 62), "FAIL": (205, 52, 50), "SKIPPED": (130, 130, 140)}

    for r_i, row in enumerate(rows):
        y0 = pad + r_i * row_h
        st = row.get("status", "SKIPPED")
        draw.rectangle([pad, y0, w - pad, y0 + hdr_h - 6], fill=(36, 39, 46))
        draw.rectangle([pad, y0, pad + 92, y0 + hdr_h - 6], fill=colors.get(st, (120, 120, 120)))
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text((pad + 104, y0 + 3), f"{row['id']} — {row['title'][:58]}", fill=(242, 242, 242), font=font_hdr)
        draw.text((pad + 104, y0 + 22), row.get("summary", "")[:105], fill=(185, 200, 215), font=font_sub)

        iy = y0 + hdr_h
        for c_i, (label, img_p) in enumerate([
            (f"v66 ({row.get('v66_panel_id') or '-'})", row.get("v66_image")),
            (f"v68 ({row.get('v68_panel_id') or '-'})", row.get("v68_image")),
            (f"{col_label} (c{row.get('best_cand', '-')}, {row.get('ccip_label', '-')})", row.get("best_image")),
        ]):
            x0 = pad + c_i * col_w
            tile = Image.new("RGB", (thumb_w, thumb_h), (42, 44, 50))
            if img_p and Path(img_p).exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
                tile.paste(fit, ((thumb_w - fit.width) // 2, (thumb_h - fit.height) // 2))
            td = ImageDraw.Draw(tile)
            td.rectangle([0, 0, thumb_w, 22], fill=(0, 0, 0))
            td.text((6, 4), label[:48], fill=(255, 255, 255), font=font_sub)
            canvas.paste(tile, (x0, iy))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def _parse_picks(picks_arg: str | None, picks_file: Path, cast_dir: Path) -> dict[str, Path]:
    if picks_arg:
        raw = json.loads(picks_arg)
    elif picks_file.exists():
        raw = json.loads(picks_file.read_text())
    else:
        raise FileNotFoundError(f"Cast picks not found at {picks_file}. Pass --picks JSON or write {picks_file}.")
    out: dict[str, Path] = {}
    for cid, val in raw.items():
        if isinstance(val, int) or str(val).isdigit():
            p = cast_dir / cid / f"{int(val):02d}.png"
        else:
            p = Path(str(val))
        if not p.exists():
            raise FileNotFoundError(f"Picked ref portrait missing for {cid}: {p}")
        out[cid] = p
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Part 2a/2b standalone sentinel ceiling renderer + 3-way contact sheet.")
    ap.add_argument("--picks", default=None, help="JSON mapping character id -> index or image path")
    ap.add_argument("--picks-file", default=str(DEFAULT_PICKS))
    ap.add_argument("--cast-dir", default="data/scratch/ceiling/cast_v2")
    ap.add_argument("--loras", default=None, help="Optional JSON mapping character id -> LoRA .safetensors path")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--col-label", default="2a text-only")
    ap.add_argument("--margin", type=float, default=0.05)
    ap.add_argument("--candidates", type=int, default=4)
    ap.add_argument("--detail-strength", type=float, default=0.42)
    ap.add_argument("--no-detailer", action="store_true")
    ap.add_argument("--no-vlm", action="store_true")
    args = ap.parse_args(argv)

    out_dir = Path(args.out)
    picks = _parse_picks(args.picks, Path(args.picks_file), Path(args.cast_dir))
    lora_map = {k: Path(v) for k, v in json.loads(args.loras).items()} if args.loras else {}

    prompts: list[SentinelPromptSpec] = build_sentinel_prompts()
    spec_yaml = yaml.safe_load(DEFAULT_SPEC.read_text(encoding="utf-8"))
    sent_meta = {s["id"]: s for s in spec_yaml["sentinels"]}
    v68_rep = json.loads(DEFAULT_V68_REPORT.read_text()) if DEFAULT_V68_REPORT.exists() else {}
    v68_by_id = {s["id"]: s for s in v68_rep.get("sentinels", [])}

    # 1. Base t2i render: 4 candidates per sentinel
    t2i_jobs: list[RenderJob] = []
    for sp in prompts:
        char_lora = lora_map.get(sp.char_key) if sp.char_key else None
        for k in range(1, args.candidates + 1):
            t2i_jobs.append(
                RenderJob(
                    prompt=sp.prompt,
                    out_path=out_dir / "raw" / f"{sp.sentinel_id}_c{k}.png",
                    width=sp.width,
                    height=sp.height,
                    seed=sp.seed + (k - 1) * 101,
                    lora_path=char_lora,
                )
            )
    render_t2i_batch(t2i_jobs)

    # 2. Face-detailer pass (Part 2a): YOLO crop -> 896px Z-Image img2img denoise 0.42 -> feathered paste-back
    cand_paths: dict[tuple[str, int], Path] = {}
    if not args.no_detailer:
        det_jobs: list[DetailJob] = []
        for sp in prompts:
            if sp.char_key and sp.char_key in CHARACTER_SPECS:
                cs = CHARACTER_SPECS[sp.char_key]
                detail_prompt = (
                    f"{sp.prompt.split('.')[0]}. Close-up detailed face portrait of {cs.label}: "
                    f"{cs.age} {cs.gender}, {cs.face_shape}, {cs.hair}, {cs.facial_hair}, sharp eyes, crisp manhwa lineart."
                )
                char_lora = lora_map.get(sp.char_key)
                for k in range(1, args.candidates + 1):
                    src = out_dir / "raw" / f"{sp.sentinel_id}_c{k}.png"
                    dst = out_dir / "detailed" / f"{sp.sentinel_id}_c{k}.png"
                    faces = detect_faces(src)
                    if faces:
                        det_jobs.append(
                            DetailJob(
                                src_path=src,
                                out_path=dst,
                                face_box=faces[0].raw_box,
                                prompt=detail_prompt,
                                seed=sp.seed + 500 + k,
                                strength=args.detail_strength,
                                target_side=896,
                                lora_path=char_lora,
                            )
                        )
                        cand_paths[(sp.sentinel_id, k)] = dst
                    else:
                        cand_paths[(sp.sentinel_id, k)] = src
            else:
                for k in range(1, args.candidates + 1):
                    cand_paths[(sp.sentinel_id, k)] = out_dir / "raw" / f"{sp.sentinel_id}_c{k}.png"
        render_face_detail_batch(det_jobs)
    else:
        for sp in prompts:
            for k in range(1, args.candidates + 1):
                cand_paths[(sp.sentinel_id, k)] = out_dir / "raw" / f"{sp.sentinel_id}_c{k}.png"

    # 3. CCIP embed owner-picked references
    ref_embs: dict[str, Any] = {}
    for cid, rp in picks.items():
        faces = detect_faces(rp)
        crop = faces[0].crop if faces else Image.open(rp).convert("RGB")
        ref_embs[cid] = embed_ccip(crop)

    # 4. Score all candidates under grouped relative identity (margin >= args.margin vs non-FY cast)
    rows: list[dict[str, Any]] = []
    report_sentinels: list[dict[str, Any]] = []
    passed_id = tested_id = 0
    fc_passed = fc_tested = 0

    for sp in prompts:
        sid = sp.sentinel_id
        meta = sent_meta[sid]
        exp_keys, forb_keys = SENTINEL_CAST_MAP.get(sid, ([], []))
        exp_groups = {DEFAULT_IDENTITY_GROUPS.get(ek, ek) for ek in exp_keys}
        face_check_flag = bool(meta.get("face_check", True))
        exp_gender = str(meta.get("expected_gender") or "")
        forb_props = [str(x) for x in (meta.get("forbidden_props") or []) if x]

        scored_cands = []
        for k in range(1, args.candidates + 1):
            cp = cand_paths[(sid, k)]
            faces = detect_faces(cp)
            fembs = [embed_ccip(f.crop) for f in faces]
            if exp_keys:
                rel = relative_identity_eval(
                    fembs, exp_keys, ref_embs, margin=args.margin, identity_groups=DEFAULT_IDENTITY_GROUPS
                )
                is_pass = rel["status"] == "PASS"
                in_grp = rel.get("argmax_group") in exp_groups
                rank_key = (
                    1 if is_pass else 0,
                    float(rel.get("margin") or -1.0) if in_grp else -1.0,
                    float(rel.get("expected_best_score") or 0.0),
                )
            elif forb_keys:
                rel = relative_identity_crowd_excl(
                    fembs, forb_keys, ref_embs, margin=args.margin, identity_groups=DEFAULT_IDENTITY_GROUPS
                )
                is_pass = rel["status"] == "PASS"
                rank_key = (1 if is_pass else 0, 1.0 if faces else 0.0, 0.0)
            else:
                rel = {"status": "SKIPPED", "reason": "no named/forbidden cast"}
                rank_key = (1, 1.0 if faces else 0.0, 0.0)

            scored_cands.append({
                "cand": k,
                "path": str(cp),
                "faces": len(faces),
                "rel": rel,
                "rank_key": list(rank_key),
            })

        scored_cands.sort(key=lambda c: (-c["rank_key"][0], -c["rank_key"][1], -c["rank_key"][2], c["cand"]))
        winner = scored_cands[0]
        win_p = Path(winner["path"])
        win_rel = winner["rel"]
        id_status = str(win_rel.get("status", "SKIPPED"))

        if exp_keys or forb_keys:
            tested_id += 1
            if id_status == "PASS":
                passed_id += 1
            if face_check_flag:
                fc_tested += 1
                if id_status == "PASS":
                    fc_passed += 1

        vlm_res = {} if args.no_vlm else _vlm_check(win_p, exp_gender, forb_props)
        vlm_fail = any(v == "FAIL" for v in vlm_res.values())
        overall = "FAIL" if (id_status == "FAIL" or vlm_fail) else ("PASS" if id_status == "PASS" or vlm_res else "SKIPPED")

        v68_row = v68_by_id.get(sid, {})
        v66_pid = meta.get("v66_panel_id")
        v66_img = DEFAULT_V66_DIR / "ch1_storyboard" / "art" / f"{v66_pid}.png" if v66_pid else None
        if exp_keys and win_rel.get("argmax_group"):
            ccip_lbl = f"{win_rel['argmax_group']}:{win_rel.get('argmax_score', 0):.2f} d={win_rel.get('margin', 0):.2f}"
        else:
            ccip_lbl = win_rel.get("status", "SKIP")

        rows.append({
            "id": sid,
            "title": meta.get("title", sid),
            "status": overall,
            "v66_panel_id": v66_pid,
            "v66_image": str(v66_img) if v66_img and v66_img.exists() else v68_row.get("v66_image"),
            "v68_panel_id": v68_row.get("panel_id"),
            "v68_image": v68_row.get("image"),
            "best_cand": winner["cand"],
            "best_image": str(win_p),
            "ccip_label": ccip_lbl,
            "summary": f"id={id_status} ({win_rel.get('reason', '')[:46]}) | vlm={vlm_res}",
        })
        report_sentinels.append({
            "id": sid,
            "epoch_expected": sp.char_key,
            "face_check": face_check_flag,
            "status": overall,
            "id_status": id_status,
            "winner": winner,
            "all_candidates": scored_cands,
            "vlm": vlm_res,
        })

    sheet_p = build_three_way_sheet(rows, out_dir / "ceiling_sheet.png", col_label=args.col_label)
    rep = {
        "margin": args.margin,
        "identity_groups": DEFAULT_IDENTITY_GROUPS,
        "identity_passed": passed_id,
        "identity_tested": tested_id,
        "face_check_passed": fc_passed,
        "face_check_tested": fc_tested,
        "sentinels": report_sentinels,
        "sheet": str(sheet_p),
    }
    (out_dir / "ceiling_report.json").write_text(json.dumps(rep, indent=2))
    stop_ollama("minicpm-v:latest")
    print(f"Ceiling sentinels complete: id={passed_id}/{tested_id} (face_check={fc_passed}/{fc_tested}) -> {sheet_p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
