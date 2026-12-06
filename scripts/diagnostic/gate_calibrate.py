"""Calibrate Step 3 gate hard checks against the owner's hand-labelled blind form.

Reads data/diagnostic/Gate_label_form.md and data/diagnostic/Gate_label_key.json,
runs the 3 automated checks (CCIP relative identity, detector people count,
clothing-region histogram vs costume swatch), and prints per-check false-reject
rates on frames the owner marked OK, with num/den and the <= 2% rule verdict.

Run from repo root: python -m scripts.diagnostic.gate_calibrate
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import yaml

from scripts.ceiling.ccip_utils import detect_faces, embed_ccip
from scripts.ceiling.style_eval import SENTINEL_CAST_MAP, relative_identity_eval
from scripts.diagnostic import part_d as d
from scripts.diagnostic import seqmetrics as sm
from scripts.diagnostic.common import OUT, ROOT

DEFAULT_FORM = OUT / "Gate_label_form.md"
DEFAULT_KEY = OUT / "Gate_label_key.json"
RI_YAML = ROOT / "data" / "gold" / "sentinels" / "ri_ch1.yaml"
LOTM_YAML = ROOT / "data" / "gold" / "sentinels" / "lotm_ch1.yaml"

FRR_THRESHOLD = 0.02
SWATCH_MAX_DIST = 0.78
NOT_GREEN_MIN_DIST = 0.55

LOTM_FACE_RANGE: dict[str, tuple[int, int]] = {
    "l01_waking_headache": (1, 1),
    "l02_desk_revolver_lamp": (0, 1),
    "l03_crimson_moon": (0, 0),
    "l04_mirror_zhou_linen": (1, 2),
    "l06_bloody_handprint": (0, 1),
    "l07_mirror_temple_wound": (1, 2),
}

_OK_VALUES = {"ok", "pass", "yes", "y", "1", "true"}
_NOT_OK_VALUES = {"not ok", "not_ok", "fail", "no", "n", "0", "false"}
_BLANK_VALUES = {"", "na", "n/a", "-"}

# Representative BGR colours for costume swatches (deep green, white/ivory, beige/linen).
_SWATCH_BGR: dict[str, tuple[tuple[int, int, int], ...]] = {
    "green": ((42, 92, 34), (56, 118, 48), (28, 72, 24)),
    "white": ((236, 238, 240), (220, 224, 228), (245, 245, 245)),
    "linen": ((196, 212, 224), (182, 198, 212), (212, 222, 230)),
}


@dataclass(frozen=True, slots=True)
class OwnerLabel:
    frame_id: str
    identity_ok: bool | None
    people_count_ok: bool | None
    costume_colour_ok: bool | None
    notes: str


def parse_label_value(raw: str, *, frame_id: str, column: str) -> bool | None:
    """Normalize an owner cell string to True (OK), False (NOT OK), or None (blank/NA)."""
    norm = " ".join(raw.strip().lower().split())
    if norm in _BLANK_VALUES:
        return None
    if norm in _OK_VALUES:
        return True
    if norm in _NOT_OK_VALUES:
        return False
    raise ValueError(f"Invalid label {raw!r} for {frame_id} ({column}); expected OK, NOT OK, or blank/NA")


def parse_label_form(text: str) -> dict[str, OwnerLabel]:
    """Parse the markdown table in Gate_label_form.md into frame_id -> OwnerLabel."""
    labels: dict[str, OwnerLabel] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 4:
            continue
        fid = cells[0]
        if not fid or fid.lower() == "frame id" or set(fid) <= {"-", ":"}:
            continue
        notes = cells[4] if len(cells) > 4 else ""
        labels[fid] = OwnerLabel(
            frame_id=fid,
            identity_ok=parse_label_value(cells[1], frame_id=fid, column="identity OK?"),
            people_count_ok=parse_label_value(cells[2], frame_id=fid, column="people count OK?"),
            costume_colour_ok=parse_label_value(cells[3], frame_id=fid, column="costume colour OK?"),
            notes=notes,
        )
    return labels


def build_costume_swatches() -> dict[str, np.ndarray]:
    """Build normalized HSV histograms for each canonical costume swatch."""
    swatches: dict[str, np.ndarray] = {}
    for name, bgr_list in _SWATCH_BGR.items():
        patch = np.zeros((32, 32 * len(bgr_list), 3), dtype=np.uint8)
        for idx, bgr in enumerate(bgr_list):
            patch[:, idx * 32 : (idx + 1) * 32] = bgr
        swatches[name] = sm.region_hist(patch, (0, 0, patch.shape[1], patch.shape[0]))
    return swatches


def check_identity(
    sid: str,
    face_embs: list[np.ndarray],
    face_check: bool,
    refs: dict[str, np.ndarray],
) -> bool | None:
    """CCIP relative identity check; returns None when not applicable to this sentinel."""
    expected = SENTINEL_CAST_MAP.get(sid, ([], []))[0]
    if not (face_check and expected):
        return None
    res = relative_identity_eval(face_embs, expected, refs, margin=d.MARGIN, identity_groups=d.GROUPS)
    return res.get("status") == "PASS"


def check_people_count(sid: str, face_count: int) -> bool | None:
    """Detector people-count check against the sentinel's planned face range."""
    bounds = d.FACE_RANGE.get(sid) or LOTM_FACE_RANGE.get(sid)
    if bounds is None:
        return None
    lo, hi = bounds
    return lo <= face_count <= hi


