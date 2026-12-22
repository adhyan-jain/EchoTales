import json
from pathlib import Path

import pytest
from echotales.pipeline import adaptation, paths, review_gate, workers_zimage
from echotales.pipeline.render import feedback
from echotales.pipeline.render.engine import render_batch, renderer_spec
from echotales.pipeline.runtime import admission, model_lock
from echotales.pipeline.storyboard.schema import Storyboard


def make_board(chapter=1):
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": chapter,
        "segments": [{
            "segment_id": "s",
            "chapter": chapter,
            "block_from": 0,
            "block_to": 1,
            "layer": "present",
            "place": "stone chamber",
            "story_time": "late afternoon",
        }],
        "panels": [{
            "panel_id": "p",
            "segment_id": "s",
            "layer": "present",
            "purpose": "beat",
            "visual": "Mira folds an envelope",
            "cast": [{"entity_id": "m", "name": "Mira"}],
            "source_blocks": [0],
        }],
    })


class FakeQwenTokenizer:
    def apply_chat_template(self, messages, *, tokenize, add_generation_prompt, enable_thinking):
        assert not tokenize and add_generation_prompt and enable_thinking
        return "template " * 100 + messages[0]["content"]

    def __call__(self, text, **kwargs):
        return {"input_ids": text.split()}


@pytest.fixture
def capture_requests(monkeypatch):
    monkeypatch.setattr(workers_zimage, "load_tokenizer", lambda *a: FakeQwenTokenizer())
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
    requests_seen = []

    def fake_render(requests, backend):
        requests_seen.extend(requests)
        receipts = render_batch(requests, backend="stub")
        for receipt in receipts:
            receipt["renderer"] = renderer_spec(backend)
        return receipts, None

    monkeypatch.setattr(adaptation, "_render", fake_render)
    return requests_seen


def render(tmp_path, board=None, **kwargs):
    return adaptation.adapt_board(
        board or make_board(), data_root=tmp_path, fmt="comic",
        source_metadata={"source_key": "source"}, **kwargs,
    )


@pytest.mark.parametrize("backend", ["zimage", "stub", "klein"])
def test_request_keeps_reviewed_fact_and_concrete_time(tmp_path, capture_requests, backend):
    root = paths.novel_root("invented", data_root=tmp_path) / "render_facts"
    root.mkdir(parents=True)
    (root / "ch1.json").write_text(json.dumps({
        "source_key": "unverified" if backend == "stub" else "source",
        "reviewer": "synthetic reviewer", "single_frame": True,
        "rules": [{
            "name": "sleeve", "clause": "Mira wears indigo cuffs", "entity_id": "m",
            "first_block": 0, "last_block": 0, "disclosed_from": 0, "evidence_blocks": [0],
        }],
    }))
    result = render(tmp_path, backend=backend)
    request, = capture_requests
    prompt = request["prompt"]
    if backend == "zimage":
        assert "wears indigo cuffs" in prompt and prompt.count("Mira") == 1
    else:
        assert "Mira wears indigo cuffs" in prompt
    assert "late afternoon" in prompt
    assert ("One continuous camera shot" in prompt) is (backend != "zimage")
    assert ("no text, no lettering" in prompt) is (backend != "zimage")
    assert ("depict the present-time story scene" in prompt) is (backend != "zimage")
    manifest = json.loads(Path(result["manifest"]).read_text())
    coverage = manifest["panels"]["p"]["receipt"]["protected_coverage"]
    assert coverage["reviewed_sleeve"] is True
    assert ("single_frame" in coverage) is (backend != "zimage")
    assert ("layer" in coverage) is (backend != "zimage")
    assert coverage == {key: value in prompt for key, value in request["protected"].items()}


@pytest.mark.parametrize(("layer", "positive"), [("past", None), ("memory", "subjective recollection")])
def test_zimage_explicit_montage_and_seed_only_retry(
    tmp_path, capture_requests, monkeypatch, layer, positive,
):
    board = make_board()
    from echotales.pipeline.storyboard.schema import Layer, Purpose

    board.panels[0].layer = Layer(layer)
    board.panels[0].purpose = Purpose.MONTAGE
    board.panels[0].withheld = True
    monkeypatch.setattr(feedback, "correction_decision", lambda *a, **k: {
        "action": "rerender", "reason": "unintentional_duplicate",
    })
    render(tmp_path, board, backend="zimage")
    first, retry = capture_requests
    prompt = first["prompt"]
    assert "use a montage" in prompt
    assert "conceal the identity" in prompt and "Mira" not in prompt
    assert "depict a flashback" not in prompt and "not a verified present event" not in prompt
    if positive:
        assert positive in prompt
    assert retry == dict(first, seed=(first["seed"] + 1) % 2**32)
