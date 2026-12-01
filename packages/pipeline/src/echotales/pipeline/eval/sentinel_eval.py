"""Image-level Sentinel Evaluator and A/B Contact Sheet Builder (Stage A3)."""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from echotales.core.store import Store
from echotales.pipeline.assets.character_ref import ensure_storyboard_character_refs
from echotales.pipeline.pages.face_eval import (
    FaceCropResult,
    detect_face_boxes,
    embed_face,
    pair_similarity,
)
from echotales.pipeline.pages.qa_critic import (
    check_dead_void_fast,
    predict_coarse_defects,
)
from echotales.pipeline.persona.reference_gen import REFERENCE_PATH_KEY
from echotales.pipeline.storyboard.schema import Panel, Shape, Storyboard
from PIL import Image, ImageDraw, ImageFont, ImageOps

log = logging.getLogger(__name__)

DEFAULT_FACE_BENCHMARK_PATH = Path("data/eval/phase3_face_benchmark.json")
DEFAULT_VLM_CALIBRATION_PATH = Path("data/eval/phase5_vlm_calibration.json")
DEFAULT_SENTINEL_DIR = Path("data/gold/sentinels")

_UNCALIBRATED_NOTE = "uncalibrated (<80% or absent in phase5_vlm_calibration.json)"


def load_sentinel_spec(path: str | Path) -> dict[str, Any]:
    """Load and validate a YAML gold sentinel specification."""
    p = Path(path)
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("sentinels"), list):
        raise ValueError(f"Invalid sentinel YAML spec: {p}")
    return data


def default_sentinel_path(novel_id: str, chapter: float, root: Path = DEFAULT_SENTINEL_DIR) -> Path | None:
    """Resolve `data/gold/sentinels/<slug_or_code>_ch<n>.yaml` when present."""
    ch_tag = f"ch{int(chapter) if float(chapter).is_integer() else chapter}"
    candidates = [f"{novel_id}_{ch_tag}.yaml"]
    aliases = {
        "reverend-insanity": f"ri_{ch_tag}.yaml",
        "lord-of-the-mysteries": f"lotm_{ch_tag}.yaml",
    }
    if novel_id in aliases:
        candidates.insert(0, aliases[novel_id])
    for name in candidates:
        cand = root / name
        if cand.exists():
            return cand
    return None


def load_thresholds_and_calibration(
    face_benchmark_path: Path = DEFAULT_FACE_BENCHMARK_PATH,
    vlm_calibration_path: Path = DEFAULT_VLM_CALIBRATION_PATH,
    fallback_threshold: float = 0.825,
) -> tuple[float, set[str]]:
    """Load Youden CCIP threshold and >=80%-calibrated VLM coarse categories."""
    thresh = float(fallback_threshold)
    if face_benchmark_path.exists():
        try:
            fb = json.loads(face_benchmark_path.read_text(encoding="utf-8"))
            sel = str(fb.get("selected", "yolo_onnx + ccip"))
            for row in fb.get("results", []):
                if row.get("method") == sel and row.get("youden_threshold") is not None:
                    thresh = float(row["youden_threshold"])
                    break
        except Exception as exc:
            log.warning("Could not load face benchmark %s: %s", face_benchmark_path, exc)

    enabled_vlm: set[str] = set()
    if vlm_calibration_path.exists():
        try:
            vc = json.loads(vlm_calibration_path.read_text(encoding="utf-8"))
            enabled_vlm = {str(c) for c in (vc.get("enabled_categories") or [])}
        except Exception as exc:
            log.warning("Could not load VLM calibration %s: %s", vlm_calibration_path, exc)
    return thresh, enabled_vlm


def _panel_text(panel: Panel) -> str:
    letters = " ".join(lt.text for lt in panel.letters if lt.text)
    return f"{panel.visual or ''} {panel.invented_reason or ''} {letters}".lower()


def _score_panel_for_sentinel(
    sentinel: Mapping[str, Any],
    panel: Panel,
    *,
    prefer_v66_id: bool = False,
) -> tuple[int, float]:
    """Return `(eligible, score)` matching a sentinel spec to a storyboard `Panel`."""
    if panel.shape is Shape.TEXT_ONLY:
        return (0, 0.0)
    if prefer_v66_id and sentinel.get("v66_panel_id") and panel.panel_id == sentinel["v66_panel_id"]:
        return (1, 10_000.0)

    b0, b1 = (sentinel.get("block_range") or [0, 0])[:2]
    p_blocks = list(panel.source_blocks or [])
    text = _panel_text(panel)
    subs = [str(s).lower() for s in (sentinel.get("text_substrings") or []) if s]
    sub_hits = sum(1 for s in subs if s in text)

    overlap = sum(1 for b in p_blocks if b0 <= b <= b1)
    near_overlap = sum(1 for b in p_blocks if (b0 - 1) <= b <= (b1 + 1))

    # Empty source_blocks (e.g. legacy v66 SFX/reaction panel) only matches on explicit text substrings
    if overlap == 0 and near_overlap == 0 and not (not p_blocks and sub_hits > 0):
        return (0, 0.0)

    score = overlap * 10.0 + near_overlap * 2.0 + sub_hits * 8.0
    purposes = [str(p).lower() for p in (sentinel.get("purpose_hint") or [])]
    if panel.purpose.value.lower() in purposes:
        score += 4.0 + max(0, len(purposes) - purposes.index(panel.purpose.value.lower())) * 0.5

    cast_ids = {m.entity_id for m in panel.cast}
    for exp in sentinel.get("expected_cast") or []:
        eid = str(exp.get("entity_id") or "")
        if eid and not eid.startswith("crowd:") and eid in cast_ids:
            score += 3.0
    return (1, score)


