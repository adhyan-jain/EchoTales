"""Build the blind Step 3 gate hand-label set: 90 stratified frames, 3x3 contact sheets, key, and owner form.

Reads only sentinel YAMLs and image paths (never runs automated checks or reads automated scores).
Run from repo root: python -m scripts.diagnostic.gate_sheets
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw, ImageOps

from scripts.diagnostic import part_d as d
from scripts.diagnostic.common import CEIL, OUT, ROOT

KEY_PATH = OUT / "Gate_label_key.json"
FORM_PATH = OUT / "Gate_label_form.md"
SHEETS_DIR = OUT / "Gate_label_sheets"

BAKEOFF_RAW = ROOT / "data" / "scratch" / "diagnostic" / "bakeoff" / "raw"
STEP0_DIR = CEIL / "sentinels_v4_step0"
RI_YAML = ROOT / "data" / "gold" / "sentinels" / "ri_ch1.yaml"
LOTM_YAML = ROOT / "data" / "gold" / "sentinels" / "lotm_ch1.yaml"

SHUFFLE_SEED = 20261206
TARGET_COUNT = 90
PER_PAGE = 9


def _load_sentinels() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    ri = {s["id"]: s for s in yaml.safe_load(RI_YAML.read_text(encoding="utf-8"))["sentinels"]}
    lotm = {s["id"]: s for s in yaml.safe_load(LOTM_YAML.read_text(encoding="utf-8"))["sentinels"]}
    return ri, lotm


def format_cast_text(spec: dict[str, Any]) -> str:
    """Human-readable planned cast summary from a sentinel YAML entry."""
    cast = spec.get("expected_cast") or []
    if not cast:
        return "none (0 people)"
    parts = [str(c.get("role") or c.get("entity_id") or "").strip() for c in cast]
    return ", ".join(p for p in parts if p)


def format_costume_text(spec: dict[str, Any]) -> str:
    """Human-readable planned costume colour summary from a sentinel YAML entry."""
    exp = spec.get("expected_robe_colour")
    forb = spec.get("forbidden_robe_colour")
    if exp and forb:
        return f"{exp} (forbid: {forb})"
    if exp:
        return str(exp)
    if forb:
        return f"not {forb}"
    return "any"


def select_stratified_frames(
    ri_specs: dict[str, dict[str, Any]],
    lotm_specs: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Select 90 frames stratified across all sentinels, arms (AD, D, step0), and seeds (0, 1, 2)."""
    selected: list[dict[str, Any]] = []
    ri_sids = list(d.SID_ORDER)

    # 14 Step 0 RI frames (1 per RI sentinel)
    for sid in ri_sids:
        path = STEP0_DIR / "detailed" / f"{sid}.png"
        if not path.exists():
            raise FileNotFoundError(f"Missing Step 0 RI frame: {path}")
        spec = ri_specs[sid]
        selected.append({
            "novel": "ri",
            "sid": sid,
            "arm": "step0_ri",
            "seed_k": None,
            "file": str(path.relative_to(ROOT)),
            "expected_cast_text": format_cast_text(spec),
            "expected_costume_text": format_costume_text(spec),
            "expected_robe_colour": spec.get("expected_robe_colour"),
            "forbidden_robe_colour": spec.get("forbidden_robe_colour"),
        })

    # 32 AD + 32 D frames across the 14 RI sentinels and 3 seeds (s0, s1, s2).
    # 4 sentinels get 3 AD + 2 D; 4 sentinels get 2 AD + 3 D; 6 sentinels get 2 AD + 2 D.
    for idx, sid in enumerate(ri_sids):
        spec = ri_specs[sid]
        n_ad = 3 if idx < 4 else 2
        n_d = 3 if 4 <= idx < 8 else 2
        ad_seeds = [0, 1, 2] if n_ad == 3 else [(idx + 0) % 3, (idx + 1) % 3]
        d_seeds = [0, 1, 2] if n_d == 3 else [(idx + 1) % 3, (idx + 2) % 3]
        for arm, seeds in (("AD", ad_seeds), ("D", d_seeds)):
            for k in seeds:
                path = BAKEOFF_RAW / arm / f"{sid}_s{k}.png"
                if not path.exists():
                    raise FileNotFoundError(f"Missing bakeoff frame: {path}")
                selected.append({
                    "novel": "ri",
                    "sid": sid,
                    "arm": arm,
                    "seed_k": k,
                    "file": str(path.relative_to(ROOT)),
                    "expected_cast_text": format_cast_text(spec),
                    "expected_costume_text": format_costume_text(spec),
                    "expected_robe_colour": spec.get("expected_robe_colour"),
                    "forbidden_robe_colour": spec.get("forbidden_robe_colour"),
                })

    # 12 LotM Step 0 frames (6 lotm_new + 6 lotm_old)
    for arm_dir, arm_name in (("lotm_new", "step0_lotm_new"), ("lotm_old", "step0_lotm_old")):
        lotm_paths = sorted((STEP0_DIR / arm_dir / "detailed").glob("*.png"))
        if not lotm_paths:
            raise FileNotFoundError(f"No LotM frames found in {STEP0_DIR / arm_dir / 'detailed'}")
        for path in lotm_paths:
            sid = path.stem
            spec = lotm_specs[sid]
            selected.append({
                "novel": "lotm",
                "sid": sid,
                "arm": arm_name,
                "seed_k": None,
                "file": str(path.relative_to(ROOT)),
                "expected_cast_text": format_cast_text(spec),
                "expected_costume_text": format_costume_text(spec),
                "expected_robe_colour": spec.get("expected_robe_colour"),
                "forbidden_robe_colour": spec.get("forbidden_robe_colour"),
            })

    if len(selected) != TARGET_COUNT:
        raise RuntimeError(f"Expected {TARGET_COUNT} frames, got {len(selected)}")
    return selected


