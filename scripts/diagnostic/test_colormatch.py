import numpy as np

from scripts.diagnostic import colormatch as cm


def _scene(bg_bgr, seed=0):
    rng = np.random.default_rng(seed)
    img = np.full((240, 320, 3), bg_bgr, np.uint8)
    img[60:180, 120:200] = (90, 110, 180)  # a flat "subject"
    img[100:104, :] = (10, 10, 10)  # a dark line across everything
    return np.clip(img.astype(int) + rng.integers(0, 2, img.shape), 0, 255).astype(np.uint8)


def test_background_mask_excludes_person_column_and_falls_back():
    m = cm.background_mask((240, 320), [(140, 60, 180, 100)])
    assert not m[150, 160] and m[150, 5] and m[10, 160]
    assert cm.background_mask((100, 100), [(0, 0, 100, 100)]).all()


def test_strength_zero_is_identity_and_one_moves_toward_reference():
    src, ref = _scene((60, 90, 40)), _scene((200, 170, 140), 1)
    assert np.abs(cm.transfer(src, ref, 0.0).astype(int) - src.astype(int)).max() <= 1
    full, half = cm.transfer(src, ref, 1.0), cm.transfer(src, ref, 0.5)
    bg = (slice(5, 40), slice(5, 100))
    d0 = np.abs(src[bg].mean((0, 1)) - ref[bg].mean((0, 1))).sum()
    d1, dh = (np.abs(x[bg].mean((0, 1)) - ref[bg].mean((0, 1))).sum() for x in (full, half))
    assert d1 < dh < d0


def test_transfer_is_deterministic():
    src, ref = _scene((60, 90, 40)), _scene((200, 170, 140), 1)
    assert (cm.transfer(src, ref, 0.6) == cm.transfer(src, ref, 0.6)).all()


def test_flat_damage_identity_is_neutral_and_posterising_is_flagged():
    img = _scene((60, 90, 40))
    same = cm.flat_damage(img, img)
    assert same["flat_colours_ratio"] == 1.0 and same["edge_dE"] == 0 and same["L_levels_ratio"] == 1.0
    poster = (img // 32) * 32
    assert cm.flat_damage(img, poster.astype(np.uint8))["flat_colours_ratio"] < 0.5


def test_shift_only_leaves_edge_contrast_closer_to_unchanged_than_full_transfer():
    src, ref = _scene((60, 90, 40)), _scene((200, 170, 140), 1)
    shift = cm.flat_damage(src, cm.transfer(src, ref, 1.0, match_std=False))
    full = cm.flat_damage(src, cm.transfer(src, ref, 1.0, match_std=True))
    assert abs(shift["edge_contrast_ratio"] - 1) <= abs(full["edge_contrast_ratio"] - 1)  # full transfer rescales contrast (here it stretches it)
