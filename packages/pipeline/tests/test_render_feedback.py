import base64
import io
import json

from echotales.pipeline.render.feedback import correction_decision, observe_panel
from PIL import Image, ImageDraw


def test_observation_contains_real_thumbnail_and_detects_duplicates(tmp_path):
    image = Image.new("RGB", (160, 120), "navy")
    ImageDraw.Draw(image).rectangle((20, 20, 70, 90), fill="orange")
    first = tmp_path / "first.png"
    image.save(first)
    a = observe_panel(first, "a", [])
    thumb = Image.open(io.BytesIO(base64.b64decode(a["thumbnail"]["base64"])))
    assert thumb.size == (128, 96)
    assert a["observed"]["width"] == 160
    assert a["observed"]["mean_rgb"] != [0, 0, 0]
    assert observe_panel(first, "b", [a])["duplicates"][0]["kind"] == "exact"
    image.putpixel((0, 0), (1, 2, 3))
    second = tmp_path / "second.png"
    image.save(second)
    b = observe_panel(second, "b", [a])
    assert b["duplicates"][0]["kind"] == "near"
    assert json.loads(json.dumps(b)) == b
    image = Image.new("RGB", (160, 120), "green")
    image.save(second)
    assert observe_panel(second, "c", [a])["duplicates"] == []
    assert a["ambiguities"]


def test_bounded_policy_and_unreadable_images(tmp_path):
    observation = observe_panel(tmp_path / "missing.png", "x", [])
    assert observation["hard_defects"] == ["unreadable_image"]
    assert correction_decision(observation)["action"] == "rerender"
    assert correction_decision(observation, attempts=1)["exhausted"] is True
    duplicate = {"duplicates": [{"panel_id": "a"}]}
    assert correction_decision(duplicate)["reason"] == "unintentional_duplicate"
    assert correction_decision(duplicate, intentional_repetition=True)["action"] == "accept"
    assert correction_decision(observation, intentional_repetition=True)["action"] == "rerender"
    transparent = tmp_path / "transparent.png"
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(transparent)
    assert observe_panel(transparent, "t", [])["hard_defects"] == ["fully_transparent"]


def test_visual_neighbors_are_compatible_cosine_comparisons():
    from echotales.pipeline.render.feedback import visual_neighbors

    current = {"model": "clip", "revision": "rev", "vector": [2.0, 0.0]}
    history = [
        {"model": "other", "revision": "rev", "vector": [1.0, 0.0]},
        {"model": "clip", "revision": "rev", "vector": [0.0, 1.0]},
        {"model": "clip", "revision": "rev", "vector": [1.0, 1.0]},
        {"model": "clip", "revision": "rev", "vector": [float("nan"), 0]},
    ]
    result = visual_neighbors(current, history)
    assert result["previous_index"] == 2
    assert abs(result["similarity"] - 2 ** -0.5) < 1e-10
    assert visual_neighbors({**current, "vector": [0, 0]}, history)["similarity"] is None


def test_embedding_rejects_cpu_without_loading_model(monkeypatch, tmp_path):
    import pytest

    torch = pytest.importorskip("torch")
    from echotales.pipeline.render.feedback import embed_batch
    from echotales.pipeline.runtime.admission import AdmissionError

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    with pytest.raises(AdmissionError, match="CUDA"):
        embed_batch([str(tmp_path / "unused.png")])
    assert embed_batch([]) == []


def test_observation_supports_both_pillow_pixel_apis(tmp_path, monkeypatch):
    path = tmp_path / "solid.png"
    Image.new("RGB", (8, 8), (20, 40, 60)).save(path)
    calls = []

    def flattened(image):
        calls.append(True)
        return [(20, 40, 60)] * 64

    with monkeypatch.context() as patch:
        patch.setattr(Image.Image, "get_flattened_data", flattened, raising=False)
        modern = observe_panel(path, "x", [])
    assert calls
    with monkeypatch.context() as patch:
        patch.delattr(Image.Image, "get_flattened_data", raising=False)
        legacy = observe_panel(path, "x", [])
    assert modern["descriptor"] == legacy["descriptor"]
    assert modern["observed"]["mean_rgb"] == legacy["observed"]["mean_rgb"] == [20, 40, 60]
