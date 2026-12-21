"""Synthetic face detailing with boxes and in-memory crops in place of models."""

import base64
import hashlib
import io

import pytest
from echotales.pipeline.render import anchor
from PIL import Image

LEFT = (38, 45, 68, 75)
RIGHT = (158, 45, 188, 75)
PEOPLE = [(20, 20, 95, 180), (130, 20, 210, 180)]


def face_input(index, side, name):
    bio = io.BytesIO()
    Image.new("RGB", (64, 64), "red" if name == "a" else "green").save(bio, format="PNG")
    return {
        "index": index, "position": side, "self_id": name, "persona_id": name + "-body",
        "asset_id": "ref-" + name, "sha256": hashlib.sha256(bio.getvalue()).hexdigest(),
        "image_b64": base64.b64encode(bio.getvalue()).decode(), "prompt": "Portrait " + name,
    }


@pytest.mark.parametrize("case", ["mapped", "no_blocking", "bystander", "ambiguous", "overlap", "missing_reference"])
def test_detail_assigns_all_visible_faces_before_using_references(monkeypatch, case):
    image = Image.new("RGB", (240, 200), "blue")
    actors = [face_input(0, "right", "b"), face_input(1, "left", "a")]
    faces, people = [LEFT, RIGHT], list(reversed(PEOPLE))
    if case == "no_blocking":
        actors[1]["position"] = None
    if case == "bystander":
        people.append((99, 20, 129, 180))
    if case == "ambiguous":
        people[0] = (30, 20, 210, 180)
    if case == "overlap":
        faces, people = [(100, 45, 138, 75), (60, 45, 98, 75)], [(98, 20, 210, 180), (20, 20, 98, 180)]
    if case == "missing_reference":
        actors[0] = {k: actors[0][k] for k in ("index", "position", "self_id", "persona_id")}
    seen = []

    def detect(panel):
        assert panel is image
        seen.append(panel)
        return {"faces": faces, "persons": people}

    monkeypatch.setattr(anchor, "detect_panel_boxes", detect)
    monkeypatch.setattr(anchor, "safe_detect_faces", lambda _: [(18, 18, 46, 46)])
    calls = []

    def refine(crop, actor, seed):
        calls.append((actor["index"], actor["asset_id"], crop.size, seed))
        return Image.new("RGB", crop.size, "red" if actor["self_id"] == "a" else "green")

    result, receipts = anchor.refine_panel_faces(image, actors, refine, seed=13)
    assert len(seen) == 1
    if case in {"mapped", "missing_reference"}:
        assert calls == ([(0, "ref-b", (896, 896), 513)] if case == "mapped" else []) + [(1, "ref-a", (896, 896), 514)]
        assert result.getpixel((53, 60))[0] > 200
        assert result.getpixel((173, 60)) == ((0, 128, 0) if case == "mapped" else (0, 0, 255))
        assert receipts[1]["box"] == list(LEFT)
        assert receipts[1]["sha256"] == actors[1]["sha256"]
    else:
        assert not calls
        assert result.tobytes() == image.tobytes()
        assert [r["status"] for r in receipts] == ["skipped", "skipped"]
        if case == "overlap":
            assert [r["reason"] for r in receipts] == ["overlapping_regions", "overlapping_regions"]


def test_zimage_refinement_uses_each_actors_embedding_and_seed(monkeypatch):
    import sys
    from types import SimpleNamespace

    from echotales.pipeline import workers_zimage

    calls, placements = [], []
    image = Image.new("RGB", (240, 200), "blue")
    actors = [face_input(0, "right", "b"), face_input(1, "left", "a")]
    pipe = SimpleNamespace(scheduler=object(), transformer=object(), vae=object())

    class Img2Img:
        def __init__(self, **kwargs):
            assert kwargs["transformer"] is pipe.transformer and kwargs["vae"] is pipe.vae

        def __call__(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(images=[kwargs["image"]])

    def generator(device):
        assert device == "cuda"
        return SimpleNamespace(manual_seed=lambda seed: seed)

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(Generator=generator))
    monkeypatch.setitem(sys.modules, "diffusers", SimpleNamespace(ZImageImg2ImgPipeline=Img2Img))
    monkeypatch.setattr(workers_zimage, "_verify_component", lambda obj, name: placements.append((obj, name)))
    monkeypatch.setattr(anchor, "detect_panel_boxes", lambda _: {"faces": [LEFT, RIGHT], "persons": PEOPLE})
    monkeypatch.setattr(anchor, "safe_detect_faces", lambda _: [(18, 18, 46, 46)])
    _, receipts = anchor.refine_zimage_faces(
        pipe, image, actors, {0: SimpleNamespace(cuda=lambda: "b"), 1: SimpleNamespace(cuda=lambda: "a")}, 42,
    )
    assert [call["prompt_embeds"] for call in calls] == [["b"], ["a"]]
    assert [call["generator"] for call in calls] == [542, 543]
    assert [(r["box"], r["seed"]) for r in receipts] == [(list(RIGHT), 542), (list(LEFT), 543)]
    assert all(call["width"] == call["height"] == 896 for call in calls)
    assert all(call["num_inference_steps"] == 12 and call["strength"] == 0.45 for call in calls)
    assert placements == [(pipe.transformer, "transformer"), (pipe.vae, "VAE")]
