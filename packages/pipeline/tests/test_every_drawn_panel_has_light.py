import pytest
from echotales.pipeline import adaptation, review_gate, workers_zimage
from echotales.pipeline.bible.world_style import FALLBACK_LIGHTS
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


@pytest.mark.parametrize(("layer", "withheld"), [
    ("present", True),
    ("imagined", False),
    ("dream", False),
    ("past", True),
])
def test_opening_drawn_panel_always_gets_scene_light(tmp_path, capture_requests, layer, withheld):
    board = Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": 1,
        "segments": [
            {
                "segment_id": "s_old", "chapter": 1, "block_from": 0, "block_to": 0,
                "layer": "present", "place": "stone courtyard", "story_time": "afternoon",
            },
            {
                "segment_id": "s_new", "chapter": 1, "block_from": 1, "block_to": 2,
                "layer": "present", "place": "timber attic", "story_time": "",
            },
        ],
        "panels": [
            {
                "panel_id": "p0", "segment_id": "s_old", "layer": "present", "purpose": "beat",
                "visual": "Mira walks across the stones", "cast": [{"entity_id": "m", "name": "Mira"}],
                "source_blocks": [0],
            },
            {
                "panel_id": "p_open", "segment_id": "s_new", "layer": layer, "purpose": "establishing",
                "withheld": withheld, "visual": "A dark stair climbs under the eaves",
                "cast": [], "source_blocks": [1],
            },
        ],
    })
    adaptation.adapt_board(
        board, data_root=tmp_path, fmt="comic", backend="zimage",
        source_metadata={"source_key": "source"},
    )
    by_id = {r["panel_id"]: r for r in capture_requests}
    req = by_id["p_open"]
    assert req["protected"].get("lighting")
    assert req["protected"]["lighting"] in FALLBACK_LIGHTS
    assert req["protected"]["lighting"] in req["prompt"]
