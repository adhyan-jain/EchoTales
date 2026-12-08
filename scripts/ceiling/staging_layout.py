"""Genre-neutral synthetic depth layout conditioning generated from staging enums."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

_LAYOUT_FORMATIONS = frozenset({"rows_facing_focus", "standoff_two_sides", "ring_facing_subject"})


def needs_layout_controlnet(state: Any) -> bool:
    """Return True when a shot's staging enums call for geometric layout conditioning."""
    if state is None:
        return False
    form = getattr(state, "formation", None)
    bg_rel = getattr(state, "bg_relation", None)
    return form in _LAYOUT_FORMATIONS or bg_rel == "ritual_same_direction"


def _draw_kneeling_silhouette(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    depth: int,
) -> None:
    """Draw a smooth kneeling mannequin silhouette (head, shoulders, kneeling robe base)."""
    r_head = max(4.0, 14.0 * scale)
    w_sh = max(8.0, 32.0 * scale)
    h_torso = max(12.0, 42.0 * scale)
    w_base = max(10.0, 38.0 * scale)
    h_base = max(8.0, 26.0 * scale)

    # Head
    draw.ellipse(
        [cx - r_head, cy - h_torso * 0.5 - r_head * 1.9, cx + r_head, cy - h_torso * 0.5 + r_head * 0.1],
        fill=min(255, depth + 8),
    )
    # Torso / shoulders
    draw.rounded_rectangle(
        [cx - w_sh * 0.5, cy - h_torso * 0.5, cx + w_sh * 0.5, cy + h_torso * 0.35],
        radius=max(2, int(8 * scale)),
        fill=depth,
    )
    # Kneeling lower body / robe base
    draw.ellipse(
        [cx - w_base * 0.55, cy + h_torso * 0.15, cx + w_base * 0.55, cy + h_torso * 0.15 + h_base],
        fill=max(0, depth - 6),
    )


def _draw_standing_silhouette(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
    depth: int,
) -> None:
    """Draw a smooth standing mannequin silhouette (head, shoulders, torso, legs)."""
    r_head = max(4.0, 13.0 * scale)
    w_sh = max(8.0, 34.0 * scale)
    h_body = max(20.0, 96.0 * scale)

    top = cy - h_body * 0.5
    # Head
    draw.ellipse(
        [cx - r_head, top - r_head * 2.0, cx + r_head, top],
        fill=min(255, depth + 8),
    )
    # Torso + lower body
    draw.rounded_rectangle(
        [cx - w_sh * 0.5, top, cx + w_sh * 0.5, top + h_body],
        radius=max(2, int(8 * scale)),
        fill=depth,
    )


def _base_perspective_canvas(width: int, height: int, *, top_depth: int = 38, bot_depth: int = 190, horizon: float = 0.36) -> Image.Image:
    """Create a smooth perspective depth canvas (far/top darker, near/bottom brighter)."""
    y_norm = np.linspace(0.0, 1.0, height, dtype=np.float32)
    col = np.empty(height, dtype=np.float32)
    h_idx = max(1, int(horizon * height))
    col[:h_idx] = np.linspace(top_depth * 0.7, top_depth, h_idx, dtype=np.float32)
    col[h_idx:] = np.linspace(top_depth + 18, bot_depth, height - h_idx, dtype=np.float32)
    arr = np.broadcast_to(col[:, None], (height, width)).clip(0, 255).astype(np.uint8)
    return Image.fromarray(arr, mode="L")


def render_staging_layout_depth(
    state: Any,
    width: int,
    height: int,
    out_path: Path | None = None,
) -> Image.Image:
    """Generate a synthetic depth/silhouette layout guide purely from staging enums."""
    form = getattr(state, "formation", "none") or "none"
    bg_rel = getattr(state, "bg_relation", "none") or "none"
    pop = getattr(state, "population", "small_group") or "small_group"

    canvas = _base_perspective_canvas(width, height)
    draw = ImageDraw.Draw(canvas)

    if form == "rows_facing_focus" or bg_rel == "ritual_same_direction":
        # Focus structure (shrine/altar/focal point) at top-center
        draw.rectangle(
            [width * 0.34, height * 0.08, width * 0.66, height * 0.38],
            fill=56,
        )
        # Leader kneeling in front of the rows, closest to the focus
        _draw_kneeling_silhouette(draw, width * 0.50, height * 0.48, scale=min(width, height) / 768.0 * 1.15, depth=122)
        # Ordered rows kneeling behind the leader (closer to camera, facing away toward focus)
        n_rows = 3 if pop == "crowd" else 2
        row_ys = [0.60, 0.73, 0.86][:n_rows]
        col_xs = [0.22, 0.37, 0.63, 0.78] if pop == "crowd" else [0.32, 0.68]
        for r_i, ry in enumerate(row_ys):
            depth = 152 + r_i * 22
            scale = (min(width, height) / 768.0) * (1.25 + r_i * 0.22)
            for cx in col_xs:
                _draw_kneeling_silhouette(draw, width * cx, height * ry, scale=scale, depth=depth)

    elif form == "standoff_two_sides":
        # Two opposing sides separated across a clear central gap
        n_opp = 4 if pop == "crowd" else 2
        opp_xs = np.linspace(0.60, 0.88, n_opp)
        for idx, ox in enumerate(opp_xs):
            oy = 0.48 + (idx % 2) * 0.05
            _draw_standing_silhouette(
                draw,
                width * float(ox),
                height * oy,
                scale=(min(width, height) / 768.0) * 1.05,
                depth=112 + (idx % 2) * 10,
            )
        # Foreground subject/anchor on left side (if not pure group reverse)
        if pop in ("solo_faceless_bg", "small_group"):
            _draw_standing_silhouette(
                draw,
                width * 0.22,
                height * 0.62,
                scale=(min(width, height) / 768.0) * 1.65,
                depth=198,
            )

    elif form == "ring_facing_subject":
        # Center subject with wide open space around them; far perimeter figures on left/right edges
        _draw_standing_silhouette(
            draw,
            width * 0.50,
            height * 0.62,
            scale=(min(width, height) / 768.0) * 1.55,
            depth=188,
        )
        for ox in (0.10, 0.21, 0.79, 0.90):
            _draw_standing_silhouette(
                draw,
                width * ox,
                height * 0.45,
                scale=(min(width, height) / 768.0) * 0.85,
                depth=92,
            )

    blurred = canvas.filter(ImageFilter.GaussianBlur(radius=3.0)).convert("RGB")
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        blurred.save(out_path)
    return blurred


