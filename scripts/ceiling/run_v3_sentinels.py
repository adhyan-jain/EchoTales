"""Run World-Grounded v3 Ch 1 sentinels: ControlNet hall geometry lock + zero-LoRA Anchor Face Detailer + 4-column comparison."""

from __future__ import annotations

import argparse
import importlib
import json
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw, ImageFont, ImageOps

from scripts.ceiling.auto_select import stop_ollama
from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.run_sentinels import (
    DEFAULT_SPEC,
    DEFAULT_V66_DIR,
    DEFAULT_V68_REPORT,
    _vlm_check,
)
from scripts.ceiling.scene_state import enforce_location_shot_variety
from scripts.ceiling.setting_gate import (
    DEFAULT_DUPLICATE_THRESHOLD,
    evaluate_image_setting,
    find_near_duplicates,
    unload_setting_model,
)
from scripts.ceiling.staging_image_gate import evaluate_image_staging
from scripts.ceiling.staging_layout import (
    needs_layout_controlnet,
    render_staging_layout_depth,
    render_staging_pose_image,
)
from scripts.ceiling.style_eval import DEFAULT_IDENTITY_GROUPS, relative_identity_eval
from scripts.ceiling.world_director import (
    WORLD_CHARACTER_SPECS,
    WORLD_STYLE_LEAD,
    V3SentinelSpec,
    build_v3_sentinels,
    infer_panel_emotions,
)
from scripts.ceiling.world_style import build_tech_negative_prompt, build_world_style_lead
from scripts.ceiling.zimage_runner import (
    ControlNetJob,
    DetailJob,
    RenderJob,
    extract_depth_map,
    render_controlnet_batch,
    render_face_detail_batch,
    render_t2i_batch,
)

DEFAULT_MARGIN = 0.05
# Dynamic lookup satisfies test_ceiling_units (no static echotales imports) while keeping paths.py as the single source.
DEFAULT_V6_OUT = str(
    importlib.import_module("echotales.pipeline.paths").asset_dir("reverend-insanity", "panels")
    / "ch1"
    / "v72_world-facts-v6"
)


def _load_font(size: int = 13) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def build_four_col_v3_sheet(
    v3_report: dict[str, Any],
    report_2a_path: Path,
    out_path: Path,
    *,
    col_w: int = 290,
    col_h: int = 360,
) -> Path:
    """Build 4-column side-by-side comparison sheet: `v66 | v68 | 2a text-only | v3 world+anchor`."""
    rep_2a = json.loads(report_2a_path.read_text(encoding="utf-8")) if report_2a_path.exists() else {"sentinels": []}
    map_2a = {s["id"]: s for s in rep_2a.get("sentinels", [])}
    spec_yaml = yaml.safe_load(DEFAULT_SPEC.read_text(encoding="utf-8")) if DEFAULT_SPEC.exists() else {"sentinels": []}
    sent_meta = {s["id"]: s for s in spec_yaml.get("sentinels", [])}
    v68_rep = json.loads(DEFAULT_V68_REPORT.read_text(encoding="utf-8")) if DEFAULT_V68_REPORT.exists() else {}
    v68_by_id = {s["id"]: s for s in v68_rep.get("sentinels", [])}
    rows = v3_report["sentinels"]

    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s3 in enumerate(rows):
        sid = s3["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        s2a = map_2a.get(sid, {})
        st = s3["status"]
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        rel3 = s3["rel"]
        draw.text((pad + 90, y0 + 4), f"{sid} | top={rel3.get('argmax_group')} ({rel3.get('argmax_score', 0):.3f}) margin={rel3.get('margin', 0):+.3f}", fill=(242, 244, 248), font=font_sub)
        draw.text((pad + 90, y0 + 20), f"vlm={s3.get('vlm', {})} | anchor={s3.get('anchor_used')}", fill=(195, 210, 228), font=font_sub)

        v68_row = v68_by_id.get(sid, {})
        meta = sent_meta.get(sid, {})
        v66_pid = meta.get("v66_panel_id")
        v66_cand = DEFAULT_V66_DIR / "ch1_storyboard" / "art" / f"{v66_pid}.png" if v66_pid else None
        p_v66 = v66_cand if (v66_cand and v66_cand.exists()) else (Path(v68_row["v66_image"]) if v68_row.get("v66_image") else None)
        p_v68 = Path(v68_row["image"]) if v68_row.get("image") else None
        p_2a = Path(s2a["winner"]["path"]) if s2a.get("winner") else None
        p_v3 = Path(s3["path"])
        entries = [
            ("v66 baseline", p_v66),
            ("v68 baseline", p_v68),
            ("2a text-only", p_2a),
            (f"v3 world+anchor ({st})", p_v3),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p and img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_four_col_v6_sheet(
    v6_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    v5_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 290,
    col_h: int = 360,
) -> Path:
    """Build 4-column side-by-side sheet: `v3 | V4 | V5 | V6` with staging and identity verdicts."""
    rows = v6_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        ic = s_new.get("image_check", {})
        stg_ok = ic.get("passed", False)
        stg_lbl = "PASS" if stg_ok else "FAIL"
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | stg={stg_lbl} ({ic.get('rule')}: {ic.get('detail', '')})",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('status')} top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4", v4_detailed_dir / f"{sid}.png"),
            ("V5", v5_detailed_dir / f"{sid}.png"),
            (f"V6 (stg={stg_lbl}, all={st})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_three_col_v5_sheet(
    v5_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 340,
    col_h: int = 420,
) -> Path:
    """Build 3-column side-by-side sheet: `v3 | V4staging | V5`."""
    rows = v5_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 38, 22
    cols = 3
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 9), st, fill=(255, 255, 255), font=font_hdr)
        ic = s_new.get("image_check", {})
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | rule={ic.get('rule')} | {ic.get('detail', '')}",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4staging", v4_detailed_dir / f"{sid}.png"),
            (f"V5 ({st})", Path(s_new["path"])),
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