def match_sentinel_panels(
    spec: Mapping[str, Any],
    storyboard: Storyboard,
    *,
    prefer_v66_id: bool = False,
) -> dict[str, Panel | None]:
    """Deterministically map each sentinel entry in `spec` to a `Panel` in `storyboard` (or `None`)."""
    out: dict[str, Panel | None] = {}
    used_counts: dict[str, int] = {}
    for sent in spec.get("sentinels") or []:
        sid = str(sent["id"])
        best_p: Panel | None = None
        best_score = 0.0
        for p in storyboard.panels:
            elig, sc = _score_panel_for_sentinel(sent, p, prefer_v66_id=prefer_v66_id)
            if not elig:
                continue
            adj = sc - used_counts.get(p.panel_id, 0) * 1.5
            if adj > best_score:
                best_score = adj
                best_p = p
        out[sid] = best_p
        if best_p is not None:
            used_counts[best_p.panel_id] = used_counts.get(best_p.panel_id, 0) + 1
    return out


def resolve_reference_paths(
    spec: Mapping[str, Any],
    storyboard: Storyboard,
    *,
    store: Store | None = None,
    refs_dir: Path | None = None,
    explicit_refs: Mapping[str, Path] | None = None,
) -> dict[str, Path]:
    """Collect epoch-matched reference portrait paths (`entity_id` and `entity_id:epoch`)."""
    out: dict[str, Path] = {}
    if explicit_refs:
        for k, v in explicit_refs.items():
            vp = Path(v)
            if vp.exists():
                out[k] = vp

    novel_id = str(spec.get("novel_id") or storyboard.novel_id or "")
    if store is not None and novel_id:
        for k, v in ensure_storyboard_character_refs(
            store, novel_id, storyboard, generate_images=False, extract_vision_dna=False
        ).items():
            if v.exists() and k not in out:
                out[k] = v
        # Ensure every sentinel-referenced (entity_id, epoch) is checked in Store attributes too
        for sent in spec.get("sentinels") or []:
            for entry in [*(sent.get("expected_cast") or []), *(sent.get("forbidden_cast") or [])]:
                eid = str(entry.get("entity_id") or "")
                epoch = str(entry.get("epoch") or "")
                if not eid or eid.startswith("crowd:"):
                    continue
                pid = f"{eid}:{epoch}" if epoch else f"{eid}:body1"
                for target_k, target_id in [("PERSONA", pid), ("SELF", eid)]:
                    rows = store.current_attributes(novel_id, target_k, target_id) if hasattr(store, "current_attributes") else []
                    for r in rows:
                        if r.key == REFERENCE_PATH_KEY and r.value and Path(r.value).exists():
                            out.setdefault(f"{eid}@{pid}", Path(r.value))
                            out.setdefault(f"{eid}:{epoch}" if epoch else eid, Path(r.value))
                            out.setdefault(eid, Path(r.value))

    if refs_dir and refs_dir.is_dir():
        for full_eid in _all_spec_entity_ids(spec):
            if full_eid.startswith("crowd:"):
                continue
            for epoch_name, epoch_aliases in [
                ("past", ("past", "body1")),
                ("present", ("present", "body2", "body1")),
            ]:
                short_sid = hashlib.sha1(f"{full_eid}:{epoch_name}".encode()).hexdigest()[:10]
                cand = refs_dir / f"ref_{short_sid}_{epoch_name}.png"
                if cand.exists():
                    for al in epoch_aliases:
                        out.setdefault(f"{full_eid}:{al}", cand)
                    if epoch_name == "past":
                        out.setdefault(full_eid, cand)
        turn_dir = refs_dir / "turnarounds"
        if turn_dir.is_dir():
            for view_p in sorted(turn_dir.glob("**/view_front.png")):
                # folder e.g. reverend-insanity_self_476821534c_body1
                folder = view_p.parent.name
                parts = folder.split("_")
                if parts:
                    epoch = parts[-1] if parts[-1].startswith("body") else "body1"
                    sid_short = parts[-2] if parts[-1].startswith("body") and len(parts) >= 2 else parts[-1]
                    for full_eid in _all_spec_entity_ids(spec):
                        if full_eid.endswith(f":{sid_short}") or full_eid == sid_short:
                            out.setdefault(f"{full_eid}:{epoch}", view_p)
                            if epoch == "body1":
                                out.setdefault(f"{full_eid}:past", view_p)
                                out.setdefault(full_eid, view_p)
                            else:
                                out.setdefault(f"{full_eid}:present", view_p)
    return out


