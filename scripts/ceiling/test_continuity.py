"""Unit tests for per-epoch continuity ledger and CCIP/outfit scoring (synthetic fakes only)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pytest
from PIL import Image

from scripts.ceiling import continuity as cont


@dataclass
class _FakeFace:
    crop: Image.Image
    detected: bool = True
    confidence: float = 0.95
    pad_box: tuple[int, int, int, int] = (20, 10, 60, 50)
    raw_box: tuple[int, int, int, int] = (22, 12, 58, 48)


def _solid_img(
    top_rgb: tuple[int, int, int],
    bottom_rgb: tuple[int, int, int],
    size: tuple[int, int] = (128, 192),
) -> Image.Image:
    """Create a synthetic image with distinct top (face) and bottom (torso) colours."""
    w, h = size
    arr = np.zeros((h, w, 3), dtype=np.uint8)
    arr[: h // 3, :] = top_rgb
    arr[h // 3 :, :] = bottom_rgb
    return Image.fromarray(arr, mode="RGB")


def _cosine_sim(a: np.ndarray, b: np.ndarray) -> float:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def test_continuity_enabled_default_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ECHOTALES_CONTINUITY", raising=False)
    assert cont.continuity_enabled() is False

    for val in ("1", "true", "ON", "yes"):
        monkeypatch.setenv("ECHOTALES_CONTINUITY", val)
        assert cont.continuity_enabled() is True

    for val in ("0", "false", "off", "no"):
        monkeypatch.setenv("ECHOTALES_CONTINUITY", val)
        assert cont.continuity_enabled() is False


def test_ledger_keyed_by_entity_and_epoch_separate_keys() -> None:
    emb_teen = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    emb_adult = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    img_teen = _solid_img((220, 200, 180), (40, 60, 180))
    img_adult = _solid_img((210, 190, 170), (20, 140, 40))

    def fake_detect(img: Any) -> list[_FakeFace]:
        return [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))]

    def fake_embed(crop: Image.Image) -> np.ndarray:
        return emb_teen if crop is img_teen else emb_adult

    ledger = cont.ContinuityLedger(detect_fn=fake_detect, embed_fn=fake_embed, sim_fn=_cosine_sim)
    e_teen = ledger.register_reference("fang_yuan", "teen", img_teen)
    e_adult = ledger.register_reference("fang_yuan", "adult", img_adult)

    assert e_teen is not None and e_adult is not None
    assert ledger.has("fang_yuan", "teen")
    assert ledger.has("fang_yuan", "adult")
    assert np.allclose(ledger.get("fang_yuan", "teen").face_emb, emb_teen)
    assert np.allclose(ledger.get("fang_yuan", "adult").face_emb, emb_adult)
    assert ledger.get("fang_yuan", "teen").outfit_hist is not None
    assert ledger.get("fang_yuan", "adult").outfit_hist is not None


def test_ledger_locks_first_accepted_frame_without_overwriting() -> None:
    emb1 = np.array([1.0, 0.0], dtype=np.float32)
    emb2 = np.array([0.0, 1.0], dtype=np.float32)
    img1 = _solid_img((200, 200, 200), (180, 30, 30))
    img2 = _solid_img((200, 200, 200), (30, 30, 180))

    ledger = cont.ContinuityLedger(
        detect_fn=lambda img: [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))],
        embed_fn=lambda crop: emb1 if crop is img1 else emb2,
        sim_fn=_cosine_sim,
    )
    ledger.register_from_frame("hero", "epoch1", img1)
    ledger.register_from_frame("hero", "epoch1", img2)

    assert np.allclose(ledger.get("hero", "epoch1").face_emb, emb1)


def test_score_frame_hungarian_matching_and_relative_margin() -> None:
    emb_a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
    emb_b = np.array([0.0, 1.0, 0.0], dtype=np.float32)
    ref_a = _solid_img((200, 200, 200), (20, 40, 200))
    ref_b = _solid_img((200, 200, 200), (200, 40, 20))

    crop_a = Image.new("RGB", (32, 32), (10, 10, 10))
    crop_b = Image.new("RGB", (32, 32), (20, 20, 20))
    scene = _solid_img((200, 200, 200), (20, 40, 200))

    def fake_detect(img: Any) -> list[_FakeFace]:
        if img is ref_a or img is ref_b:
            return [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))]
        # Scene has B first, A second (swapped order)
        return [
            _FakeFace(crop=crop_b, raw_box=(80, 10, 110, 48)),
            _FakeFace(crop=crop_a, raw_box=(20, 10, 50, 48)),
        ]

    def fake_embed(crop: Image.Image) -> np.ndarray:
        if crop is ref_a or crop is crop_a:
            return np.array([0.9, 0.1, 0.0], dtype=np.float32) if crop is crop_a else emb_a
        return np.array([0.2, 0.8, 0.0], dtype=np.float32) if crop is crop_b else emb_b

    ledger = cont.ContinuityLedger(detect_fn=fake_detect, embed_fn=fake_embed, sim_fn=_cosine_sim)
    ledger.register_reference("A", "e1", ref_a)
    ledger.register_reference("B", "e1", ref_b)

    cast = [("A", "e1"), ("B", "e1")]
    scores = ledger.score_frame(scene, cast)

    assert scores[("A", "e1")].matched is True
    assert scores[("B", "e1")].matched is True
    assert scores[("A", "e1")].face_box == (20, 10, 50, 48)
    assert scores[("B", "e1")].face_box == (80, 10, 110, 48)
    assert scores[("A", "e1")].own_sim == pytest.approx(_cosine_sim(np.array([0.9, 0.1, 0.0]), emb_a), abs=1e-5)
    assert scores[("A", "e1")].margin == pytest.approx(
        scores[("A", "e1")].own_sim - scores[("A", "e1")].best_other_sim,
        abs=1e-5,
    )
    assert scores[("A", "e1")].margin > 0.5
    assert scores[("A", "e1")].outfit_dist is not None


def test_select_best_uses_min_margin_and_outfit_tiebreaker() -> None:
    emb_a = np.array([1.0, 0.0], dtype=np.float32)
    emb_b = np.array([0.0, 1.0], dtype=np.float32)
    ref_a = _solid_img((200, 200, 200), (20, 40, 200))
    ref_b = _solid_img((200, 200, 200), (20, 40, 200))

    # Candidate 0: A strong, B wrong face (negative margin)
    # Candidate 1: A & B tied margin ~0.4, wrong outfit colour (green)
    # Candidate 2: A & B same margin ~0.4, matching outfit colour (blue)
    cand0 = _solid_img((200, 200, 200), (20, 40, 200))
    cand1 = _solid_img((200, 200, 200), (20, 200, 40))
    cand2 = _solid_img((200, 200, 200), (20, 40, 200))

    c0_a, c0_b = Image.new("RGB", (16, 16), 1), Image.new("RGB", (16, 16), 2)
    c1_a, c1_b = Image.new("RGB", (16, 16), 3), Image.new("RGB", (16, 16), 4)
    c2_a, c2_b = Image.new("RGB", (16, 16), 5), Image.new("RGB", (16, 16), 6)

    def fake_detect(img: Any) -> list[_FakeFace]:
        if img is ref_a or img is ref_b:
            return [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))]
        if img is cand0:
            return [_FakeFace(crop=c0_a, raw_box=(20, 10, 60, 50)), _FakeFace(crop=c0_b, raw_box=(70, 10, 110, 50))]
        if img is cand1:
            return [_FakeFace(crop=c1_a, raw_box=(20, 10, 60, 50)), _FakeFace(crop=c1_b, raw_box=(70, 10, 110, 50))]
        return [_FakeFace(crop=c2_a, raw_box=(20, 10, 60, 50)), _FakeFace(crop=c2_b, raw_box=(70, 10, 110, 50))]

    emb_map = {
        id(ref_a): emb_a,
        id(ref_b): emb_b,
        id(c0_a): np.array([1.0, 0.0], dtype=np.float32),
        id(c0_b): np.array([0.8, 0.2], dtype=np.float32),  # B looks more like A!
        id(c1_a): np.array([0.8, 0.2], dtype=np.float32),
        id(c1_b): np.array([0.2, 0.8], dtype=np.float32),
        id(c2_a): np.array([0.8, 0.2], dtype=np.float32),
        id(c2_b): np.array([0.2, 0.8], dtype=np.float32),
    }

    ledger = cont.ContinuityLedger(
        detect_fn=fake_detect,
        embed_fn=lambda crop: emb_map[id(crop)],
        sim_fn=_cosine_sim,
    )
    ledger.register_reference("A", "e1", ref_a)
    ledger.register_reference("B", "e1", ref_b)

    best_idx, all_scores = ledger.select_best([cand0, cand1, cand2], [("A", "e1"), ("B", "e1")])
    assert best_idx == 2
    assert len(all_scores) == 3
    assert all_scores[0][("B", "e1")].margin < 0


def test_sequence_continuity_counts_face_changed_and_sim_stats() -> None:
    emb_a = np.array([1.0, 0.0], dtype=np.float32)
    emb_b = np.array([0.0, 1.0], dtype=np.float32)
    ref_a = _solid_img((200, 200, 200), (20, 40, 200))
    ref_b = _solid_img((200, 200, 200), (200, 40, 20))

    f0 = _solid_img((200, 200, 200), (20, 40, 200))
    f1 = _solid_img((200, 200, 200), (20, 40, 200))
    f2 = _solid_img((200, 200, 200), (20, 40, 200))

    crops = {
        id(f0): (Image.new("RGB", (16, 16)), Image.new("RGB", (16, 16))),
        id(f1): (Image.new("RGB", (16, 16)), Image.new("RGB", (16, 16))),
        id(f2): (Image.new("RGB", (16, 16)), Image.new("RGB", (16, 16))),
    }
    emb_map = {
        id(ref_a): emb_a,
        id(ref_b): emb_b,
        id(crops[id(f0)][0]): np.array([1.0, 0.0], dtype=np.float32),
        id(crops[id(f0)][1]): np.array([0.0, 1.0], dtype=np.float32),
        # Frame 1: A's face drifts closer to B (face changed!)
        id(crops[id(f1)][0]): np.array([0.3, 0.7], dtype=np.float32),
        id(crops[id(f1)][1]): np.array([0.0, 1.0], dtype=np.float32),
        id(crops[id(f2)][0]): np.array([0.9, 0.1], dtype=np.float32),
        id(crops[id(f2)][1]): np.array([0.1, 0.9], dtype=np.float32),
    }

    def fake_detect(img: Any) -> list[_FakeFace]:
        if img is ref_a or img is ref_b:
            return [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))]
        ca, cb = crops[id(img)]
        return [_FakeFace(crop=ca, raw_box=(20, 10, 50, 48)), _FakeFace(crop=cb, raw_box=(70, 10, 100, 48))]

    ledger = cont.ContinuityLedger(
        detect_fn=fake_detect,
        embed_fn=lambda crop: emb_map[id(crop)],
        sim_fn=_cosine_sim,
    )
    ledger.register_reference("A", "e1", ref_a)
    ledger.register_reference("B", "e1", ref_b)

    summary = ledger.sequence_continuity([f0, f1, f2], [("A", "e1"), ("B", "e1")])
    a_stats = summary[("A", "e1")]
    b_stats = summary[("B", "e1")]

    assert a_stats["n_frames"] == 3
    assert a_stats["n_matched"] == 3
    assert a_stats["face_changed_count"] == 1
    assert a_stats["min_own_sim"] < 0.5
    assert a_stats["mean_own_sim"] < 1.0
    assert b_stats["face_changed_count"] == 0


def test_no_faces_handled_gracefully() -> None:
    ref = _solid_img((200, 200, 200), (20, 40, 200))
    empty = _solid_img((10, 10, 10), (10, 10, 10))
    emb = np.array([1.0, 0.0], dtype=np.float32)

    ledger = cont.ContinuityLedger(
        detect_fn=lambda img: [_FakeFace(crop=img, raw_box=(40, 10, 88, 58))] if img is ref else [],
        embed_fn=lambda _crop: emb,
        sim_fn=_cosine_sim,
    )
    ledger.register_reference("A", "e1", ref)
    scores = ledger.score_frame(empty, [("A", "e1")])
    assert scores[("A", "e1")].matched is False
    assert scores[("A", "e1")].own_sim is None
    assert scores[("A", "e1")].margin is None
