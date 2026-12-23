import base64
import hashlib
import json
from pathlib import Path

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
def capture_render(monkeypatch):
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
        for req, receipt in zip(requests, receipts, strict=True):
            receipt["renderer"] = renderer_spec(backend)
            sources = []
            if req.get("control_image_b64"):
                sources.append("controlnet")
            if req.get("location_plate_b64"):
                sources.append("location_plate")
            if sources:
                receipt["conditioning"] = {"applied": True, "source": "+".join(sources), "references": []}
        return receipts, None

    monkeypatch.setattr(adaptation, "_render", fake_render)
    return seen


def _board():
    return Storyboard.model_validate({
        "novel_id": "invented",
        "chapter": 1,
        "segments": [
            {
                "segment_id": "s_hall",
                "chapter": 1,
                "block_from": 0,
                "block_to": 3,
                "layer": "present",
                "place": "timber guild hall",
                "story_time": "afternoon",
            },
            {
                "segment_id": "s_dock",
                "chapter": 1,
                "block_from": 4,
                "block_to": 5,
                "layer": "present",
                "place": "stone river dock",
                "story_time": "afternoon",
            },
            {
                "segment_id": "s_alley",
                "chapter": 1,
                "block_from": 6,
                "block_to": 6,
                "layer": "present",
                "place": "narrow lantern alley",
                "story_time": "night",
            },
        ],
        "panels": [
            {
                "panel_id": "h1", "segment_id": "s_hall", "layer": "present", "purpose": "beat",
                "visual": "Mira sets a ledger on the desk",
                "cast": [{"entity_id": "m", "name": "Mira"}], "source_blocks": [0],
            },
            {
                "panel_id": "h2", "segment_id": "s_hall", "layer": "present", "purpose": "beat",
                "visual": "Mira turns toward the doorway",
                "cast": [{"entity_id": "m", "name": "Mira"}], "source_blocks": [1],
            },
            {
                "panel_id": "h_insert", "segment_id": "s_hall", "layer": "present", "purpose": "insert",
                "shot": "insert", "visual": "Brass compass, cracked glass", "cast": [], "source_blocks": [2],
            },
            {
                "panel_id": "d1", "segment_id": "s_dock", "layer": "present", "purpose": "beat",
                "visual": "Bram ties the ferry rope",
                "cast": [{"entity_id": "b", "name": "Bram"}], "source_blocks": [4],
            },
            {
                "panel_id": "d2", "segment_id": "s_dock", "layer": "present", "purpose": "beat",
                "visual": "Bram watches the water rise",
                "cast": [{"entity_id": "b", "name": "Bram"}], "source_blocks": [5],
            },
            {
                "panel_id": "a1", "segment_id": "s_alley", "layer": "present", "purpose": "beat",
                "visual": "Cora listens beside a shutter",
                "cast": [{"entity_id": "c", "name": "Cora"}], "source_blocks": [6],
            },
        ],
    })


def test_default_keeps_location_plates_disabled(tmp_path, capture_render):
    result = adaptation.adapt_board(
        _board(), data_root=tmp_path, fmt="comic", backend="zimage",
        source_metadata={"source_key": "source"},
    )
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert not manifest.get("location_plates")
    assert all(not r.get("control_image_b64") and not r.get("location_plate_b64") for r in capture_render)


def test_shared_plate_per_place_excludes_single_and_inserts(tmp_path, capture_render, monkeypatch):
    fake_depth = base64.b64encode(b"fake-depth-png").decode("ascii")
    monkeypatch.setattr(adaptation, "_plate_depth_b64", lambda path: fake_depth)
    result = adaptation.adapt_board(
        _board(), data_root=tmp_path, fmt="comic", backend="zimage",
        source_metadata={"source_key": "source"}, enable_control=True,
    )
    out = Path(result["out_dir"])
    spatial = json.loads((out / "spatial.json").read_text())
    manifest = json.loads(Path(result["manifest"]).read_text())
    plates = manifest["location_plates"]
    assert len(plates) == 2

    # Two panels in one place share a plate hash; two places never do.
    assert spatial["h1"]["location_plate"]["sha256"] == spatial["h2"]["location_plate"]["sha256"]
    assert spatial["d1"]["location_plate"]["sha256"] == spatial["d2"]["location_plate"]["sha256"]
    assert spatial["h1"]["location_plate"]["sha256"] != spatial["d1"]["location_plate"]["sha256"]

    # One-panel place and close-up of a thing get none.
    assert "location_plate" not in spatial["a1"]
    assert "location_plate" not in spatial["h_insert"]

    by_id = {r["panel_id"]: r for r in capture_render}
    plate_reqs = [r for r in capture_render if r["panel_id"].startswith("plate:")]
    assert len(plate_reqs) == 2
    assert all("no people" in r["prompt"].casefold() for r in plate_reqs)

    for pid in ("h1", "h2", "d1", "d2"):
        assert by_id[pid]["control_image_b64"] == fake_depth
        assert by_id[pid]["control_scale"] == pytest.approx(0.38)
        assert "location_plate_b64" not in by_id[pid]
    for pid in ("a1", "h_insert"):
        assert "control_image_b64" not in by_id[pid]
        assert "location_plate_b64" not in by_id[pid]

    plate_path = Path(spatial["h1"]["location_plate"]["path"])
    assert hashlib.sha256(plate_path.read_bytes()).hexdigest() == spatial["h1"]["location_plate"]["sha256"]


def test_same_place_different_light_uses_distinct_plates():
    k1 = adaptation._place_plate_key("timber guild hall", "warm amber daylight")
    k2 = adaptation._place_plate_key("timber guild hall", "cold blue moonlight")
    k3 = adaptation._place_plate_key("  Timber Guild Hall ", "WARM amber daylight ")
    assert k1 is not None and k2 is not None and k3 is not None
    assert k1[2] == k3[2]
    assert k1[2] != k2[2]