def check_costume_colour(
    img_bgr: np.ndarray,
    faces: list[Any],
    expected_robe_colour: str | None,
    forbidden_robe_colour: str | None,
    swatches: dict[str, np.ndarray],
) -> bool | None:
    """Compare torso-region HSV histogram against planned costume swatch."""
    if not faces:
        return None
    best = max(faces, key=lambda f: (f.raw_box[2] - f.raw_box[0]) * (f.raw_box[3] - f.raw_box[1]))
    box = sm.torso_region(tuple(best.raw_box), (img_bgr.shape[1], img_bgr.shape[0]))
    if box is None:
        return None
    hist = sm.region_hist(img_bgr, box)

    if expected_robe_colour in swatches:
        return sm.hist_distance(hist, swatches[expected_robe_colour]) <= SWATCH_MAX_DIST
    if expected_robe_colour == "not_green" or forbidden_robe_colour == "green":
        return sm.hist_distance(hist, swatches["green"]) >= NOT_GREEN_MIN_DIST
    return None


def compute_frr(
    pairs: list[tuple[bool | None, bool | None]],
    *,
    threshold: float = FRR_THRESHOLD,
) -> dict[str, Any]:
    """Compute false-reject rate on frames the owner marked OK (True)."""
    eligible = [(owner, auto) for owner, auto in pairs if owner is True and auto is not None]
    den = len(eligible)
    num = sum(1 for _, auto in eligible if auto is False)
    if den == 0:
        return {"num": 0, "den": 0, "frr": None, "passes": None}
    frr = num / den
    return {"num": num, "den": den, "frr": frr, "passes": frr <= threshold}


def _load_face_check_map() -> dict[str, bool]:
    out: dict[str, bool] = {}
    for yaml_path in (RI_YAML, LOTM_YAML):
        for s in yaml.safe_load(yaml_path.read_text(encoding="utf-8"))["sentinels"]:
            out[s["id"]] = bool(s.get("face_check", False))
    return out


def calibrate(form_path: Path = DEFAULT_FORM, key_path: Path = DEFAULT_KEY) -> dict[str, dict[str, Any]]:
    """Run all 3 automated checks on labelled frames and return per-check FRR stats."""
    labels = parse_label_form(form_path.read_text(encoding="utf-8"))
    key_data = json.loads(key_path.read_text(encoding="utf-8"))
    frames = key_data["frames"]
    face_checks = _load_face_check_map()
    _, refs, _ = d.load_refs()
    swatches = build_costume_swatches()

    results: dict[str, list[tuple[bool | None, bool | None]]] = {
        "identity": [],
        "people_count": [],
        "costume_colour": [],
    }

    for fid, meta in frames.items():
        lbl = labels.get(fid)
        if lbl is None:
            continue
        if lbl.identity_ok is None and lbl.people_count_ok is None and lbl.costume_colour_ok is None:
            continue

        img_path = ROOT / meta["file"]
        faces = detect_faces(img_path)
        embs = [embed_ccip(f.crop) for f in faces] if lbl.identity_ok is True else []
        img_bgr = cv2.imread(str(img_path))

        auto_id = check_identity(meta["sid"], embs, face_checks.get(meta["sid"], False), refs)
        auto_cnt = check_people_count(meta["sid"], len(faces))
        auto_col = (
            check_costume_colour(
                img_bgr,
                faces,
                meta.get("expected_robe_colour"),
                meta.get("forbidden_robe_colour"),
                swatches,
            )
            if img_bgr is not None
            else None
        )

        results["identity"].append((lbl.identity_ok, auto_id))
        results["people_count"].append((lbl.people_count_ok, auto_cnt))
        results["costume_colour"].append((lbl.costume_colour_ok, auto_col))

    return {check: compute_frr(pairs) for check, pairs in results.items()}


def format_report(summary: dict[str, dict[str, Any]]) -> str:
    """Format per-check FRR table with num/den and <= 2% rule verdict."""
    lines = ["Step 3 Gate Calibration (false-reject rate on owner-OK frames):", ""]
    lines.append("| check | false rejects (num/den) | FRR | 2% rule |")
    lines.append("|---|---|---|---|")
    for check, stat in summary.items():
        num, den, frr, passes = stat["num"], stat["den"], stat["frr"], stat["passes"]
        if den == 0:
            lines.append(f"| {check} | 0/0 | N/A | PENDING |")
        else:
            verdict = "PASS" if passes else "FAIL"
            lines.append(f"| {check} | {num}/{den} | {frr * 100:.2f}% | {verdict} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description="Calibrate Step 3 gate hard checks against owner labels.")
    ap.add_argument("--form", type=Path, default=DEFAULT_FORM)
    ap.add_argument("--key", type=Path, default=DEFAULT_KEY)
    ap.add_argument("--json-out", type=Path, default=None)
    args = ap.parse_args()

    summary = calibrate(args.form, args.key)
    print(format_report(summary))
    if args.json_out is not None:
        args.json_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