def _wrap_text(text: str, max_chars: int = 72) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 3] + "..."


def render_contact_sheets(
    key_frames: dict[str, dict[str, Any]],
    sheets_dir: Path = SHEETS_DIR,
) -> list[Path]:
    """Render 3x3 contact sheets (9 frames per page, large enough to inspect faces)."""
    sheets_dir.mkdir(parents=True, exist_ok=True)
    items = list(key_frames.items())
    cell_w, cell_h = 620, 620
    cap_h = 74
    pad = 14
    cols, rows = 3, 3
    page_w = pad + cols * (cell_w + pad)
    page_h = pad + rows * (cell_h + cap_h + pad)
    f_id = d.font(18)
    f_meta = d.font(13)

    written: list[Path] = []
    for page_idx in range(0, len(items), PER_PAGE):
        page_num = page_idx // PER_PAGE + 1
        page_items = items[page_idx : page_idx + PER_PAGE]
        canvas = Image.new("RGB", (page_w, page_h), (18, 20, 24))
        draw = ImageDraw.Draw(canvas)

        for slot_idx, (fid, meta) in enumerate(page_items):
            r, c = divmod(slot_idx, cols)
            x = pad + c * (cell_w + pad)
            y = pad + r * (cell_h + cap_h + pad)
            draw.rectangle([x, y, x + cell_w, y + cell_h + cap_h], fill=(38, 42, 50))
            with Image.open(ROOT / meta["file"]) as im:
                fit = ImageOps.contain(im.convert("RGB"), (cell_w - 8, cell_h - 8))
            ix = x + 4 + (cell_w - 8 - fit.width) // 2
            iy = y + 4 + (cell_h - 8 - fit.height) // 2
            canvas.paste(fit, (ix, iy))

            cy = y + cell_h + 4
            draw.text((x + 8, cy), fid, fill=(248, 250, 252), font=f_id)
            draw.text((x + 8, cy + 24), _wrap_text(f"Cast: {meta['expected_cast_text']}"), fill=(210, 220, 232), font=f_meta)
            draw.text((x + 8, cy + 44), _wrap_text(f"Costume: {meta['expected_costume_text']}"), fill=(195, 225, 205), font=f_meta)

        out_path = sheets_dir / f"page_{page_num:02d}.png"
        canvas.save(out_path)
        written.append(out_path)
    return written


def build_form_markdown(frame_ids: list[str]) -> str:
    """Build the blank owner label form with a 5-line instruction header."""
    lines = [
        "# Step 3 Gate Owner Label Form (Blind)",
        "1. Open the contact sheets in `data/diagnostic/Gate_label_sheets/page_01.png` .. `page_10.png` (do NOT open `Gate_label_key.json`).",
        "2. For each frame ID (`G01`..`G90`), judge the three checks against the planned cast and costume printed under that tile.",
        "3. Fill `identity OK?`, `people count OK?`, and `costume colour OK?` with `OK` or `NOT OK` (leave blank or `NA` if not applicable).",
        "4. Identity: intended character recognisable; People count: count matches planned cast; Costume: clothing colour matches planned costume.",
        "5. Add optional notes, then run `python -m scripts.diagnostic.gate_calibrate` to compute per-check false-reject rates.",
        "",
        "| frame id | identity OK? | people count OK? | costume colour OK? | notes |",
        "|---|---|---|---|---|",
    ]
    for fid in frame_ids:
        lines.append(f"| {fid} | | | | |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ri_specs, lotm_specs = _load_sentinels()
    selected = select_stratified_frames(ri_specs, lotm_specs)
    rng = random.Random(SHUFFLE_SEED)
    rng.shuffle(selected)

    key_frames: dict[str, dict[str, Any]] = {}
    for idx, meta in enumerate(selected):
        fid = f"G{idx + 1:02d}"
        page_num = idx // PER_PAGE + 1
        slot_num = idx % PER_PAGE + 1
        key_frames[fid] = {
            "page": f"page_{page_num:02d}.png",
            "slot": slot_num,
            **meta,
        }

    KEY_PATH.write_text(
        json.dumps({"seed": SHUFFLE_SEED, "count": len(key_frames), "frames": key_frames}, indent=2) + "\n",
        encoding="utf-8",
    )
    sheets = render_contact_sheets(key_frames, SHEETS_DIR)
    FORM_PATH.write_text(build_form_markdown(list(key_frames)), encoding="utf-8")
    print(f"wrote {len(key_frames)} frames across {len(sheets)} pages to {SHEETS_DIR}")


if __name__ == "__main__":
    main()