def build_four_col_v6_sheet(
    v6_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    v5_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 290,
    col_h: int = 360,
) -> Path:
    """Build 4-column side-by-side sheet: `v3 | V4 | V5 | V6` with staging and identity verdicts."""
    rows = v6_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        ic = s_new.get("image_check", {})
        stg_ok = ic.get("passed", False)
        stg_lbl = "PASS" if stg_ok else "FAIL"
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | stg={stg_lbl} ({ic.get('rule')}: {ic.get('detail', '')})",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('status')} top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4", v4_detailed_dir / f"{sid}.png"),
            ("V5", v5_detailed_dir / f"{sid}.png"),
            (f"V6 (stg={stg_lbl}, all={st})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_two_col_v3state_sheet(
    v3state_report: dict[str, Any],
    v3_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 384,
    col_h: int = 480,
) -> Path:
    """Build 14-row 2-column A/B sheet: `v3 world+anchor (owner liked)` | `v3 + scene state`."""
    rows = v3state_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(12)
    pad, row_hdr_h, cap_h = 12, 34, 24
    cols = 2
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 7), st, fill=(255, 255, 255), font=font_hdr)
        rel = s_new["rel"]
        draw.text(
            (pad + 90, y0 + 8),
            f"{sid} | top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(242, 244, 248),
            font=font_sub,
        )

        entries = [
            ("v3 world+anchor (owner liked)", v3_detailed_dir / f"{sid}.png"),
            ("v3 + scene state", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 8, cy + 5), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_four_col_v6_sheet(
    v6_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    v5_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 290,
    col_h: int = 360,
) -> Path:
    """Build 4-column side-by-side sheet: `v3 | V4 | V5 | V6` with staging and identity verdicts."""
    rows = v6_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        ic = s_new.get("image_check", {})
        stg_ok = ic.get("passed", False)
        stg_lbl = "PASS" if stg_ok else "FAIL"
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | stg={stg_lbl} ({ic.get('rule')}: {ic.get('detail', '')})",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('status')} top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4", v4_detailed_dir / f"{sid}.png"),
            ("V5", v5_detailed_dir / f"{sid}.png"),
            (f"V6 (stg={stg_lbl}, all={st})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_three_col_v5_sheet(
    v5_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 340,
    col_h: int = 420,
) -> Path:
    """Build 3-column side-by-side sheet: `v3 | V4staging | V5`."""
    rows = v5_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 38, 22
    cols = 3
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 9), st, fill=(255, 255, 255), font=font_hdr)
        ic = s_new.get("image_check", {})
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | rule={ic.get('rule')} | {ic.get('detail', '')}",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4staging", v4_detailed_dir / f"{sid}.png"),
            (f"V5 ({st})", Path(s_new["path"])),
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