def _all_spec_entity_ids(spec: Mapping[str, Any]) -> set[str]:
    ids: set[str] = set()
    for s in spec.get("sentinels") or []:
        for e in [*(s.get("expected_cast") or []), *(s.get("forbidden_cast") or [])]:
            if eid := str(e.get("entity_id") or ""):
                ids.add(eid)
    return ids


def _lookup_ref(ref_map: Mapping[str, Path], entity_id: str, epoch: str = "") -> Path | None:
    keys = []
    if epoch:
        pid = f"{entity_id}:{epoch}" if not epoch.startswith(entity_id) else epoch
        keys.extend([f"{entity_id}@{pid}", pid, f"{entity_id}:{epoch}"])
        if epoch == "body1":
            keys.append(f"{entity_id}:past")
        elif epoch == "body2":
            keys.append(f"{entity_id}:present")
    keys.append(entity_id)
    for k in keys:
        if k in ref_map and ref_map[k].exists():
            return ref_map[k]
    return None


def _panel_fit_box_in_strip(raw_size: tuple[int, int], target_rect: tuple[int, int, int, int]) -> tuple[float, int, int]:
    """Match `storyboard_render._fit` center-crop scaling math when computing panel strip coords."""
    rw, rh = raw_size
    tx0, ty0, tx1, ty1 = target_rect
    tw, th = max(1, tx1 - tx0), max(1, ty1 - ty0)
    scale = max(tw / max(1, rw), th / max(1, rh))
    nw, nh = round(rw * scale), round(rh * scale)
    ox = max(0, min((nw - tw) // 2, nw - tw))
    oy = max(0, min((nh - th) // 2, nh - th))
    return scale, ox, oy


def _box_overlap_frac(face_box: tuple[int, int, int, int], letter_box: tuple[int, int, int, int]) -> float:
    fx0, fy0, fx1, fy1 = face_box
    lx0, ly0, lx1, ly1 = letter_box
    ix0, iy0 = max(fx0, lx0), max(fy0, ly0)
    ix1, iy1 = min(fx1, lx1), min(fy1, ly1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    area = max(1, (fx1 - fx0) * (fy1 - fy0))
    return ((ix1 - ix0) * (iy1 - iy0)) / area


def _infer_panel_rects(storyboard: Storyboard, art_dir: Path) -> dict[str, tuple[int, int, int, int]]:
    """Fallback layout computation for legacy `layout.json` files lacking `'panels'` (e.g. v66_phase1)."""
    from echotales.pipeline.pages.storyboard_render import (
        render_storyboard_strip,
        storyboard_dir_images,
    )
    from echotales.pipeline.pages.storyboard_style import DEFAULT_STYLE

    imgs = storyboard_dir_images(storyboard, art_dir)
    res = render_storyboard_strip(storyboard, imgs, DEFAULT_STYLE, drama_fx=False)
    return {p.panel_id: (int(p.rect[0]), int(p.rect[1]), int(p.rect[2]), int(p.rect[3])) for p in res.panels}


def _evaluate_cards(
    storyboard: Storyboard,
    spec: Mapping[str, Any],
    graph_locations: set[str] | None = None,
) -> dict[str, Any]:
    """Check every TIME_PLACE_CARD / name_card against allowed novel/graph locations & forbidden strings."""
    allowed = {str(x).strip().lower() for x in (spec.get("locations_allowed") or []) if str(x).strip()}
    if graph_locations:
        allowed |= {str(x).strip().lower() for x in graph_locations if str(x).strip()}
    forbidden_subs = [str(x).strip().lower() for x in (spec.get("forbidden_card_substrings") or []) if str(x).strip()]

    checked: list[dict[str, Any]] = []
    for p in storyboard.panels:
        tp_texts = [
            lt.text.strip()
            for lt in p.letters
            if lt.kind.value in ("time_place", "name_card") and (lt.text or "").strip()
        ]
        if p.purpose.value != "time_place_card" and not tp_texts:
            continue
        if not tp_texts:
            checked.append({"panel_id": p.panel_id, "text": "", "passed": False, "reason": "empty card"})
            continue
        for txt in tp_texts:
            low = txt.lower()
            bad_sub = next((s for s in forbidden_subs if s in low), None)
            if bad_sub:
                checked.append({"panel_id": p.panel_id, "text": txt, "passed": False, "reason": f"forbidden substring {bad_sub!r}"})
                continue
            loc_hit = any((loc in low or low in loc) for loc in allowed) if allowed else True
            checked.append({
                "panel_id": p.panel_id,
                "text": txt,
                "passed": bool(loc_hit),
                "reason": "ok" if loc_hit else "card text does not match any allowed location in gold/graph",
            })

    total = len(checked)
    passed = sum(1 for c in checked if c["passed"])
    # Rule 7: vacuous 0/0 is a FAIL
    status = "PASS" if (total > 0 and passed == total) else "FAIL"
    return {
        "total": total,
        "passed": passed,
        "status": status,
        "vacuous": total == 0,
        "cards": checked,
    }


def _load_font(size: int = 16) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(p).exists():
            return ImageFont.truetype(p, size=size)
    return ImageFont.load_default()


def build_ab_contact_sheet(
    rows: list[dict[str, Any]],
    out_path: Path,
    *,
    run_label: str = "now",
    thumb_w: int = 380,
    thumb_h: int = 280,
) -> Path:
    """Render side-by-side (`v66` left vs `<run_label>` right) A/B contact sheet PNG for owner sign-off."""
    font_hdr = _load_font(16)
    font_sub = _load_font(13)
    row_hdr_h = 46
    pad = 14
    col_w = thumb_w + pad
    sheet_w = pad * 2 + col_w * 2
    row_h = row_hdr_h + thumb_h + pad
    sheet_h = pad + max(1, len(rows)) * row_h

    canvas = Image.new("RGB", (sheet_w, sheet_h), (24, 24, 28))
    draw = ImageDraw.Draw(canvas)
    status_colors = {
        "PASS": (46, 160, 67),
        "FAIL": (218, 54, 51),
        "UNVERIFIED": (210, 153, 34),
    }

    for idx, row in enumerate(rows):
        y0 = pad + idx * row_h
        st = str(row.get("status", "UNVERIFIED"))
        badge_col = status_colors.get(st, (120, 120, 120))
        draw.rectangle([pad, y0, sheet_w - pad, y0 + row_hdr_h - 6], fill=(36, 38, 44))
        draw.rectangle([pad, y0, pad + 110, y0 + row_hdr_h - 6], fill=badge_col)
        draw.text((pad + 10, y0 + 11), st[:10], fill=(255, 255, 255), font=font_hdr)
        summary_line = f"{row['id']} — {row.get('title', '')[:42]}"
        detail_line = row.get("badge_summary", "")
        draw.text((pad + 122, y0 + 4), summary_line, fill=(240, 240, 240), font=font_hdr)
        draw.text((pad + 122, y0 + 23), detail_line[:88], fill=(185, 195, 210), font=font_sub)

        img_y = y0 + row_hdr_h
        for col_idx, (tag, p_id, img_p) in enumerate([
            ("v66", row.get("v66_panel_id"), row.get("v66_image")),
            (run_label, row.get("panel_id"), row.get("image")),
        ]):
            x0 = pad + col_idx * col_w
            tile = Image.new("RGB", (thumb_w, thumb_h), (44, 46, 52))
            if img_p and Path(img_p).exists():
                with Image.open(img_p) as im:
                    contained = ImageOps.contain(im.convert("RGB"), (thumb_w, thumb_h))
                tile.paste(contained, ((thumb_w - contained.width) // 2, (thumb_h - contained.height) // 2))
            else:
                td = ImageDraw.Draw(tile)
                td.text((thumb_w // 4, thumb_h // 2 - 8), f"{tag}: MISSING", fill=(220, 110, 110), font=font_hdr)
            td = ImageDraw.Draw(tile)
            cap = f"{tag}: {p_id or 'none'}"
            td.rectangle([0, 0, min(thumb_w, len(cap) * 8 + 14), 22], fill=(0, 0, 0))
            td.text((6, 4), cap, fill=(255, 255, 255), font=font_sub)
            canvas.paste(tile, (x0, img_y))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    return out_path


def evaluate_sentinel_run(
    spec_path: str | Path,
    *,
    run_dir: str | Path,
    storyboard_path: str | Path | None = None,
    v66_dir: str | Path | None = None,
    v66_storyboard_path: str | Path | None = None,
    out_dir: str | Path,
    run_label: str = "v68_baseline",
    store: Store | None = None,
    refs_dir: Path | None = None,
    explicit_refs: Mapping[str, Path] | None = None,
    face_benchmark_path: Path = DEFAULT_FACE_BENCHMARK_PATH,
    vlm_calibration_path: Path = DEFAULT_VLM_CALIBRATION_PATH,
    vlm: Any | None = None,
    detect_faces_fn: Callable[[str | Path], list[FaceCropResult]] | None = None,
    embed_fn: Callable[[Image.Image], Any] | None = None,
    sim_fn: Callable[[Any, Any], float] | None = None,
    local_only: bool = True,
) -> dict[str, Any]:
    """Run image-level sentinel evaluation + build side-by-side A/B `sentinel_sheet.png`."""
    spec = load_sentinel_spec(spec_path)
    run_root = Path(run_dir)
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    sb_file = Path(storyboard_path) if storyboard_path else _find_storyboard_file(run_root)
    if not sb_file or not sb_file.exists():
        raise FileNotFoundError(f"Storyboard JSON not found for run {run_root}")
    sb = Storyboard.model_validate_json(sb_file.read_text(encoding="utf-8"))

    art_dir = _find_art_dir(run_root)
    layout_path = _find_layout_file(run_root)
    layout = json.loads(layout_path.read_text(encoding="utf-8")) if layout_path and layout_path.exists() else {}

    v66_root = Path(v66_dir) if v66_dir else None
    v66_sb: Storyboard | None = None
    v66_art_dir: Path | None = None
    v66_matches: dict[str, Panel | None] = {}
    if v66_root and v66_root.exists():
        v66_sb_file = Path(v66_storyboard_path) if v66_storyboard_path else _find_storyboard_file(v66_root)
        if v66_sb_file and v66_sb_file.exists():
            v66_sb = Storyboard.model_validate_json(v66_sb_file.read_text(encoding="utf-8"))
            v66_matches = match_sentinel_panels(spec, v66_sb, prefer_v66_id=True)
        v66_art_dir = _find_art_dir(v66_root)

    threshold, enabled_vlm = load_thresholds_and_calibration(
        face_benchmark_path, vlm_calibration_path, float(spec.get("threshold_youden", 0.825))
    )

    detect_faces = detect_faces_fn or (lambda p: detect_face_boxes(p, detector="yolo_onnx", local_only=local_only))
    embed = embed_fn or (lambda crop: embed_face(crop, "ccip", local_only=local_only))
    sim = sim_fn or (lambda a, b: pair_similarity(a, b, "ccip", local_only=local_only))

    ref_map = resolve_reference_paths(spec, sb, store=store, refs_dir=refs_dir, explicit_refs=explicit_refs)
    ref_emb_cache: dict[Path, Any] = {}

    def _ref_emb(path: Path) -> Any:
        if path not in ref_emb_cache:
            crops = detect_faces(path)
            if crops:
                ref_emb_cache[path] = embed(crops[0].crop)
            else:
                with Image.open(path) as im:
                    ref_emb_cache[path] = embed(im.convert("RGB"))
        return ref_emb_cache[path]

    panel_rects: dict[str, tuple[int, int, int, int]] = {
        str(p["panel_id"]): (int(p["rect"][0]), int(p["rect"][1]), int(p["rect"][2]), int(p["rect"][3]))
        for p in (layout.get("panels") or [])
        if isinstance(p, dict) and p.get("panel_id") and len(p.get("rect") or []) == 4
    }
    if not panel_rects and layout.get("letters") and art_dir.is_dir():
        try:
            panel_rects = _infer_panel_rects(sb, art_dir)
        except Exception as exc:
            log.debug("Could not infer panel rects: %s", exc)

    letters_by_panel: dict[str, list[dict[str, Any]]] = {}
    for lt in layout.get("letters") or []:
        if isinstance(lt, dict) and lt.get("panel_id"):
            letters_by_panel.setdefault(str(lt["panel_id"]), []).append(lt)

    matches = match_sentinel_panels(spec, sb, prefer_v66_id=False)
    graph_locs: set[str] | None = None
    if store is not None and sb.novel_id and hasattr(store, "all_selves"):
        from echotales.core.enums import TargetKind

        graph_locs = {e.canonical_label for e in store.all_selves(sb.novel_id) if e.kind is TargetKind.LOCATION}

    panel_results: list[dict[str, Any]] = []
    sheet_rows: list[dict[str, Any]] = []
    id_tested = id_passed = id_unverified = 0
    occ_tested = occ_occluded = 0
    vlm_tested = vlm_passed = vlm_unverified = 0

    for sent in spec.get("sentinels") or []:
        sid = str(sent["id"])
        mp = matches.get(sid)
        p_id = mp.panel_id if mp else None
        img_p = (art_dir / f"{p_id}.png") if p_id else None
        v66_p = v66_matches.get(sid)
        v66_pid = v66_p.panel_id if v66_p else sent.get("v66_panel_id")
        v66_img = (v66_art_dir / f"{v66_pid}.png") if (v66_art_dir and v66_pid and (v66_art_dir / f"{v66_pid}.png").exists()) else None

        if not img_p or not img_p.exists():
            row = {
                "id": sid,
                "title": sent.get("title", sid),
                "panel_id": p_id,
                "v66_panel_id": v66_pid,
                "image": None,
                "v66_image": str(v66_img) if v66_img else None,
                "status": "FAIL",
                "identity": {"status": "FAIL", "reason": "panel image missing"},
                "occlusion": {"status": "UNVERIFIED", "reason": "panel image missing"},
                "vlm_checks": {"status": "FAIL", "reason": "panel image missing"},
                "badge_summary": "missing panel image",
            }
            panel_results.append(row)
            sheet_rows.append(row)
            id_tested += 1
            continue

        # 1. YOLO face boxes
        faces = detect_faces(img_p)
        # 2. Identity check
        expected_named = [
            e for e in (sent.get("expected_cast") or [])
            if str(e.get("entity_id") or "") and not str(e.get("entity_id")).startswith("crowd:")
        ]
        forbidden = [e for e in (sent.get("forbidden_cast") or []) if str(e.get("entity_id") or "")]
        id_res = _check_identity(
            faces=faces,
            expected=expected_named,
            forbidden=forbidden,
            face_check=bool(sent.get("face_check", True)),
            threshold=threshold,
            ref_map=ref_map,
            ref_emb_fn=_ref_emb,
            embed_fn=embed,
            sim_fn=sim,
        )
        if id_res["status"] == "UNVERIFIED":
            id_unverified += 1
        elif id_res["status"] in ("PASS", "FAIL"):
            id_tested += 1
            if id_res["status"] == "PASS":
                id_passed += 1

        # 3. Face occlusion check
        occ_res = _check_occlusion(
            panel_id=p_id or "",
            img_path=img_p,
            faces=faces,
            panel_rects=panel_rects,
            panel_letters=letters_by_panel.get(p_id or "", []),
        )
        if occ_res["status"] in ("PASS", "FAIL"):
            occ_tested += 1
            if occ_res["status"] == "FAIL":
                occ_occluded += 1

        # 4. Calibrated VLM + deterministic dead_void checks (honest "unverified" for uncalibrated categories)
        vlm_res = _check_vlm_coarse(
            img_p=img_p,
            sent=sent,
            enabled_vlm=enabled_vlm,
            vlm=vlm,
        )
        for c_res in vlm_res["checks"].values():
            if c_res == "PASS":
                vlm_tested += 1
                vlm_passed += 1
            elif c_res == "FAIL":
                vlm_tested += 1
            elif str(c_res).startswith("UNVERIFIED"):
                vlm_unverified += 1

        sub_statuses = [id_res["status"], occ_res["status"], vlm_res["status"]]
        if "FAIL" in sub_statuses:
            overall = "FAIL"
        elif any(s.startswith("UNVERIFIED") for s in sub_statuses):
            overall = "UNVERIFIED"
        else:
            overall = "PASS"

        badge_summary = (
            f"id={id_res['status']} ({id_res.get('best_expected_score', '-')}) | "
            f"vlm={vlm_res['status']} | occ={occ_res['status']}"
        )
        row = {
            "id": sid,
            "title": sent.get("title", sid),
            "panel_id": p_id,
            "v66_panel_id": v66_pid,
            "image": str(img_p),
            "v66_image": str(v66_img) if v66_img else None,
            "status": overall,
            "identity": id_res,
            "occlusion": occ_res,
            "vlm_checks": vlm_res,
            "badge_summary": badge_summary,
        }
        panel_results.append(row)
        sheet_rows.append(row)

    cards_res = _evaluate_cards(sb, spec, graph_locations=graph_locs)
    unresolved_panels = [
        p.panel_id for p in sb.panels
        if any(m.entity_id.startswith("unresolved:") for m in p.cast)
    ]

    # Non-vacuous rules (0/0 = FAIL)
    id_gate_pass = (id_tested > 0 and id_passed == id_tested and id_unverified == 0)
    occ_gate_pass = (occ_tested > 0 and occ_occluded == 0)
    vlm_gate_pass = (vlm_tested > 0 and vlm_passed == vlm_tested)
    cards_gate_pass = (cards_res["status"] == "PASS")

    sheet_path = build_ab_contact_sheet(sheet_rows, out_root / "sentinel_sheet.png", run_label=run_label)
    report = {
        "spec": str(spec_path),
        "novel_id": spec.get("novel_id"),
        "chapter": spec.get("chapter"),
        "run_label": run_label,
        "run_dir": str(run_root),
        "threshold_youden": threshold,
        "calibrated_vlm_categories": sorted(enabled_vlm),
        "unresolved_panels": unresolved_panels,
        "metrics": {
            "identity_tested": id_tested,
            "identity_passed": id_passed,
            "identity_unverified": id_unverified,
            "identity_status": "PASS" if id_gate_pass else ("UNVERIFIED" if (id_tested > 0 and id_passed == id_tested and id_unverified > 0) else "FAIL"),
            "occlusion_tested": occ_tested,
            "occlusion_failed": occ_occluded,
            "occlusion_status": "PASS" if occ_gate_pass else "FAIL",
            "vlm_calibrated_tested": vlm_tested,
            "vlm_calibrated_passed": vlm_passed,
            "vlm_uncalibrated_fields": vlm_unverified,
            "vlm_status": "PASS" if vlm_gate_pass else "FAIL",
            "cards_total": cards_res["total"],
            "cards_passed": cards_res["passed"],
            "cards_status": cards_res["status"],
        },
        "cards": cards_res,
        "sentinels": panel_results,
        "artifacts": {
            "sentinel_sheet": str(sheet_path),
            "report_json": str(out_root / "sentinel_report.json"),
        },
        "overall_gate_passed": bool(id_gate_pass and occ_gate_pass and vlm_gate_pass and cards_gate_pass and not unresolved_panels),
    }
    (out_root / "sentinel_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def _check_identity(
    *,
    faces: list[FaceCropResult],
    expected: list[Mapping[str, Any]],
    forbidden: list[Mapping[str, Any]],
    face_check: bool,
    threshold: float,
    ref_map: Mapping[str, Path],
    ref_emb_fn: Callable[[Path], Any],
    embed_fn: Callable[[Image.Image], Any],
    sim_fn: Callable[[Any, Any], float],
) -> dict[str, Any]:
    if not expected and not forbidden:
        return {"status": "SKIPPED", "reason": "scenic/insert with no named expected/forbidden cast"}

    exp_refs = [(e, _lookup_ref(ref_map, str(e["entity_id"]), str(e.get("epoch") or ""))) for e in expected]
    forb_refs = [(e, _lookup_ref(ref_map, str(e["entity_id"]), str(e.get("epoch") or ""))) for e in forbidden]

    missing_exp = [f"{e['entity_id']}:{e.get('epoch', '')}" for e, rp in exp_refs if rp is None]
    if expected and missing_exp:
        return {
            "status": "UNVERIFIED",
            "reason": f"missing reference portrait(s): {', '.join(missing_exp)}",
            "faces_detected": len(faces),
        }

    if not faces:
        if not face_check and not expected:
            return {"status": "SKIPPED", "reason": "no face expected or detected", "faces_detected": 0}
        return {
            "status": "FAIL" if (face_check or expected) else "UNVERIFIED",
            "reason": "0 faces detected by YOLO",
            "faces_detected": 0,
        }

    face_embs = [embed_fn(f.crop) for f in faces]
    best_exp: float | None = None
    best_exp_id: str | None = None
    best_forb: float | None = None
    best_forb_id: str | None = None

    for fe in face_embs:
        for e, rp in exp_refs:
            if rp is None:
                continue
            sc = float(sim_fn(fe, ref_emb_fn(rp)))
            if best_exp is None or sc > best_exp:
                best_exp = sc
                best_exp_id = f"{e['entity_id']}:{e.get('epoch', '')}"
        for e, rp in forb_refs:
            if rp is None:
                continue
            sc = float(sim_fn(fe, ref_emb_fn(rp)))
            if best_forb is None or sc > best_forb:
                best_forb = sc
                best_forb_id = f"{e['entity_id']}:{e.get('epoch', '')}"

    if expected:
        if best_exp is None:
            return {"status": "FAIL", "reason": "could not score expected entity"}
        forb_beats_exp = best_forb is not None and best_forb >= threshold and best_forb > best_exp
        passed = (best_exp >= threshold) and not forb_beats_exp
        return {
            "status": "PASS" if passed else "FAIL",
            "faces_detected": len(faces),
            "best_expected_entity": best_exp_id,
            "best_expected_score": round(best_exp, 4),
            "best_forbidden_entity": best_forb_id,
            "best_forbidden_score": round(best_forb, 4) if best_forb is not None else None,
            "reason": "ok" if passed else ("forbidden identity beat expected" if forb_beats_exp else f"best expected {best_exp:.3f} < {threshold:.3f}"),
        }

    # Crowd / unnamed panel with forbidden named identities: reject if a face matches forbidden entity >= threshold
    if forb_refs and any(rp is None for _, rp in forb_refs) and best_forb is None:
        return {"status": "UNVERIFIED", "reason": "missing forbidden entity ref for comparison", "faces_detected": len(faces)}
    forb_leak = best_forb is not None and best_forb >= threshold
    return {
        "status": "FAIL" if forb_leak else "PASS",
        "faces_detected": len(faces),
        "best_forbidden_entity": best_forb_id,
        "best_forbidden_score": round(best_forb, 4) if best_forb is not None else None,
        "reason": f"forbidden identity leak ({best_forb_id}={best_forb:.3f})" if forb_leak else "ok",
    }


def _check_occlusion(
    *,
    panel_id: str,
    img_path: Path,
    faces: list[FaceCropResult],
    panel_rects: Mapping[str, tuple[int, int, int, int]],
    panel_letters: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    if not panel_rects or panel_id not in panel_rects:
        return {"status": "UNVERIFIED", "reason": "no panel rect in layout.json"}
    if not faces:
        return {"status": "PASS", "max_overlap_pct": 0.0, "faces_checked": 0, "reason": "no detected faces in panel"}
    if not panel_letters:
        return {"status": "PASS", "max_overlap_pct": 0.0, "faces_checked": len(faces), "reason": "no letters in panel"}

    with Image.open(img_path) as im:
        rw, rh = im.size
    px0, py0, px1, py1 = panel_rects[panel_id]
    scale, ox, oy = _panel_fit_box_in_strip((rw, rh), (px0, py0, px1, py1))

    max_frac = 0.0
    for f in faces:
        fx0, fy0, fx1, fy1 = f.raw_bbox_xyxy or f.bbox_xyxy
        fw, fh = max(1, fx1 - fx0), max(1, fy1 - fy0)
        # Inner core covers eyes and mouth (hair/outer edge contact outside inner core is permitted)
        core = (
            int(px0 + (fx0 + 0.15 * fw) * scale - ox),
            int(py0 + (fy0 + 0.22 * fh) * scale - oy),
            int(px0 + (fx1 - 0.15 * fw) * scale - ox),
            int(py0 + (fy1 - 0.12 * fh) * scale - oy),
        )
        for lt in panel_letters:
            if str(lt.get("kind", "")).lower() == "whisper":
                continue
            box = lt.get("box") or []
            if len(box) != 4:
                continue
            lbox = (int(box[0]), int(box[1]), int(box[2]), int(box[3]))
            frac = _box_overlap_frac(core, lbox)
            if frac > max_frac:
                max_frac = frac

    return {
        "status": "FAIL" if max_frac > 0.0 else "PASS",
        "max_overlap_pct": round(max_frac * 100.0, 2),
        "faces_checked": len(faces),
        "reason": "face eyes/mouth occluded by balloon/caption" if max_frac > 0.0 else "ok",
    }


def _check_vlm_coarse(
    *,
    img_p: Path,
    sent: Mapping[str, Any],
    enabled_vlm: set[str],
    vlm: Any | None,
) -> dict[str, Any]:
    checks: dict[str, str] = {}
    if "dead_void" in enabled_vlm or not enabled_vlm:
        checks["dead_void"] = "FAIL" if check_dead_void_fast(img_p) else "PASS"

    exp_gender = str(sent.get("expected_gender") or "any").lower()
    exp_gender = exp_gender if exp_gender in ("male", "female") else ""
    forb_props = ", ".join(str(x) for x in (sent.get("forbidden_props") or []) if x)

    if vlm is None:
        if exp_gender:
            checks["wrong_gender"] = "UNVERIFIED (no VLM backend)"
        if forb_props:
            checks["prop_error"] = "UNVERIFIED (no VLM backend)"
    else:
        pred = predict_coarse_defects(
            img_p,
            expected_gender=exp_gender,
            forbidden_props=forb_props,
            vlm=vlm,
        )
        if exp_gender:
            if "wrong_gender" in enabled_vlm:
                checks["wrong_gender"] = "FAIL" if pred.get("wrong_gender") else "PASS"
            else:
                checks["wrong_gender"] = f"UNVERIFIED ({_UNCALIBRATED_NOTE})"
        if forb_props:
            if "prop_error" in enabled_vlm:
                checks["prop_error"] = "FAIL" if pred.get("prop_error") else "PASS"
            else:
                checks["prop_error"] = f"UNVERIFIED ({_UNCALIBRATED_NOTE})"

    # Requested checks not yet calibrated >=80% in phase5_vlm_calibration.json stay explicitly UNVERIFIED
    if sent.get("expected_vlm_emotion"):
        checks["laughing_emotion"] = "PASS" if ("wrong_emotion" in enabled_vlm and not predict_coarse_defects(img_p, expected_emotion=str(sent["expected_vlm_emotion"]), vlm=vlm).get("wrong_emotion")) else f"UNVERIFIED ({_UNCALIBRATED_NOTE})"
    if sent.get("expected_age_band") not in (None, "", "any", "mixed"):
        checks["apparent_age"] = f"UNVERIFIED ({_UNCALIBRATED_NOTE})"
    if sent.get("expected_robe_colour") not in (None, "", "any", "not_cultivation"):
        checks["robe_colour"] = f"UNVERIFIED ({_UNCALIBRATED_NOTE})"

    status = "FAIL" if "FAIL" in checks.values() else ("UNVERIFIED" if any(str(v).startswith("UNVERIFIED") for v in checks.values()) else "PASS")
    return {"status": status, "checks": checks}


def _find_storyboard_file(run_root: Path) -> Path | None:
    for cand in [
        run_root / "storyboard.json",
        run_root / "storyboard_ch1.json",
        *sorted(run_root.glob("storyboard*.json")),
        run_root.parent / "storyboard_ch1.json",
        *sorted(run_root.parent.glob("storyboard*.json")),
        run_root.parent.parent / "storyboard" / "ch1.json",
    ]:
        if cand.is_file():
            return cand
    return None


def _find_art_dir(run_root: Path) -> Path:
    for cand in [run_root / "art", run_root / "ch1_storyboard" / "art", run_root]:
        if cand.is_dir() and any(cand.glob("*.png")):
            return cand
    return run_root / "art"


def _find_layout_file(run_root: Path) -> Path | None:
    for cand in [run_root / "layout.json", run_root / "ch1_storyboard" / "layout.json"]:
        if cand.is_file():
            return cand
    return None