def _draw_kneeling_pose_skeleton(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    scale: float,
) -> None:
    """Draw a compact rear-view kneeling OpenPose-style stick skeleton (hips low, knees splayed/folded)."""
    lw = max(2, int(round(4 * scale)))
    neck_y = cy - 16.0 * scale
    head_y = cy - 28.0 * scale
    hip_y = cy + 16.0 * scale
    sh_w = 21.0 * scale
    hip_w = 13.0 * scale
    knee_y = cy + 20.0 * scale
    knee_w = 22.0 * scale
    ankle_y = cy + 28.0 * scale

    # Back-of-head node (no eyes/nose -> naturally faceless rear view)
    draw.line([(cx, head_y), (cx, neck_y)], fill=(255, 0, 0), width=lw)
    # Shoulders
    draw.line([(cx - sh_w, neck_y), (cx + sh_w, neck_y)], fill=(255, 170, 0), width=lw)
    # Arms resting / clasped forward
    draw.line([(cx - sh_w, neck_y), (cx - sh_w * 0.75, cy + 4.0 * scale)], fill=(0, 255, 0), width=lw)
    draw.line([(cx + sh_w, neck_y), (cx + sh_w * 0.75, cy + 4.0 * scale)], fill=(0, 170, 255), width=lw)
    # Spine
    draw.line([(cx, neck_y), (cx, hip_y)], fill=(0, 255, 170), width=lw)
    # Hips, splayed kneeling knees, and folded lower legs
    draw.line([(cx - hip_w, hip_y), (cx + hip_w, hip_y)], fill=(0, 85, 255), width=lw)
    draw.line([(cx - hip_w, hip_y), (cx - knee_w, knee_y)], fill=(170, 0, 255), width=lw)
    draw.line([(cx - knee_w, knee_y), (cx - hip_w * 0.7, ankle_y)], fill=(170, 0, 255), width=lw)
    draw.line([(cx + hip_w, hip_y), (cx + knee_w, knee_y)], fill=(255, 0, 170), width=lw)
    draw.line([(cx + knee_w, knee_y), (cx + hip_w * 0.7, ankle_y)], fill=(255, 0, 170), width=lw)
    for px, py, col in (
        (cx, head_y, (255, 0, 0)),
        (cx, neck_y, (255, 85, 0)),
        (cx - sh_w, neck_y, (255, 170, 0)),
        (cx + sh_w, neck_y, (85, 255, 0)),
        (cx, hip_y, (0, 255, 170)),
        (cx - knee_w, knee_y, (170, 0, 255)),
        (cx + knee_w, knee_y, (255, 0, 170)),
    ):
        r = max(2.0, 4.0 * scale)
        draw.ellipse([px - r, py - r, px + r, py + r], fill=col)


def render_staging_pose_image(
    state: Any,
    width: int,
    height: int,
    out_path: Path | None = None,
) -> Image.Image:
    """Generate an OpenPose-style skeleton control image for ritual_same_direction / rows_facing_focus."""
    pop = getattr(state, "population", "small_group") or "small_group"
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    base_scale = min(width, height) / 768.0
    # Leader kneeling in front of the rows, closest to the focal object
    _draw_kneeling_pose_skeleton(draw, width * 0.50, height * 0.48, scale=base_scale * 1.15)
    # Ordered rows kneeling behind the leader (closer to camera, backs to camera)
    n_rows = 3 if pop == "crowd" else 2
    row_ys = [0.62, 0.75, 0.88][:n_rows]
    col_xs = [0.22, 0.37, 0.63, 0.78] if pop == "crowd" else [0.32, 0.68]
    for r_i, ry in enumerate(row_ys):
        scale = base_scale * (1.25 + r_i * 0.22)
        for cx in col_xs:
            _draw_kneeling_pose_skeleton(draw, width * cx, height * ry, scale=scale)

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path)
    return canvas
