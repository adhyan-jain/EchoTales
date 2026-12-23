import pytest
from echotales.pipeline import adaptation, review_gate, workers_zimage
from echotales.pipeline.render import feedback
from echotales.pipeline.render.engine import render_batch, renderer_spec
from echotales.pipeline.runtime import admission, model_lock
from echotales.pipeline.storyboard.schema import Storyboard


class _FakeTokenizer:
    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        return "template " * 20 + messages[0]["content"]

    def __call__(self, text, **kwargs):
        return {"input_ids": text.split()}


@pytest.fixture
def capture_requests(monkeypatch):
    monkeypatch.setattr(workers_zimage, "load_tokenizer", lambda *a: _FakeTokenizer())
    monkeypatch.setattr(adaptation, "_run_factual_visual_audit", lambda *a: {"status": "skipped"})
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source")
    monkeypatch.setattr(review_gate, "staleness_reason", lambda *a: None)
    monkeypatch.setattr(review_gate, "unlocked_reason", lambda *a: None)
    monkeypatch.setattr(model_lock, "require_model_lock", lambda *a: None)
    monkeypatch.setattr(admission, "verify_models", lambda: {"models": {
        "z-image-turbo": {"ok": True}, "flux2-klein-4b-q4km": {"ok": True},
    }})
    monkeypatch.setattr(adaptation, "release_render", lambda: None)
    monkeypatch.setattr(adaptation, "_check_pending_adaptation_reviews", lambda *a: None)
    monkeypatch.setattr(feedback, "correction_decision", lambda *a, **k: {"action": "accept"})
    seen = []

    def fake_render(requests, backend):
        seen.extend(requests)
        receipts = render_batch(requests, backend="stub")
        for receipt in receipts:
            receipt["renderer"] = renderer_spec(backend)
        return receipts, None

    monkeypatch.setattr(adaptation, "_render", fake_render)
    return seen


def _board(purpose, shot, visual, cast):
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": 1,
        "segments": [{
            "segment_id": "s",
            "chapter": 1,
            "block_from": 0,
            "block_to": 1,
            "layer": "present",
            "place": "cobblestone market street",
            "story_time": "late afternoon",
        }],
        "panels": [{
            "panel_id": "p",
            "segment_id": "s",
            "layer": "present",
            "purpose": purpose,
            "shot": shot,
            "visual": visual,
            "cast": cast,
            "source_blocks": [0],
        }],
    })


def _render_prompt(tmp_path, capture_requests, purpose, shot, visual, cast=()):
    adaptation.adapt_board(
        _board(purpose, shot, visual, list(cast)),
        data_root=tmp_path,
        fmt="comic",
        backend="zimage",
        source_metadata={"source_key": "source"},
    )
    request, = capture_requests
    return request


@pytest.mark.parametrize("visual", ["Forehead, bruised", "Eyes, grey, sharp", "a person's hand on a rail"])
def test_insert_body_part_drops_place_keeps_light(tmp_path, capture_requests, visual):
    req = _render_prompt(tmp_path, capture_requests, "insert", "insert", visual)
    assert "place" not in req["protected"]
    assert "cobblestone market street" not in req["prompt"]
    assert "lighting" in req["protected"]
    assert req["protected"]["lighting"] in req["prompt"]


def test_insert_object_keeps_place_and_light(tmp_path, capture_requests):
    req = _render_prompt(tmp_path, capture_requests, "insert", "insert", "Brass lamp, dented")
    assert "place" in req["protected"]
    assert "lighting" in req["protected"]


@pytest.mark.parametrize("shot", ["close", "extreme_close"])
def test_closeup_with_body_part_subject_drops_place_keeps_light(tmp_path, capture_requests, shot):
    req = _render_prompt(
        tmp_path, capture_requests, "beat", shot, "Bram's eyes widen",
        cast=[{"entity_id": "b", "name": "Bram"}],
    )
    assert "place" not in req["protected"]
    assert "cobblestone market street" not in req["prompt"]
    assert "lighting" in req["protected"]


def test_closeup_of_person_keeps_place(tmp_path, capture_requests):
    req = _render_prompt(
        tmp_path, capture_requests, "beat", "close", "Mira opens her eyes",
        cast=[{"entity_id": "m", "name": "Mira"}],
    )
    assert "place" in req["protected"]


def test_medium_shot_body_part_keeps_place(tmp_path, capture_requests):
    req = _render_prompt(
        tmp_path, capture_requests, "beat", "medium", "His hand grips the railing",
        cast=[{"entity_id": "b", "name": "Bram"}],
    )
    assert "place" in req["protected"]
