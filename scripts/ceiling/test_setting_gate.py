"""Unit tests for CLIP zero-shot setting gate (F) and embedding duplicate check (G)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from scripts.ceiling.setting_gate import (
    classify_expected_space,
    evaluate_image_setting,
    find_near_duplicates,
    normalize_time_bucket,
)


def test_normalize_time_bucket_and_space() -> None:
    assert normalize_time_bucket("morning") == "day"
    assert normalize_time_bucket("midday") == "day"
    assert normalize_time_bucket("afternoon") == "afternoon"
    assert normalize_time_bucket("sunset") == "sunset"
    assert normalize_time_bucket("night") == "night"

    assert classify_expected_space("mountain_cliff") == "exterior"
    assert classify_expected_space("ancestral_hall") == "interior"
    assert classify_expected_space("fy_room") == "interior"
    assert classify_expected_space("bedroom") == "interior"
    assert classify_expected_space("thought_inset") == "abstract"


def test_setting_gate_passes_matching_and_fails_mismatched(tmp_path: Path) -> None:
    img = tmp_path / "s01.png"
    Image.new("RGB", (64, 64)).save(img)
    st = SimpleNamespace(sentinel_id="s01_accuser1", time_of_day="afternoon", location_id="mountain_cliff")

    # Matching afternoon exterior
    ok = evaluate_image_setting(
        st,
        img,
        time_probs_fn=lambda _p: {"day": 0.25, "afternoon": 0.55, "sunset": 0.15, "night": 0.05},
        space_probs_fn=lambda _p: {"interior": 0.10, "exterior": 0.90},
    )
    assert ok.passed, ok.detail

    # V6-like failure: afternoon cliff rendered as night town
    bad_night = evaluate_image_setting(
        st,
        img,
        time_probs_fn=lambda _p: {"day": 0.05, "afternoon": 0.08, "sunset": 0.12, "night": 0.75},
        space_probs_fn=lambda _p: {"interior": 0.15, "exterior": 0.85},
    )
    assert not bad_night.passed
    assert "night" in bad_night.detail

    # Interior vs exterior mismatch
    st_room = SimpleNamespace(sentinel_id="s12", time_of_day="night", location_id="fy_room")
    bad_ext = evaluate_image_setting(
        st_room,
        img,
        time_probs_fn=lambda _p: {"day": 0.05, "afternoon": 0.05, "sunset": 0.10, "night": 0.80},
        space_probs_fn=lambda _p: {"interior": 0.20, "exterior": 0.80},
    )
    assert not bad_ext.passed
    assert "exterior" in bad_ext.detail


def test_find_near_duplicates_catches_high_similarity(tmp_path: Path) -> None:
    p1 = tmp_path / "l01.png"
    p2 = tmp_path / "l05.png"
    p3 = tmp_path / "l06.png"
    for p in (p1, p2, p3):
        Image.new("RGB", (32, 32)).save(p)

    embs = {
        p1: np.array([1.0, 0.0, 0.0], dtype=np.float32),
        p2: np.array([0.0, 1.0, 0.0], dtype=np.float32),
        p3: np.array([0.0, 0.99, 0.14], dtype=np.float32),
    }
    embs[p3] /= np.linalg.norm(embs[p3])

    dups = find_near_duplicates([p1, p2, p3], threshold=0.92, embed_fn=lambda p: embs[p])
    assert len(dups) == 1
    assert dups[0][0] == p3 and dups[0][1] == p2 and dups[0][2] > 0.92
