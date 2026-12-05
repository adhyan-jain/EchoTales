"""Unit tests for the pure Part F helpers (no GPU, no model weights)."""

from __future__ import annotations

import numpy as np

from scripts.diagnostic import part_f_lib as lib


def test_cover_crop_box_wider_and_taller_sources():
    box = lib.cover_crop_box(1024, 640, 1024, 576)
    assert box[3] - box[1] == 576 and box[0] == 0 and box[2] == 1024
    x0, y0, x1, y1 = lib.cover_crop_box(768, 1024, 768, 896, y_bias=0.0)
    assert (x0, y0, x1, y1) == (0, 0, 768, 896)
    x0, y0, x1, y1 = lib.cover_crop_box(768, 1024, 768, 896, y_bias=1.0)
    assert (y0, y1) == (128, 1024)
    x0, _, x1, _ = lib.cover_crop_box(960, 576, 1024, 576)  # 960x576 is narrower than 16:9: crop rows, never columns
    assert (x0, x1) == (0, 960)


def test_layer_z_far_to_near_and_clamped():
    assert lib.layer_z(0.0) == 2.0
    assert abs(lib.layer_z(1.0) - 0.6) < 1e-9
    assert lib.layer_z(-3) == 2.0 and abs(lib.layer_z(9) - 0.6) < 1e-9
    assert lib.layer_z(0.2) > lib.layer_z(0.7)


def test_affine_zoom_about_centre_fixes_centre_and_translates():
    m = lib.affine_matrix(1.5, 10.0, -4.0, 200, 100)
    cx, cy = 100.0, 50.0
    x = m @ np.array([cx, cy, 1.0])
    assert abs(x[0] - (cx + 10.0)) < 1e-4 and abs(x[1] - (cy - 4.0)) < 1e-4
    corner = m @ np.array([0.0, 0.0, 1.0])
    assert abs(corner[0] - (-50.0 + 10.0)) < 1e-4


def test_compose_affine_applies_inner_first():
    inner = lib.affine_matrix(1.0, 5.0, 0.0, 10, 10)
    outer = lib.affine_matrix(2.0, 0.0, 0.0, 10, 10, pivot=(0.0, 0.0))
    p = lib.compose_affine(outer, inner) @ np.array([1.0, 1.0, 1.0])
    assert np.allclose(p, [12.0, 2.0])


def test_smooth_noise_bounded_and_deterministic():
    vals = [lib.smooth_noise(i / 24, 3) for i in range(240)]
    assert max(abs(v) for v in vals) <= 1.0
    assert vals == [lib.smooth_noise(i / 24, 3) for i in range(240)]
    assert len(set(round(v, 3) for v in vals)) > 100


def test_shake_zero_before_start_and_decays():
    assert lib.shake_offset(0.5, 1.0, 10) == (0.0, 0.0)
    early = max(abs(lib.shake_offset(1.0 + k / 240, 1.0, 10)[0]) for k in range(24))
    late = max(abs(lib.shake_offset(2.5 + k / 240, 1.0, 10)[0]) for k in range(24))
    assert early > 3 * late


def test_blink_map_identity_when_open_and_squashes_when_closed():
    _, my = lib.blink_squash_map(40, 40, 10, 20, 5, 35, 0.0)
    assert np.allclose(my, np.meshgrid(np.arange(40, dtype=np.float32), np.arange(40, dtype=np.float32))[1])
    _, my = lib.blink_squash_map(40, 40, 10, 20, 5, 35, 1.0)
    assert my[13, 20] < 13.0 and my[17, 20] > 17.0  # rows near the centre sample from the band edges: content shrinks to the centre
    assert my[5, 20] == 5.0 and my[30, 20] == 30.0  # outside the band untouched
    assert my[15, 2] == 15.0  # outside the band columns untouched


def test_glow_mask_peaks_on_bright_spot():
    img = np.full((100, 100, 3), 20, np.uint8)
    img[40:50, 40:50] = 250
    m = lib.glow_mask(img, top_fraction=0.005)
    assert m[45, 45] > 0.9 and m[5, 5] < 0.05 and m.max() <= 1.0


def test_fg_mask_from_depth_finds_near_band_and_rejects_empty():
    depth = np.zeros((100, 100), np.float32)
    depth[:, :12] = 1.0  # window-frame-like near strip on the left
    char = np.zeros_like(depth)
    char[30:90, 40:70] = 1.0
    m = lib.fg_mask_from_depth(depth, char, near_quantile=0.9)
    assert m is not None and m[50, 3] > 200 and m[50, 55] == 0
    assert lib.fg_mask_from_depth(np.random.default_rng(0).random((100, 100)).astype(np.float32) * 0.0, char) is None
    assert lib.fg_mask_from_depth(depth, np.ones_like(depth)) is None


def test_mask_stats_counts_components():
    a = np.zeros((100, 100), np.float32)
    a[10:40, 10:40] = 1.0
    a[60:90, 60:90] = 1.0
    s = lib.mask_stats(a)
    assert s["components"] == 2 and abs(s["area"] - 0.18) < 1e-3


def test_psnr_outside_ignores_masked_region():
    a = np.zeros((20, 20, 3), np.uint8)
    b = a.copy()
    b[:10] = 200  # differs only in the masked half
    mask = np.zeros((20, 20), np.float32)
    mask[:10] = 1.0
    assert lib.psnr_outside(a, b, mask) == 99.0
    assert lib.psnr_outside(a, b, np.zeros((20, 20), np.float32)) < 20


def test_flicker_pan_is_not_flicker_but_brightness_pulse_is():
    rng = np.random.default_rng(1)
    base = (rng.random((96, 128)) * 255).astype(np.uint8)
    base = np.stack([base] * 3, -1)
    big = np.tile(base, (1, 3, 1))
    pan = [big[:, i * 2: i * 2 + 128] for i in range(12)]
    pulse = [np.clip(base.astype(np.float32) * (1.0 + 0.15 * (i % 2)), 0, 255).astype(np.uint8) for i in range(12)]
    still = [base.copy() for _ in range(12)]
    mp, mf, ms = lib.flicker_metrics(pan), lib.flicker_metrics(pulse), lib.flicker_metrics(still)
    assert ms["n_pairs"] == 11 and ms["pixel_lum_delta"] == 0 and ms["warp_err"] < 1e-3
    assert mf["global_lum_delta"] > 0.03 > mp["global_lum_delta"]
    assert mp["pixel_lum_delta"] > mp["warp_err"]  # compensating the pan removes most of the residual


def test_flicker_too_few_frames_is_nan_with_zero_pairs():
    r = lib.flicker_metrics([np.zeros((8, 8, 3), np.uint8)])
    assert r["n_pairs"] == 0 and r["warp_err"] != r["warp_err"]


def test_sample_indices_even_and_endpoints():
    s = lib.sample_indices(49, 5)
    assert s[0] == 0 and s[-1] == 48 and len(s) == 5
    assert lib.sample_indices(3, 9) == [0, 1, 2] and lib.sample_indices(0, 3) == []
