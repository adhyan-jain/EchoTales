import numpy as np
import cv2

from scripts.diagnostic import seqmetrics as sm


def _solid(tmp_path, name, bgr, size=(200, 200)):
    p = tmp_path / name
    cv2.imwrite(str(p), np.full((size[1], size[0], 3), bgr, np.uint8))
    return p


def test_colour_variance_zero_for_identical_and_positive_for_shifted(tmp_path):
    a = _solid(tmp_path, "a.png", (40, 60, 80))
    b = _solid(tmp_path, "b.png", (40, 60, 80))
    c = _solid(tmp_path, "c.png", (200, 160, 40))
    assert sm.colour_variance([a, b])["colour_std"] == 0.0
    shifted = sm.colour_variance([a, b, c])
    assert shifted["colour_std"] > 5 and shifted["lighting_std"] > 0


def test_embedding_spread_orders_by_direction():
    same = np.array([[1.0, 0, 0], [2.0, 0, 0]])
    orth = np.array([[1.0, 0, 0], [0, 1.0, 0]])
    assert sm.embedding_spread(same) < 1e-9
    assert abs(sm.embedding_spread(orth) - 1.0) < 1e-9
    assert sm.embedding_spread(same[:1]) == 0.0


def test_torso_region_below_face_and_none_at_bottom_edge():
    box = sm.torso_region((80, 20, 120, 60), (200, 400))
    assert box is not None and box[1] > 60 and box[0] < 80 and box[2] > 120
    assert sm.torso_region((80, 170, 120, 198), (200, 200)) is None


def test_costume_spread_same_clothes_low_different_clothes_high(tmp_path):
    def panel(name, cloth):
        img = np.full((300, 200, 3), (30, 30, 30), np.uint8)
        img[40:80, 80:120] = (150, 190, 230)  # face
        img[100:220, 40:160] = cloth
        p = tmp_path / name
        cv2.imwrite(str(p), img)
        return p

    face = lambda _p: (80, 40, 120, 80)  # noqa: E731
    green1, green2, red = panel("g1.png", (40, 160, 50)), panel("g2.png", (42, 158, 52)), panel("r.png", (30, 30, 200))
    low = sm.costume_spread([green1, green2], face)
    high = sm.costume_spread([green1, red], face)
    assert low is not None and high is not None and low < 0.1 < 0.5 < high
    assert sm.costume_spread([green1], face) is None
    assert sm.costume_spread([green1, red], lambda _p: None) is None
