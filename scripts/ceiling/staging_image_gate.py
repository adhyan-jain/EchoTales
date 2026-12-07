"""Image-level staging verification using local YOLO person + face detectors."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from scripts.ceiling.ccip_utils import FaceBox, PersonBox, detect_faces, detect_persons


@dataclass(slots=True)
class ImageStagingCheck:
    sentinel_id: str
    rule: str
    passed: bool
    person_count: int
    face_count: int
    behind_overlap_count: int
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sentinel_id": self.sentinel_id,
            "rule": self.rule,
            "passed": self.passed,
            "person_count": self.person_count,
            "face_count": self.face_count,
            "behind_overlap_count": self.behind_overlap_count,
            "detail": self.detail,
        }


def _box_area(b: tuple[int, int, int, int]) -> int:
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def count_behind_focus_overlaps(persons: list[PersonBox]) -> int:
    """Count secondary person boxes overlapping the largest (foreground focus) person box."""
    if len(persons) <= 1:
        return 0
    sorted_p = sorted(persons, key=lambda p: -_box_area(p.box))
    focus = sorted_p[0].box
    fx0, fy0, fx1, fy1 = focus
    overlaps = 0
    for other in sorted_p[1:]:
        ox0, oy0, ox1, oy1 = other.box
        ix0, iy0 = max(fx0, ox0), max(fy0, oy0)
        ix1, iy1 = min(fx1, ox1), min(fy1, oy1)
        iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
        if iw <= 0 or ih <= 0:
            continue
        inter = iw * ih
        other_area = max(1, _box_area(other.box))
        # Secondary figure overlapping >= 12% of its own box with the foreground focus box
        if inter / other_area >= 0.12:
            overlaps += 1
    return overlaps


def evaluate_image_staging(
    state: Any,
    image_path: str | Path,
    *,
    persons: list[PersonBox] | None = None,
    faces: list[FaceBox] | None = None,
) -> ImageStagingCheck:
    """Verify rendered image against staging enums using local YOLO person + face detectors."""
    sid = getattr(state, "sentinel_id", "") or Path(image_path).stem
    pop = getattr(state, "population", "solo") or "solo"
    bg_rel = getattr(state, "bg_relation", "none") or "none"
    form = getattr(state, "formation", "none") or "none"

    p_list = detect_persons(image_path) if persons is None else persons
    f_list = detect_faces(image_path) if faces is None else faces
    n_p = len(p_list)
    n_f = len(f_list)
    overlaps = count_behind_focus_overlaps(p_list)

    if form == "rows_facing_focus" or bg_rel == "ritual_same_direction":
        with Image.open(image_path) as im:
            _, h = im.size
        has_front_leader = any(((p.box[1] + p.box[3]) * 0.5) < 0.65 * h for p in p_list)
        passed = n_p >= 2 and n_f <= 1 and has_front_leader
        rule = "ritual_rows"
        detail = f"persons={n_p}(>=2), faces={n_f}(<=1), leader_front={has_front_leader}"
    elif pop == "solo":
        passed = n_p == 1 and n_f >= 1 and overlaps == 0
        rule = "solo"
        detail = f"persons={n_p}(==1), faces={n_f}(>=1), behind_overlap={overlaps}"
    elif pop == "solo_faceless_bg" and bg_rel == "allied_behind":
        passed = n_f == 1 and n_p <= 4
        rule = "faceless_background"
        detail = f"faces={n_f}(==1), persons={n_p}(<=4)"
    elif bg_rel == "hostile_far_side" or form in ("standoff_two_sides", "ring_facing_subject"):
        if pop == "crowd":
            # A crowd in ranks on the far side naturally has overlapping 2D person boxes.
            passed = n_p >= 2
            rule = "crowd_far_side"
        else:
            passed = n_p >= 2 and overlaps == 0
            rule = "nobody_behind_focus"
        detail = f"persons={n_p}(>=2), behind_overlap={overlaps}, faces={n_f}"
    elif pop == "small_group" and bg_rel == "allied_behind":
        # Conversing peers in a small group can stand side-by-side with slight 2D box overlap.
        passed = n_p >= 2
        rule = "group_conversing"
        detail = f"persons={n_p}(>=2), behind_overlap={overlaps}, faces={n_f}"
    else:
        passed = n_p >= 1 and overlaps == 0
        rule = "group_no_overlap"
        detail = f"persons={n_p}(>=1), behind_overlap={overlaps}(==0), faces={n_f}"

    return ImageStagingCheck(
        sentinel_id=sid,
        rule=rule,
        passed=passed,
        person_count=n_p,
        face_count=n_f,
        behind_overlap_count=overlaps,
        detail=detail,
    )