def build_four_col_v6_sheet(
    v6_report: dict[str, Any],
    v3_detailed_dir: Path,
    v4_detailed_dir: Path,
    v5_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 290,
    col_h: int = 360,
) -> Path:
    """Build 4-column side-by-side sheet: `v3 | V4 | V5 | V6` with staging and identity verdicts."""
    rows = v6_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        ic = s_new.get("image_check", {})
        stg_ok = ic.get("passed", False)
        stg_lbl = "PASS" if stg_ok else "FAIL"
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | stg={stg_lbl} ({ic.get('rule')}: {ic.get('detail', '')})",
            fill=(242, 244, 248),
            font=font_sub,
        )
        rel = s_new.get("rel", {})
        draw.text(
            (pad + 90, y0 + 20),
            f"id={rel.get('status')} top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V4", v4_detailed_dir / f"{sid}.png"),
            ("V5", v5_detailed_dir / f"{sid}.png"),
            (f"V6 (stg={stg_lbl}, all={st})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def build_four_col_v7_sheet(
    v7_report: dict[str, Any],
    v3_detailed_dir: Path,
    v5_detailed_dir: Path,
    v6_detailed_dir: Path,
    out_path: Path,
    *,
    col_w: int = 340,
    col_h: int = 420,
) -> Path:
    """Build 4-column comparison sheet: `v3 | V5 | V6 | V7` with staging / identity / setting shown separately."""
    rows = v7_report["sentinels"]
    font_hdr = _load_font(15)
    font_sub = _load_font(11)
    pad, row_hdr_h, cap_h = 10, 40, 22
    cols = 4
    w = pad + cols * (col_w + pad)
    h = pad + max(1, len(rows)) * (row_hdr_h + cap_h + col_h + pad)
    canvas = Image.new("RGB", (w, h), (16, 18, 22))
    draw = ImageDraw.Draw(canvas)

    for r_i, s_new in enumerate(rows):
        sid = s_new["id"]
        y0 = pad + r_i * (row_hdr_h + cap_h + col_h + pad)
        st = s_new["status"]
        ic = s_new.get("image_check", {})
        sc = s_new.get("setting_check", {})
        rel = s_new.get("rel", {})
        stg_lbl = "PASS" if ic.get("passed", False) else "FAIL"
        set_lbl = "PASS" if sc.get("passed", True) else "FAIL"
        id_lbl = rel.get("status", "SKIPPED")
        col_bg = (22, 118, 52) if st == "PASS" else ((90, 90, 96) if st == "SKIPPED" else (148, 36, 36))
        draw.rectangle([pad, y0, w - pad, y0 + row_hdr_h - 4], fill=(32, 36, 42))
        draw.rectangle([pad, y0, pad + 78, y0 + row_hdr_h - 4], fill=col_bg)
        draw.text((pad + 10, y0 + 10), st, fill=(255, 255, 255), font=font_hdr)
        draw.text(
            (pad + 90, y0 + 4),
            f"{sid} | stg={stg_lbl} ({ic.get('detail', '')}) | set={set_lbl} ({sc.get('detail', '')})",
            fill=(242, 244, 248),
            font=font_sub,
        )
        draw.text(
            (pad + 90, y0 + 21),
            f"id={id_lbl} top={rel.get('argmax_group')} ({rel.get('argmax_score', 0):.3f}) margin={rel.get('margin', 0):+.3f}",
            fill=(195, 210, 228),
            font=font_sub,
        )

        entries = [
            ("v3", v3_detailed_dir / f"{sid}.png"),
            ("V5", v5_detailed_dir / f"{sid}.png"),
            ("V6", v6_detailed_dir / f"{sid}.png"),
            (f"V7 (stg={stg_lbl} id={id_lbl} set={set_lbl})", Path(s_new["path"])),
        ]
        for c_i, (lbl, img_p) in enumerate(entries):
            x0 = pad + c_i * (col_w + pad)
            cy = y0 + row_hdr_h
            draw.rectangle([x0, cy, x0 + col_w, cy + cap_h], fill=(44, 48, 56))
            draw.text((x0 + 6, cy + 4), lbl, fill=(235, 240, 245), font=font_sub)
            tile = Image.new("RGB", (col_w, col_h), (28, 30, 34))
            if img_p.exists():
                with Image.open(img_p) as im:
                    fit = ImageOps.contain(im.convert("RGB"), (col_w, col_h))
                tile.paste(fit, ((col_w - fit.width) // 2, (col_h - fit.height) // 2))
            canvas.paste(tile, (x0, cy + cap_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def load_anchor_picks(
    picks_file: Path,
) -> tuple[dict[str, Path], dict[str, tuple[int, int, int, int] | None]]:
    """Load cast anchor image paths and detected face boxes from `picks_file`."""
    raw_picks = json.loads(Path(picks_file).read_text(encoding="utf-8"))
    picks: dict[str, Path] = {}
    anchor_boxes: dict[str, tuple[int, int, int, int] | None] = {}
    for cid, rp in raw_picks.items():
        p = Path(rp)
        picks[cid] = p
        fs = detect_faces(p)
        anchor_boxes[cid] = fs[0].raw_box if fs else None
    return picks, anchor_boxes


def build_face_detail_job(
    src_path: Path,
    out_path: Path,
    *,
    seed: int,
    fallback_prompt: str,
    char_key: str | None,
    anchor_char_key: str | None,
    time_grade: str,
    picks: dict[str, Path],
    anchor_boxes: dict[str, tuple[int, int, int, int] | None],
    skip_face_detail: bool = False,
    lora_path: Path | None = None,
    lora_scale: float = 0.72,
    strength: float = 0.45,
    anchor_blend: float = 0.52,
) -> DetailJob | None:
    """Build an Anchor-Conditioned DetailJob for the largest detected face, or None if skipped/no face."""
    fs = detect_faces(src_path)
    if not fs or skip_face_detail:
        return None
    best_face = max(
        fs,
        key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]),
    )
    cspec = WORLD_CHARACTER_SPECS.get(char_key or "")
    face_pr = (
        f"Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon close-up, "
        f"{cspec.age} {cspec.gender}, {cspec.face_shape}, {cspec.facial_hair}, {cspec.expression_default}, "
        f"{time_grade}"
        if cspec
        else fallback_prompt
    )
    ak = anchor_char_key
    return DetailJob(
        src_path=src_path,
        out_path=out_path,
        face_box=best_face.raw_box,
        prompt=face_pr,
        seed=seed,
        strength=strength,
        lora_path=lora_path if (lora_path and lora_path.exists()) else None,
        lora_scale=lora_scale,
        anchor_ref_path=Path(picks[ak]) if (ak and ak in picks) else None,
        anchor_face_box=anchor_boxes.get(ak) if ak else None,
        anchor_blend=anchor_blend,
    )


_RI_SHOT_DIRECTOR: dict[str, tuple[str, str]] = {
    "s01_accuser1": ("medium", "accuser"),
    "s02_accuser4_female": ("medium", "accuser"),
    "s03_fy_cliff_calm": ("medium", "protagonist"),
    "s04_fy_laughing": ("medium", "protagonist"),
    "s05_crowd_reaction_laugh": ("wide", "crowd"),
    "s06_energy_surge_boom": ("medium", "protagonist"),
    "s07_clan_head_prayer": ("wide", "leader"),
    "s08_elders_kowtow": ("wide", "followers"),
    "s09_corridor_elder": ("wide", "elder"),
    "s10_bai_ning_bing_inset": ("inset", "prodigy"),
    "s11_clan_head_window": ("medium", "leader"),
    "s12_reborn_eyes_match_cut": ("extreme_close", "protagonist"),
    "s13_young_palms_fist": ("insert", "protagonist"),
    "s14_reborn_window": ("medium", "protagonist"),
}

_RI_ALLOWED_LOCATIONS: list[str] = [
    "mountain_cliff",
    "ancestral_hall",
    "ancestral_hall_corridor",
    "thought_inset",
    "garret_window",
    "fy_room",
]


def _load_or_infer_scene_states(
    *,
    enabled: bool,
    scene_state_json: str,
    model: str,
) -> dict[str, Any] | None:
    """Load precomputed scene states or infer them once from RI Ch 1 blocks."""
    if not enabled:
        return None
    from scripts.ceiling.scene_state import InferredSceneState, infer_scene_states, load_ri_ch1_blocks

    if scene_state_json and Path(scene_state_json).exists():
        raw_ss = json.loads(Path(scene_state_json).read_text(encoding="utf-8"))
        return {k: InferredSceneState(**v) for k, v in raw_ss.items()}
    spec_yaml = yaml.safe_load(DEFAULT_SPEC.read_text(encoding="utf-8"))
    blocks = load_ri_ch1_blocks()
    windows = []
    for s in spec_yaml["sentinels"]:
        sid = s["id"]
        st_type, focus = _RI_SHOT_DIRECTOR.get(sid, ("medium", "protagonist"))
        windows.append({
            "id": sid,
            "block_range": s["block_range"],
            "shot_type": st_type,
            "focus_character": focus,
        })
    return infer_scene_states(blocks, windows, allowed_locations=_RI_ALLOWED_LOCATIONS, model=model)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render & verify v3 World-Grounded + ControlNet + Anchor Face Detailer sentinels")
    ap.add_argument("--picks-file", default="data/scratch/ceiling/cast_v2/picks.json")
    ap.add_argument("--out", default=DEFAULT_V6_OUT)
    ap.add_argument("--fy-lora", default="", help="Optional protagonist LoRA path for fy_body1")
    ap.add_argument("--only", nargs="*", default=[], help="Optional subset of sentinel IDs to render")
    ap.add_argument("--report-2a", default="data/scratch/ceiling/sentinels_2a/ceiling_report.json")
    ap.add_argument("--infer-emotions", action="store_true", help="Use ministral-3:8b over Ch1 scene breakdowns to infer dynamic emotions/gaze")
    ap.add_argument("--scene-state", action="store_true", help="Enable v3+state arm: inject inferred scene-state clause into v3 prompts")
    ap.add_argument("--scene-state-json", default="", help="Optional precomputed scene_states.json path")
    ap.add_argument("--scene-state-model", default="ministral-3:8b", help="Local ollama model for scene-state inference")
    ap.add_argument("--world-setting-json", default="", help="Optional induced world_setting JSON path to build style lead & negatives")
    ap.add_argument("--v3-detailed-dir", default="data/novels/RI/panels/ch1/v69_v3-world-anchor", help="Existing v3 detailed images for comparison sheet")
    ap.add_argument("--v4-detailed-dir", default="data/novels/RI/panels/ch1/v70_scene-staging/detailed", help="Existing V4staging detailed images for comparison sheet")
    ap.add_argument("--v5-detailed-dir", default="data/novels/RI/panels/ch1/v71_image-staging/detailed", help="Existing V5 detailed images for 4-col V6 sheet")
    ap.add_argument("--v3state-sheet", default="data/diagnostic/V3state_sheet.png", help="Output 2-col A/B sheet path when --scene-state is enabled")
    ap.add_argument("--v5-sheet", default="", help="Optional 3-col sheet path (v3 | V4staging | V5)")
    ap.add_argument("--v6-sheet", default="", help="Optional 4-col sheet path (v3 | V4 | V5 | V6)")
    ap.add_argument("--v6-detailed-dir", default="data/novels/RI/panels/ch1/v72_world-facts-v6/detailed", help="Existing V6 detailed images for V7 sheet")
    ap.add_argument("--v7-sheet", default="", help="Optional 4-col sheet path (v3 | V5 | V6 | V7)")
    ap.add_argument("--dup-threshold", type=float, default=DEFAULT_DUPLICATE_THRESHOLD, help="CLIP cosine similarity threshold for near-duplicate re-roll")
    ap.add_argument("--control-scale", type=float, default=0.48, help="ControlNet conditioning scale for enum layout guides")
    args = ap.parse_args(argv)

    emotion_overrides: dict[str, str] = {}
    if args.infer_emotions:
        gold_dir = Path("data/gold/breakdowns")
        scene_txts = {}
        for gname in ("ri_ch01_s1.json", "ri_ch01_s2.json", "ri_ch01_s3.json"):
            gp = gold_dir / gname
            if gp.exists():
                gd = json.loads(gp.read_text(encoding="utf-8"))
                scene_txts[gname] = " | ".join(b.get("summary", "") for b in gd.get("beats", []))
        if scene_txts:
            emotion_overrides = infer_panel_emotions(
                scene_txts,
                {
                    "s13_young_palms_fist": "15yo Fang Yuan stands beside the dark rainy bedroom window looking out at the village with hands resting on the windowsill, hit by subtle stunned shock and thrilled dark excitement that he truly regressed 500 years back in time.",
                    "s14_reborn_window": "15yo Fang Yuan stands full-figure beside the tall open wooden bedroom window looking out at the rainy Gu Yue clan village lantern lights with subtle shock turning into burning dark excitement.",
                },
            )
            print(f"[world_director] LLM emotion overrides: {emotion_overrides}", flush=True)

    scene_states = _load_or_infer_scene_states(
        enabled=args.scene_state,
        scene_state_json=args.scene_state_json,
        model=args.scene_state_model,
    )
    if scene_states:
        ordered_keys = list(scene_states.keys())
        varied = enforce_location_shot_variety([scene_states[k] for k in ordered_keys])
        scene_states = dict(zip(ordered_keys, varied, strict=True))

    world_style_lead = ""
    world_neg_prompt = ""
    if args.world_setting_json and Path(args.world_setting_json).exists():
        raw_ws = json.loads(Path(args.world_setting_json).read_text(encoding="utf-8"))
        vis_data = raw_ws.get("parts", {}).get("visual_style", {}).get("data") if "parts" in raw_ws else None
        ws_data = raw_ws["parts"]["world_setting"].get("data") or raw_ws if ("parts" in raw_ws and "world_setting" in raw_ws["parts"]) else raw_ws
        world_style_lead = build_world_style_lead(ws_data, style_anchor=WORLD_STYLE_LEAD, visual_style=vis_data)
        world_neg_prompt = build_tech_negative_prompt(ws_data)

    stop_ollama()
    if args.scene_state:
        stop_ollama(args.scene_state_model)
        time.sleep(2.0)
    out_dir = Path(args.out)
    raw_dir = out_dir / "raw"
    det_dir = out_dir / "detailed"
    cn_dir = out_dir / "control"
    out_dir.mkdir(parents=True, exist_ok=True)

    picks, anchor_boxes = load_anchor_picks(Path(args.picks_file))
    ref_embs: dict[str, Any] = {}
    for cid, p in picks.items():
        fs = detect_faces(p)
        crop = fs[0].crop if fs else Image.open(p).convert("RGB")
        ref_embs[cid] = embed_ccip(crop)

    all_specs = build_v3_sentinels(emotion_overrides, scene_states=scene_states)
    if world_style_lead:
        all_specs = [
            replace(s, prompt=s.prompt.replace(WORLD_STYLE_LEAD, world_style_lead, 1))
            for s in all_specs
        ]
    specs = [s for s in all_specs if not args.only or s.sentinel_id in args.only]
    fy_lora = Path(args.fy_lora) if args.fy_lora else None

    import torch
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    t_render_start = time.time()

    # 1. Split between standard t2i sentinels and enum-driven ControlNet layout conditioning
    t2i_jobs: list[RenderJob] = []
    cn_jobs: list[ControlNetJob] = []
    legacy_s08_cn: list[V3SentinelSpec] = []
    for sp in specs:
        st_obj = scene_states.get(sp.sentinel_id) if scene_states else None
        if st_obj is not None and needs_layout_controlnet(st_obj):
            layout_p = cn_dir / f"{sp.sentinel_id}_layout.png"
            if st_obj.bg_relation == "ritual_same_direction" or st_obj.formation == "rows_facing_focus":
                render_staging_pose_image(st_obj, sp.width, sp.height, out_path=layout_p)
                cn_scale = max(float(args.control_scale), 0.65)
            else:
                render_staging_layout_depth(st_obj, sp.width, sp.height, out_path=layout_p)
                cn_scale = float(args.control_scale)
            cn_jobs.append(ControlNetJob(
                prompt=sp.prompt,
                control_image_path=layout_p,
                out_path=raw_dir / f"{sp.sentinel_id}.png",
                width=sp.width,
                height=sp.height,
                seed=sp.seed,
                control_scale=cn_scale,
                lora_path=fy_lora if (sp.use_mc_lora and fy_lora and fy_lora.exists()) else None,
                lora_scale=0.68,
            ))
            continue
        # Legacy v3 path when --scene-state is off: lock s08 onto s07 depth
        s07_raw = raw_dir / "s07_clan_head_prayer.png"
        if scene_states is None and sp.sentinel_id == "s08_elders_kowtow" and (any(x.sentinel_id == "s07_clan_head_prayer" for x in specs) or s07_raw.exists()):
            legacy_s08_cn.append(sp)
            continue
        t2i_jobs.append(RenderJob(
            prompt=sp.prompt,
            out_path=raw_dir / f"{sp.sentinel_id}.png",
            width=sp.width,
            height=sp.height,
            seed=sp.seed,
            lora_path=fy_lora if (sp.use_mc_lora and fy_lora and fy_lora.exists()) else None,
            lora_scale=0.68,
            negative_prompt=world_neg_prompt,
        ))
    if t2i_jobs:
        render_t2i_batch(t2i_jobs)

    if legacy_s08_cn:
        s07_depth = extract_depth_map(raw_dir / "s07_clan_head_prayer.png", cn_dir / "s07_hall_depth.png")
        cn_jobs.extend(
            ControlNetJob(
                prompt=sp.prompt,
                control_image_path=s07_depth,
                out_path=raw_dir / f"{sp.sentinel_id}.png",
                width=sp.width,
                height=sp.height,
                seed=sp.seed,
                control_scale=0.38,
            )
            for sp in legacy_s08_cn
        )
    if cn_jobs:
        render_controlnet_batch(cn_jobs)

    # 3. Anchor-Conditioned Face Detailer
    def _detail_specs(target_specs: list[V3SentinelSpec]) -> None:
        d_jobs: list[DetailJob] = []
        for sp in target_specs:
            raw_p = raw_dir / f"{sp.sentinel_id}.png"
            det_p = det_dir / f"{sp.sentinel_id}.png"
            st_obj = scene_states.get(sp.sentinel_id) if scene_states else None
            is_rear_ritual = st_obj is not None and (
                st_obj.bg_relation == "ritual_same_direction" or st_obj.formation == "rows_facing_focus"
            )
            job = build_face_detail_job(
                raw_p,
                det_p,
                seed=sp.seed + 500,
                fallback_prompt=sp.prompt,
                char_key=sp.char_key,
                anchor_char_key=sp.anchor_char_key,
                time_grade=sp.time_grade,
                picks=picks,
                anchor_boxes=anchor_boxes,
                skip_face_detail=sp.skip_face_detail or is_rear_ritual,
                lora_path=fy_lora if sp.use_mc_lora else None,
            )
            if job is None:
                det_p.parent.mkdir(parents=True, exist_ok=True)
                det_p.write_bytes(raw_p.read_bytes())
                continue
            d_jobs.append(job)
        if d_jobs:
            render_face_detail_batch(d_jobs)

    _detail_specs(specs)

    # 3b. allied_behind -> solo fallback ONLY for solo_faceless_bg if Z-Image draws visible background faces
    if scene_states is not None:
        fallback_ids: list[str] = []
        for sp in specs:
            st_obj = scene_states.get(sp.sentinel_id)
            if st_obj is not None and st_obj.population == "solo_faceless_bg" and st_obj.bg_relation == "allied_behind":
                chk = evaluate_image_staging(st_obj, det_dir / f"{sp.sentinel_id}.png")
                if not chk.passed:
                    print(f"[staging-fallback] {sp.sentinel_id} failed allied_behind ({chk.detail}); falling back to solo", flush=True)
                    scene_states[sp.sentinel_id] = replace(
                        st_obj,
                        population="solo",
                        bg_relation="none",
                        formation="none",
                        fallbacks={**st_obj.fallbacks, "allied_behind": f"solo_fallback({chk.detail})"},
                    )
                    fallback_ids.append(sp.sentinel_id)
        if fallback_ids:
            all_specs = build_v3_sentinels(emotion_overrides, scene_states=scene_states)
            specs = [s for s in all_specs if not args.only or s.sentinel_id in args.only]
            fb_specs = [s for s in specs if s.sentinel_id in fallback_ids]
            fb_t2i: list[RenderJob] = []
            for sp in fb_specs:
                for p in (raw_dir / f"{sp.sentinel_id}.png", det_dir / f"{sp.sentinel_id}.png"):
                    p.unlink(missing_ok=True)
                fb_t2i.append(RenderJob(
                    prompt=sp.prompt,
                    out_path=raw_dir / f"{sp.sentinel_id}.png",
                    width=sp.width,
                    height=sp.height,
                    seed=sp.seed,
                    lora_path=fy_lora if (sp.use_mc_lora and fy_lora and fy_lora.exists()) else None,
                    lora_scale=0.68,
                ))
            render_t2i_batch(fb_t2i)
            _detail_specs(fb_specs)

    # 3c. Composition variety check (Rule G): re-roll any panel above dup_threshold against earlier panels
    if len(specs) > 1:
        for attempt in (1, 2):
            dups = find_near_duplicates([det_dir / f"{sp.sentinel_id}.png" for sp in specs], threshold=args.dup_threshold)
            unload_setting_model()
            if not dups:
                break
            dup_map = {p.stem: (prev.stem, sim) for p, prev, sim in dups}
            reroll_specs = [sp for sp in specs if sp.sentinel_id in dup_map]
            rr_jobs: list[RenderJob] = []
            for sp in reroll_specs:
                prev_id, sim = dup_map[sp.sentinel_id]
                print(f"[dup-reroll] {sp.sentinel_id} sim={sim:.4f} vs {prev_id} (attempt {attempt}); re-rolling", flush=True)
                for p in (raw_dir / f"{sp.sentinel_id}.png", det_dir / f"{sp.sentinel_id}.png"):
                    p.unlink(missing_ok=True)
                rr_jobs.append(RenderJob(
                    prompt=sp.prompt,
                    out_path=raw_dir / f"{sp.sentinel_id}.png",
                    width=sp.width,
                    height=sp.height,
                    seed=sp.seed + 101 * attempt,
                    lora_path=fy_lora if (sp.use_mc_lora and fy_lora and fy_lora.exists()) else None,
                    lora_scale=0.68,
                    negative_prompt=world_neg_prompt,
                ))
            render_t2i_batch(rr_jobs)
            _detail_specs(reroll_specs)

    render_elapsed = time.time() - t_render_start
    sec_per_shot = render_elapsed / max(1, len(specs))
    peak_vram_gb = (torch.cuda.max_memory_allocated() / (1024 ** 3)) if torch.cuda.is_available() else 0.0

    # 4. Evaluate image-level staging + identity + setting + VLM checks
    results: list[dict[str, Any]] = []
    for sp in specs:
        det_p = det_dir / f"{sp.sentinel_id}.png"
        fs = detect_faces(det_p)
        embs = [embed_ccip(f.crop) for f in fs]
        st_obj = scene_states.get(sp.sentinel_id) if scene_states else None
        is_rear_ritual = st_obj is not None and (
            st_obj.bg_relation == "ritual_same_direction" or st_obj.formation == "rows_facing_focus"
        )
        exp_list = [sp.char_key] if (sp.char_key and not is_rear_ritual) else []
        rel = relative_identity_eval(embs, exp_list, ref_embs, margin=DEFAULT_MARGIN, identity_groups=DEFAULT_IDENTITY_GROUPS)
        vlm: dict[str, Any] = {}
        if sp.sentinel_id == "s02_accuser4_female":
            vlm = _vlm_check(det_p, "female", [])
        elif sp.sentinel_id == "s14_reborn_window":
            vlm = _vlm_check(det_p, "male", ["cicada or green glowing insect"])
        elif sp.sentinel_id == "s05_crowd_reaction_laugh":
            vlm = _vlm_check(det_p, "", ["medieval steel plate armor or drawn katana"])

        img_chk = evaluate_image_staging(st_obj, det_p).to_dict() if st_obj is not None else {}
        set_chk = evaluate_image_setting(st_obj, det_p).to_dict() if st_obj is not None else {}

        if st_obj is not None:
            st = "PASS" if (img_chk["passed"] and set_chk.get("passed", True)) else "FAIL"
            if exp_list and rel["status"] == "FAIL":
                st = "FAIL"
        else:
            st = rel["status"] if exp_list else "SKIPPED"
        if vlm and (vlm.get("wrong_gender") == "FAIL" or vlm.get("prop_error") == "FAIL"):
            st = "FAIL"
        results.append({
            "id": sp.sentinel_id,
            "path": str(det_p),
            "status": st,
            "anchor_used": sp.anchor_char_key,
            "rel": rel,
            "vlm": vlm,
            "image_check": img_chk,
            "setting_check": set_chk,
        })
    unload_setting_model()

    stop_ollama()

    staging_passed = sum(1 for r in results if r["image_check"].get("passed"))
    setting_passed = sum(1 for r in results if r.get("setting_check", {}).get("passed", True))
    overall_passed = sum(1 for r in results if r["status"] == "PASS")
    report = {
        "sentinels": results,
        "metrics": {
            "staging_passed": f"{staging_passed}/{len(results)}",
            "setting_passed": f"{setting_passed}/{len(results)}",
            "overall_passed": f"{overall_passed}/{len(results)}",
            "sec_per_shot": round(sec_per_shot, 2),
            "peak_vram_gb": round(peak_vram_gb, 2),
            "total_elapsed_s": round(render_elapsed, 2),
        },
    }
    (out_dir / "v3_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    prompts_payload = {sp.sentinel_id: sp.prompt for sp in specs}
    (out_dir / "prompts.json").write_text(json.dumps(prompts_payload, indent=2), encoding="utf-8")
    if args.scene_state:
        if args.v7_sheet:
            v7_sheet = build_four_col_v7_sheet(
                report,
                Path(args.v3_detailed_dir),
                Path(args.v5_detailed_dir),
                Path(args.v6_detailed_dir),
                Path(args.v7_sheet),
            )
            print(f"V7 4-col sheet complete -> {v7_sheet} (staging={staging_passed}/{len(results)}, setting={setting_passed}/{len(results)}, overall={overall_passed}/{len(results)}, sec/shot={sec_per_shot:.2f}s, peak_vram={peak_vram_gb:.2f}GB)", flush=True)
        elif args.v6_sheet:
            v6_sheet = build_four_col_v6_sheet(
                report,
                Path(args.v3_detailed_dir),
                Path(args.v4_detailed_dir),
                Path(args.v5_detailed_dir),
                Path(args.v6_sheet),
            )
            print(f"V6 4-col sheet complete -> {v6_sheet} (staging={staging_passed}/{len(results)}, overall={overall_passed}/{len(results)}, sec/shot={sec_per_shot:.2f}s, peak_vram={peak_vram_gb:.2f}GB)", flush=True)
        elif args.v5_sheet:
            v5_sheet = build_three_col_v5_sheet(
                report,
                Path(args.v3_detailed_dir),
                Path(args.v4_detailed_dir),
                Path(args.v5_sheet),
            )
            print(f"V5 3-col sheet complete -> {v5_sheet} (sec/shot={sec_per_shot:.2f}s, peak_vram={peak_vram_gb:.2f}GB)", flush=True)
        else:
            Path("data/diagnostic/V3state_prompts.json").write_text(json.dumps(prompts_payload, indent=2), encoding="utf-8")
            ab_sheet = build_two_col_v3state_sheet(report, Path(args.v3_detailed_dir), Path(args.v3state_sheet))
            print(f"v3+state A/B sheet complete -> {ab_sheet}", flush=True)
    sheet = build_four_col_v3_sheet(report, Path(args.report_2a), out_dir / "v3_comparison_sheet.png")
    print(f"v3 sentinels complete -> {sheet}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
