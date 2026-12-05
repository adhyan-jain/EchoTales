"""Unit tests for the pure Part H helpers (no GPU, no weights)."""

from __future__ import annotations

import cv2
import numpy as np

from scripts.diagnostic import part_h_lib as lib


def _balloon_image() -> tuple[np.ndarray, tuple[int, int, int, int]]:
    img = np.full((200, 300, 3), (30, 60, 50), np.uint8)  # dark teal scene
    cv2.ellipse(img, (150, 100), (70, 40), 0, 0, 360, (230, 240, 235), -1)  # light balloon
    cv2.putText(img, "HI", (125, 112), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (20, 20, 20), 2)
    return img, (122, 85, 182, 118)


def test_balloon_mask_finds_balloon_and_fills_text_holes():
    img, box = _balloon_image()
    m, is_b = lib.balloon_mask(img, box)
    assert is_b
    assert m[100, 150] == 255  # a text pixel inside the balloon is covered
    assert m[10, 10] == 0
    area = int((m > 0).sum())
    assert 0.8 * np.pi * 70 * 40 < area < 1.2 * np.pi * 70 * 40


def test_balloon_mask_rejects_plain_background_as_sfx():
    img = np.full((400, 600, 3), (30, 60, 50), np.uint8)
    cv2.putText(img, "PLOP", (100, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (240, 160, 40), 2)
    _, is_b = lib.balloon_mask(img, (98, 78, 190, 108))
    assert not is_b  # the dark background region is far larger than 8x the text box


def test_text_mask_union_and_kinds():
    img, box = _balloon_image()
    cv2.putText(img, "SFX", (10, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (240, 160, 40), 2)
    m, kinds = lib.text_mask(img, [box, (8, 172, 60, 195)])
    assert kinds == [True, False]
    assert m[185, 30] == 255 and m[100, 150] == 255 and m[5, 5] == 0


def test_fit_canvas_wide_source_gets_vertical_bars():
    placed, s = lib.fit_canvas(1103, 531, 1024, 576)
    assert placed[0] == 0 and placed[2] == 1024
    assert placed[1] > 0 and abs(s - 1024 / 1103) < 1e-6
    assert 0 < lib.new_area_fraction(placed, 1024, 576) < 0.2


def test_fit_canvas_exact_aspect_has_no_new_area():
    placed, _ = lib.fit_canvas(1920, 1080, 1024, 576)
    assert lib.new_area_fraction(placed, 1024, 576) == 0.0


def test_outpaint_canvas_mask_covers_new_area_only_plus_seam():
    img = np.full((400, 300, 3), 120, np.uint8)
    canvas, mask, placed = lib.outpaint_canvas(img, 1024, 576, feather=8)
    assert canvas.shape == (576, 1024, 3) and mask.shape == (576, 1024)
    x0, _, x1, _ = placed
    assert mask[288, 5] == 255  # left bar
    assert mask[288, (x0 + x1) // 2] == 0  # source interior untouched
    assert mask[288, x0 + 2] == 255  # seam eroded into the source
    assert (canvas[300, x0 + 20] == 120).all()


def test_cluster_by_distance_and_purity():
    pts = np.array([0.0, 0.05, 0.1, 1.0, 1.05])
    dist = np.abs(pts[:, None] - pts[None, :])
    lab = lib.cluster_by_distance(dist, 0.3)
    assert lab == [0, 0, 0, 1, 1]
    assert lib.purity(["a", "a", "a", "b", "b"], lab) == (5, 5)
    assert lib.purity(["a", "a", "b", "b", "b"], lab) == (4, 5)
    assert lib.pairwise_agreement(["a", "a", "a", "b", "b"], lab) == (10, 10)
    assert lib.cluster_by_distance(np.zeros((0, 0)), 0.3) == []
    assert lib.purity([], []) == (0, 0)


def test_shot_duration_has_floor_and_lead_tail():
    assert lib.shot_duration(0.0) == 3.0
    assert lib.shot_duration(4.0) == 5.05


def test_wer_counts_substitutions_and_ignores_punctuation():
    assert lib.wer("ha... perfect.", "Ha perfect") == (0, 2)
    assert lib.wer("not strong enough", "not strong") == (1, 3)
    assert lib.wer("", "x") == (1, 0)


def test_balloon_mask_rejects_region_that_leaks_over_a_quarter_of_the_image():
    img = np.full((300, 300, 3), (200, 200, 195), np.uint8)  # pale backdrop, text on it
    cv2.putText(img, "Glup", (120, 150), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (20, 20, 20), 2)
    _, is_b = lib.balloon_mask(img, (118, 130, 190, 158))
    assert not is_b
