import json
from pathlib import Path

import pytest
from echotales.pipeline.adaptation import adapt_board
from echotales.pipeline.storyboard.schema import Storyboard


def test_gpu_worker_cleanup_escalates_without_unbounded_wait():
    from echotales.pipeline.adaptation import _stop_gpu_worker

    class HungWorker:
        def __init__(self):
            self.calls = []
            self.alive = True

        def join(self, timeout):
            assert timeout > 0
            self.calls.append(("join", timeout))

        def is_alive(self):
            return self.alive

        def terminate(self):
            self.calls.append("terminate")

        def kill(self):
            self.calls.append("kill")
            self.alive = False

    worker = HungWorker()
    _stop_gpu_worker(worker)
    assert worker.calls == [("join", 5), "terminate", ("join", 5), "kill", ("join", 5)]


@pytest.mark.parametrize("failure", ["file_sync", "replace", "directory_sync"])
def test_manifest_publication_failure_keeps_complete_state(tmp_path, monkeypatch, failure):
    from echotales.pipeline import adaptation

    path = tmp_path / "manifest.json"
    path.write_text('{"status": "old"}', encoding="utf-8")
    from echotales.pipeline import persistence

    original_sync = persistence.os.fsync
    calls = 0

    def sync(fd):
        nonlocal calls
        calls += 1
        if calls == (2 if failure == "directory_sync" else 1):
            raise OSError("injected sync failure")
        original_sync(fd)

    def replace(*args):
        raise OSError("injected replace failure")

    if failure == "replace":
        monkeypatch.setattr(persistence.os, "replace", replace)
    else:
        monkeypatch.setattr(persistence.os, "fsync", sync)
    with pytest.raises(OSError, match="injected"):
        adaptation._write(path, {"status": "new"})
    assert json.loads(path.read_text())["status"] == ("new" if failure == "directory_sync" else "old")
    assert list(tmp_path.iterdir()) == [path]


def test_resume_replays_visual_feedback_across_batch_boundary(tmp_path, monkeypatch):
    from echotales.pipeline import adaptation
    from echotales.pipeline.render import feedback

    sample = board()
    prototype = sample.panels[0]
    sample.panels = [prototype.model_copy(update={"panel_id": f"p{i}"}) for i in range(5)]
    dispatches = []
    original = adaptation._render

    def render(requests, backend):
        dispatches.extend(requests)
        return original(requests, backend)

    monkeypatch.setattr(adaptation, "_render", render)
    monkeypatch.setattr(feedback, "correction_decision", lambda *a, **k: {"action": "accept"})
    first = adapt_board(sample, data_root=tmp_path, fmt="comic")
    root = Path(first["out_dir"])
    before = (root / "panel_plan.jsonl").read_bytes()
    observations = json.loads((root / "manifest.json").read_text())["observations"]
    assert len(dispatches) == 5
    assert len(observations) == 5
    dispatches.clear()
    resumed = adapt_board(sample, data_root=tmp_path, fmt="comic", resume=True)
    assert resumed["out_dir"] == first["out_dir"]
    assert dispatches == []
    assert (root / "panel_plan.jsonl").read_bytes() == before
    replayed = json.loads((root / "manifest.json").read_text())["observations"]
    assert [o["descriptor"]["sha256"] for o in replayed] == [o["descriptor"]["sha256"] for o in observations]
    # A matching request alone cannot authorize a corrupted cached image.
    manifest = json.loads((root / "manifest.json").read_text())
    damaged = Path(manifest["panels"]["p0"]["receipt"]["output_path"])
    damaged.write_bytes(b"interrupted or externally modified image")
    adapt_board(sample, data_root=tmp_path, fmt="comic", resume=True)
    assert [request["panel_id"] for request in dispatches] == ["p0"]
    restored = json.loads((root / "manifest.json").read_text())
    assert restored["panels"]["p0"]["sha256"] == manifest["panels"]["p0"]["sha256"]
    assert (root / "panel_plan.jsonl").read_bytes() == before


def test_multicharacter_count_survives_dispatch_and_receipt(tmp_path):
    from echotales.pipeline.storyboard.schema import CastMember

    sample = board()
    sample.panels[0].cast.append(CastMember(entity_id="bo", name="Bo"))
    sample.panels[0].withheld = False
    sample.panels[0].visual = "Alice and Bo exchange a sealed envelope"
    result = adapt_board(sample, data_root=tmp_path, fmt="comic")
    manifest = json.loads(Path(result["manifest"]).read_text())
    panel = manifest["panels"]["p"]
    request = panel["executed_request"]
    assert "Alice" in request["protected"]["cast"]
    assert "Bo" in request["protected"]["cast"]
    assert "at least 2 distinct present characters" in request["protected"]["cast_count"]
    assert request["protected"]["cast_count"] in panel["receipt"]["prompt"]
    assert panel["receipt"]["protected_coverage"]["cast_count"] is True
    root = Path(result["out_dir"])
    timeline = json.loads((root / manifest["visual_timeline"]).read_text())
    entry = timeline["panels"][0]
    assert entry["image"]["sha256"] == panel["sha256"]
    assert entry["measurements"]["descriptor"]["sha256"] == panel["sha256"]
    assert entry["semantic_visual_information"] == {"status": "unverified", "claims": []}
    assert "cast" not in entry["measurements"]
    assert entry["disclosure_position"] == {"chapter": 1, "source_blocks": [0]}
    from echotales.pipeline.storyboard.visual_timeline import build_visual_timeline

    Path(entry["image"]["path"]).write_bytes(b"modified image")
    with pytest.raises(ValueError, match="image integrity failed"):
        build_visual_timeline(sample, manifest, json.loads((root / "sequence.json").read_text()), [])


def board():
    return Storyboard.model_validate(
        {
            "novel_id": "synthetic",
            "chapter": 1,
            "segments": [
                {
                    "segment_id": "s",
                    "chapter": 1,
                    "block_from": 0,
                    "block_to": 0,
                    "layer": "present",
                }
            ],
            "panels": [
                {
                    "panel_id": "p",
                    "segment_id": "s",
                    "layer": "present",
                    "purpose": "beat",
                    "visual": "Alice waits",
                    "camera_axis": "Alice on the left",
                    "withheld": True,
                    "cast": [{"entity_id": "alice", "name": "Alice"}],
                    "source_blocks": [0],
                    "letters": [{"kind": "speech", "text": "Hello", "source_span_id": "span"}],
                }
            ],
        }
    )


def test_artifacts_receipts_and_withheld_prompt(tmp_path):
    result = adapt_board(board(), data_root=tmp_path, fmt="comic")
    out = Path(result["out_dir"])
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert "alice" not in manifest["panels"]["p"]["receipt"]["prompt"].lower()
    assert (out / "storyboard.json").is_file()
    assert json.loads((out / "design.json").read_text())["panels"]["p"]
    assert json.loads((out / "spatial.json").read_text())["p"]["conditioning"] == {}
    plan = json.loads((out / "sequence.json").read_text())
    assert plan["panels"][0]["audience"]["lettered_span_ids"] == ["span"]
    assert json.loads((out / "lettering_receipts.json").read_text())[0]["accepted"]


def test_declared_symbolic_and_memory_treatment_reaches_renderer_prompt(tmp_path):
    from echotales.pipeline.storyboard.schema import Layer, Purpose

    sample = board()
    sample.panels[0].layer = Layer.MEMORY
    sample.panels[0].purpose = Purpose.SYMBOLIC
    result = adapt_board(sample, data_root=tmp_path, fmt="comic")
    manifest = json.loads(Path(result["manifest"]).read_text())
    prompt = manifest["panels"]["p"]["receipt"]["prompt"]
    assert "subjective memory or recollection" in prompt
    assert "visibly symbolic or metaphorical imagery" in prompt
    assert "not a verified present event" in prompt


def test_storyboard_shot_rationale_reaches_renderer_prompt(tmp_path):
    sample = board()
    sample.panels[0].withheld = False
    sample.panels[0].shot_reason = "Keep the empty doorway after the threat leaves to make the silence register."
    sample.panels[0].beat = "foreshadow"
    sample.panels[0].match_cut_anchor = "the same red lantern in both rooms"
    result = adapt_board(sample, data_root=tmp_path, fmt="comic")
    manifest = json.loads(Path(result["manifest"]).read_text())
    receipt = manifest["panels"]["p"]["receipt"]
    assert "Keep the empty doorway after the threat leaves to make the silence register." in receipt["prompt"]
    assert receipt["protected_coverage"]["directing_rationale"] is True
    assert "emphasize only the source-attested clue as foreshadowing" in receipt["prompt"]
    assert "the same red lantern in both rooms" in receipt["prompt"]
    assert receipt["protected_coverage"]["match_cut_anchor"] is True


def test_contextual_modality_treatment_reaches_renderer_prompt(tmp_path):
    from echotales.pipeline.storyboard.schema import LetterKind

    sample = board()
    panel = sample.panels[0]
    panel.withheld = False
    panel.visual = "A symbolic visualization of the stated ability mechanism."
    panel.letters[0].kind = LetterKind.NARRATION
    panel.letters[0].text = "According to a report, this ability might change the outcome."
    result = adapt_board(sample, data_root=tmp_path, fmt="comic")
    out = Path(result["out_dir"])
    plan = json.loads((out / "sequence.json").read_text())["panels"][0]
    prompt = json.loads(Path(result["manifest"]).read_text())["panels"]["p"]["receipt"]["prompt"]
    assert {"reported", "hypothetical", "abstract_mechanics", "caption"} <= set(plan["modalities"])
    assert "treat this as an attributed report or rumour" in prompt
    assert "visibly distinguish this possibility from factual events" in prompt
    assert "clear symbolic visualization of only the stated mechanism" in prompt


def test_text_only_panel_is_composed_without_diffusion(tmp_path, monkeypatch):
    from echotales.pipeline.storyboard.schema import Shape

    sample = board()
    sample.panels[0].shape = Shape.TEXT_ONLY
    sample.panels[0].visual = ""

    def forbidden_render(*args, **kwargs):
        raise AssertionError("text-only panel must not invoke image generation")

    monkeypatch.setattr("echotales.pipeline.adaptation._render", forbidden_render)
    result = adapt_board(sample, data_root=tmp_path, fmt="both")
    out = Path(result["out_dir"])
    manifest = json.loads(Path(result["manifest"]).read_text())
    row = json.loads((out / "panel_plan.jsonl").read_text())
    assert manifest["panels"]["p"]["status"] == "composed_only"
    assert manifest["panels"]["p"]["source_span_ids"] == ["span"]
    assert row["provenance"] == "composed"
    assert row["image_path"] == ""
    assert not (out / "images" / "0000.png").exists()
    assert result["exports"]["formats"].keys() == {"comic", "webtoon"}


def test_plan_only_records_spatial_and_storyboard(tmp_path):
    result = adapt_board(board(), data_root=tmp_path, plan_only=True)
    out = Path(result["out_dir"])
    assert (out / "spatial.json").is_file()
    assert (out / "storyboard.json").is_file()


def test_automatic_qwen_cache_requires_exact_pinned_checkpoint():
    from echotales.pipeline.adaptation import automatic_cache_rejection
    from echotales.pipeline.storyboard.production import DIGEST, MODEL
    from echotales.pipeline.storyboard.prompts import BEHAVIOR_VERSION

    sample = board()
    sample.model_id = MODEL
    metadata = {
        "model": MODEL,
        "model_digest": DIGEST,
        "quantization": "Q4_K_M",
        "production_safe": True,
        "behavior_version": BEHAVIOR_VERSION,
    }
    assert automatic_cache_rejection(sample, metadata) is None
    changed = dict(metadata, model_digest="0" * 64)
    assert "checkpoint" in automatic_cache_rejection(sample, changed)


def test_factual_vision_expectations_are_source_scoped_and_do_not_send_story_text(tmp_path):
    from echotales.pipeline.adaptation import _vision_audit_items

    sample = board()
    sample.panels[0].withheld = False
    image = tmp_path / "actual.png"
    image.write_bytes(b"synthetic image")
    design = {"concepts": [{
        "panel_id": "p", "self_id": "alice",
        "grounded_traits": {
            "hair": {"value": "black hair", "source_fact_id": 17},
            "outfit": {"value": "deep green coat", "source_fact_id": 18},
        },
    }]}
    items = _vision_audit_items(sample, design, {"p": image})
    assert len(items) == 1
    assert items[0]["expectation"] == {
        "people": 1,
        "people_at_least": True,
        "lead": "foreground character visible; identity not checked",
        "hair_colour": "black hair",
        "outfit_colour": "deep green coat",
    }
    assert items[0]["evidence"]["hair_colour"]["source_fact_id"] == 17
    assert "Alice waits" not in json.dumps(items)


def test_resume_preserves_retry_dispatch_in_trace_and_panel_plan(tmp_path, monkeypatch):
    from echotales.pipeline import adaptation
    from echotales.pipeline.render import feedback

    render = adaptation._render
    dispatches = []

    def tracked(requests, backend):
        dispatches.extend(dict(request) for request in requests)
        return render(requests, backend)

    monkeypatch.setattr(adaptation, "_render", tracked)
    monkeypatch.setattr(
        feedback,
        "correction_decision",
        lambda *a, **k: {"action": "rerender", "reason": "unintentional_duplicate"},
    )
    first = adapt_board(board(), data_root=tmp_path, fmt="comic")
    out = Path(first["out_dir"])
    manifest = json.loads(Path(first["manifest"]).read_text())
    saved = manifest["panels"]["p"]
    assert len(dispatches) == 2
    assert saved["executed_request"]["prompt"] == dispatches[-1]["prompt"]
    assert saved["receipt"]["seed"] == saved["executed_request"]["seed"]
    assert saved["executed_request_digest"]
    first_attempt = json.loads((out / "attempts.jsonl").read_text().splitlines()[0])
    assert adaptation._retry_request_matches(first_attempt["request"], saved["executed_request"])
    assert adaptation._receipt_matches_request(saved["receipt"], saved["executed_request"])

    panel_plan_before = (out / "panel_plan.jsonl").read_text()
    dispatches.clear()
    resumed = adapt_board(board(), data_root=tmp_path, fmt="comic", resume=True)
    assert resumed["out_dir"] == first["out_dir"]
    assert dispatches == [], dispatches
    assert (out / "panel_plan.jsonl").read_text() == panel_plan_before
    panel_plan = json.loads(panel_plan_before)
    assert panel_plan["prompt"] == saved["executed_request"]["prompt"]
    assert panel_plan["seed"] == saved["executed_request"]["seed"]
    assert panel_plan["execution_digest"] == saved["executed_request_digest"]


def test_resume_requires_spatial_control_consumption_receipt():
    from echotales.pipeline.adaptation import _receipt_matches_request

    request = {"panel_id": "p", "output_path": "p.png", "prompt": "two actors",
               "seed": 12, "protected": {"visual": "two actors"}, "control_image_b64": "cG5n"}
    receipt = {"panel_id": "p", "output_path": "p.png", "prompt": "two actors", "seed": 12,
               "protected_coverage": {"visual": True},
               "renderer": {"backend": "zimage", "model_id": "synthetic"},
               "execution": {"prompt_characters": 10, "generation_seconds": 1.0},
               "conditioning": {"applied": True, "source": "controlnet"}}
    assert _receipt_matches_request(receipt, request)
    legacy = dict(receipt)
    legacy.pop("renderer")
    assert not _receipt_matches_request(legacy, request)
    receipt["conditioning"] = {"applied": False, "source": ""}
    assert not _receipt_matches_request(receipt, request)


def test_source_verification_rejects_unlinked_speech(tmp_path):
    import pytest
    from echotales.core.enums import BlockType, SpanType
    from echotales.core.models import Block, Chapter, Span
    from echotales.core.store import Store
    from echotales.pipeline.adaptation import verify_source
    from echotales.pipeline.storyboard.production import extractive_board

    store = Store(tmp_path / "source.db")
    store.add_novel("synthetic", "Synthetic", "synthetic.epub", "generic")
    store.add_chapter(
        Chapter(
            novel_id="synthetic",
            number=1,
            title="One",
            source_href="1",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text="Hello")],
        )
    )
    store.add_spans(
        [
            Span(
                id="span",
                novel_id="synthetic",
                chapter=1,
                block_index=0,
                start=0,
                end=5,
                span_type=SpanType.DIALOGUE,
                text="Hello",
            )
        ]
    )
    store.conn.commit()
    source_board, meta = extractive_board(store, "synthetic", 1)
    source_board.panels[0].source_blocks = []
    with pytest.raises(ValueError, match="block coverage"):
        verify_source(source_board, store, tmp_path, meta)
    store.close()


def test_source_verification_rejects_uncovered_narration(tmp_path):
    import pytest
    from echotales.core.enums import BlockType
    from echotales.core.models import Block, Chapter
    from echotales.core.store import Store
    from echotales.pipeline.adaptation import verify_source
    from echotales.pipeline.storyboard.production import extractive_board

    store = Store(tmp_path / "source.db")
    store.add_novel("synthetic", "Synthetic", "synthetic.epub", "generic")
    store.add_chapter(
        Chapter(
            novel_id="synthetic",
            number=1,
            title="One",
            source_href="1",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text="A kite flies.")],
        )
    )
    source_board, meta = extractive_board(store, "synthetic", 1)
    source_board.panels[0].source_blocks = []
    with pytest.raises(ValueError, match="source block coverage"):
        verify_source(source_board, store, tmp_path, meta)
    store.close()


@pytest.mark.parametrize(("quality", "case", "reason"), [
    ("high", "withheld", "identity_withheld"),
    ("high", "concealed", "face_may_be_concealed"),
    ("high", "rear", "face_may_be_concealed"),
    ("high", "text", "text_only"),
    ("high", "invented", "requires_known_visible_cast"),
    ("high", "unapproved", "no_approved_reference"),
    ("standard", "eligible", "anchor_requires_high_quality"),
    ("preview", "eligible", "anchor_requires_high_quality"),
])
def test_zimage_plan_cannot_expose_ineligible_face(tmp_path, monkeypatch, quality, case, reason):
    from echotales.pipeline.bible import design
    from echotales.pipeline.storyboard.schema import Shape

    sample = board()
    panel = sample.panels[0]
    panel.withheld = case == "withheld"
    panel.cast[0].invented = case == "invented"
    panel.shape = Shape.TEXT_ONLY if case == "text" else Shape.STANDARD
    panel.visual = {"concealed": "Alice has an obscured face", "rear": "Alice facing away"}.get(case, "Alice waits")
    ref = {"self_id": "alice", "persona_id": "body", "path": "approved.png", "sha256": "a" * 64,
           "asset_id": "approved", "source_type": "cast_portrait", "traits": {}}
    monkeypatch.setattr(design, "build_design_plan", lambda *a, **k: {
        "panels": {"p": {"face_anchors": [] if case == "unapproved" else [ref]}},
    })
    run = adapt_board(sample, data_root=tmp_path, quality=quality, backend="zimage", plan_only=True)
    anchor = json.loads(Path(run["manifest"]).read_text())["anchors"]["p"]
    assert not anchor.get("planned")
    assert anchor["reason"] == reason
    assert "approved.png" not in json.dumps(anchor)


def test_zimage_plan_uses_explicit_positions_and_actor_specific_expressions(tmp_path, monkeypatch):
    from echotales.pipeline.bible import design
    from echotales.pipeline.storyboard.schema import CastMember

    sample = board()
    panel = sample.panels[0]
    panel.withheld = False
    panel.visual = "Alice smiles. Alice on the right. Bob frowns. Bob on the left."
    panel.emotion = "Alice and Bob trade insults"
    panel.cast.append(CastMember(entity_id="bob", name="Bob", persona_id="bob-body"))
    refs = [{"self_id": name, "persona_id": name + "-body", "path": name + ".png", "sha256": name[0] * 64,
             "asset_id": name, "source_type": "cast_portrait", "traits": {"hair_color": hair}}
            for name, hair in [("alice", "black"), ("bob", "silver")]]
    monkeypatch.setattr(design, "build_design_plan", lambda *a, **k: {
        "panels": {"p": {"face_anchors": refs, "world_style": {"lighting": "warm candlelight"}}},
    })
    run = adapt_board(sample, data_root=tmp_path, quality="high", backend="zimage", plan_only=True)
    plan = json.loads(Path(run["manifest"]).read_text())["anchors"]["p"]
    assert plan["planned"]
    alice, bob = plan["actors"]
    assert (alice["position"], bob["position"]) == ("right", "left")
    assert all(term in alice["prompt"] for term in ("black", "smiles", "warm candlelight"))
    assert all(term in bob["prompt"] for term in ("silver", "frowns", "warm candlelight"))
    assert all(term not in alice["prompt"] for term in ("Bob", "silver", "frowns", "insults"))
    assert all(term not in bob["prompt"] for term in ("Alice", "black hair", "smiles", "insults"))


def test_resume_selects_numerically_latest_version(tmp_path):
    import shutil

    original = adapt_board(board(), data_root=tmp_path, plan_only=True)
    out = Path(original["out_dir"])
    shutil.copytree(out, out.parent / "v9")
    shutil.copytree(out, out.parent / "v10")
    resumed = adapt_board(board(), data_root=tmp_path, plan_only=True, resume=True)
    assert Path(resumed["out_dir"]).name == "v10"


@pytest.mark.parametrize("shot", ["wide", "medium"])
def test_zimage_anchor_reaches_renderer_and_receipt(tmp_path, monkeypatch, shot):
    import hashlib

    from echotales.pipeline import adaptation, review_gate
    from echotales.pipeline.bible import design
    from echotales.pipeline.render.engine import render_batch
    from echotales.pipeline.runtime import admission, model_lock

    sample = board()
    panel = sample.panels[0]
    panel.withheld = False
    panel.visual = "Alice walks beside a pond"
    panel.emotion = "calm"
    panel.camera_axis = ""
    from echotales.pipeline.storyboard.schema import Shot

    panel.shot = Shot(shot)
    path = tmp_path / "reference.png"
    path.write_bytes(b"synthetic reference")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    info = {
        "references": [str(path)],
        "reference_hashes": {str(path): digest},
        "provenance": [{"self_id": "alice", "asset_id": "asset"}],
        "face_anchors": [{
            "self_id": "alice", "persona_id": "alice-body", "asset_id": "asset",
            "path": str(path), "sha256": digest, "source_type": "cast_portrait",
            "traits": {"hair_color": "black", "age_band": "adult"},
        }],
        "design_clauses": {},
        "rejected": [],
        "world_style": {"lead": "synthetic ink style", "lighting": "warm lantern light"},
    }
    monkeypatch.setattr(
        design, "build_design_plan", lambda *a, **k: {"panels": {"p": info}, "concepts": []}
    )
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source")
    monkeypatch.setattr(review_gate, "staleness_reason", lambda *a: None)
    monkeypatch.setattr(review_gate, "unlocked_reason", lambda *a: None)
    monkeypatch.setattr(model_lock, "require_model_lock", lambda *a: None)
    monkeypatch.setattr(
        admission, "verify_models", lambda: {"models": {"z-image-turbo": {"ok": True}}}
    )
    monkeypatch.setattr(adaptation, "_zimage_token_counter", lambda *a: lambda text: len(text.split()))
    requests_seen = []

    def render(requests, backend):
        requests_seen.extend(requests)
        fake = [{k: v for k, v in row.items() if k != "face_anchors"} for row in requests]
        receipts = render_batch(fake, backend="stub")
        for receipt in receipts:
            from echotales.pipeline.render.engine import renderer_spec
            receipt["renderer"] = renderer_spec(backend)
            receipt["conditioning"] = {
                "applied": True, "source": "anchor_face", "anchor": "applied",
                "references": [{"path": str(path), "sha256": digest}],
                "face_anchors": [{
                    "index": 0, "self_id": "alice", "persona_id": "alice-body",
                    "asset_id": "asset", "sha256": digest,
                    "prompt_digest": hashlib.sha256(requests[0]["face_anchors"][0]["prompt"].encode()).hexdigest(),
                    "box": [32, 32, 64, 64], "reason": "refined", "status": "applied",
                    "seed": (requests[0]["seed"] + 500) % 2**32,
                }],
            }
        return receipts, None

    monkeypatch.setattr(adaptation, "_render", render)
    monkeypatch.setattr(adaptation, "_run_factual_visual_audit", lambda _items: {"status": "skipped", "reason": "synthetic test"})
    embedded = []

    def embed(paths):
        embedded.extend(paths)
        return (
            [
                {
                    "model": "synthetic",
                    "revision": "test",
                    "image_sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest(),
                    "vector": [1.0, 0.0],
                }
                for p in paths
            ],
            {"peak_mib": 123},
            None,
        )

    monkeypatch.setattr(adaptation, "_embed", embed)
    result = adapt_board(
        sample,
        data_root=tmp_path,
        quality="high",
        backend="zimage",
        fmt="comic",
        store=object(),
        source_metadata={"model": ""},
        corrections_path=tmp_path / "reviews.jsonl",
    )
    face = requests_seen[0]["face_anchors"][0]
    assert face["path"] == str(path)
    assert face["prompt"].startswith("synthetic ink style")
    assert "close-up" in face["prompt"] and "black" in face["prompt"]
    # The feeling word is spelled out as a visible face: a bare "calm" gave every person one look.
    assert "soft unhurried gaze" in face["prompt"] and "warm lantern light" in face["prompt"]
    assert "pond" not in face["prompt"]
    assert requests_seen[0]["references"] == []
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert manifest["anchors"]["p"]["actors"][0]["sha256"] == digest
    assert manifest["embedding_status"] == "available_unverified"
    assert manifest["embedding_gpu_sessions"][0]["peak_mib"] == 123
    assert len(embedded) == 1
    adapt_board(
        sample,
        data_root=tmp_path,
        quality="high",
        backend="zimage",
        fmt="comic",
        store=object(),
        source_metadata={"model": ""},
        resume=True,
        corrections_path=tmp_path / "reviews.jsonl",
    )
    assert len(embedded) == len(requests_seen) == 1
    if shot == "wide":
        # A syntactically valid replacement box did not come from the worker.
        manifest_path = Path(result["manifest"])
        damaged = json.loads(manifest_path.read_text())
        damaged["panels"]["p"]["receipt"]["conditioning"]["face_anchors"][0]["box"] = [34, 34, 64, 64]
        manifest_path.write_text(json.dumps(damaged))
        adapt_board(
            sample, data_root=tmp_path, quality="high", backend="zimage", fmt="comic",
            store=object(), source_metadata={"model": ""}, resume=True,
            corrections_path=tmp_path / "reviews.jsonl",
        )
        assert len(requests_seen) == 2
        assert requests_seen[0]["seed"] == requests_seen[1]["seed"]
        assert requests_seen[0]["face_anchors"] == requests_seen[1]["face_anchors"]

    if shot == "medium":
        from echotales.pipeline.render import feedback

        def stale_retry_seed(requests, backend):
            receipts, measurements = render(requests, backend)
            if requests[0]["seed"] != requests_seen[0]["seed"]:
                receipts[0]["conditioning"]["face_anchors"][0]["seed"] = (
                    requests_seen[0]["seed"] + 500
                ) % 2**32
            return receipts, measurements

        with monkeypatch.context() as patch:
            patch.setattr(adaptation, "_render", stale_retry_seed)
            patch.setattr(feedback, "correction_decision", lambda *a, **k: {
                "action": "rerender", "reason": "unintentional_duplicate",
            })
            with pytest.raises(RuntimeError, match="renderer retry receipt mismatch"):
                adapt_board(
                    sample, data_root=tmp_path, quality="high", backend="zimage", fmt="comic",
                    store=object(), source_metadata={"model": ""},
                    corrections_path=tmp_path / "reviews.jsonl",
                )

    monkeypatch.setattr(
        adaptation,
        "_embed",
        lambda paths: ([], None, "CLIP config is not available in the local cache"),
    )
    missing = adapt_board(
        sample,
        data_root=tmp_path,
        quality="high",
        backend="zimage",
        fmt="comic",
        store=object(),
        source_metadata={"model": ""},
        corrections_path=tmp_path / "reviews.jsonl",
    )
    missing_manifest = json.loads(Path(missing["manifest"]).read_text())
    assert missing_manifest["embedding_status"] == "unverified_missing_weights"

    def fail_resource(paths):
        raise RuntimeError("insufficient CUDA memory")

    monkeypatch.setattr(adaptation, "_embed", fail_resource)
    with pytest.raises(RuntimeError, match="insufficient CUDA memory"):
        adapt_board(
            sample,
            data_root=tmp_path,
            quality="high",
            backend="zimage",
            fmt="comic",
            store=object(),
            source_metadata={"model": ""},
            corrections_path=tmp_path / "reviews.jsonl",
        )


def test_high_klein_scoped_sheets_flow_and_resume(tmp_path, monkeypatch):
    import hashlib

    from echotales.core.enums import OBSERVER_READER, BlockType, TargetKind
    from echotales.core.interval import FuzzyInterval
    from echotales.core.models import (
        Attribute,
        Block,
        Chapter,
        DiscoursePosition,
        Persona,
        Self,
        SelfPersonaBinding,
    )
    from echotales.core.store import Store
    from echotales.pipeline import adaptation, review_gate
    from echotales.pipeline.bible.references import load_manifests
    from echotales.pipeline.render.engine import render_batch
    from echotales.pipeline.runtime import admission, model_lock
    from echotales.pipeline.storyboard.schema import CastMember

    store = Store(tmp_path / "sheets.db")
    store.add_novel("synthetic", "Synthetic", "", "")
    store.add_chapter(
        Chapter(
            novel_id="synthetic",
            number=1,
            title="",
            source_href="",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text="She holds a kite.")],
        )
    )
    pos = DiscoursePosition(chapter=1, offset=0)
    interval = FuzzyInterval(from_lb=1, from_ub=1, to_lb=2, to_ub=2)
    store.add_self(
        Self(id="alice", novel_id="synthetic", canonical_label="Alice", first_attested_pos=pos)
    )
    store.add_persona(
        Persona(id="persona", novel_id="synthetic", body_label="Alice", first_attested_pos=pos)
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="alice",
            persona_id="persona",
            interval=interval,
            learned_at_pos=pos,
            observer_id=OBSERVER_READER,
        )
    )
    store.add_attribute(
        "synthetic",
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id="persona",
            key="hair_color",
            value="black",
            interval=interval,
            learned_at_pos=pos,
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_attribute(
        "synthetic",
        Attribute(
            target_kind=TargetKind.PERSONA, target_id="persona", key="visual_presentation",
            value="feminine", interval=interval, learned_at_pos=pos,
            observer_id=OBSERVER_READER, evidence="She holds a kite.",
        ),
    )
    sample = board()
    sample.panels[0].withheld = False
    sample.panels[0].cast = [CastMember(entity_id="alice", persona_id="persona", name="Alice")]
    sample.panels.append(
        sample.panels[0].model_copy(deep=True, update={"panel_id": "p2", "visual": "A kite flies"})
    )
    monkeypatch.setattr(adaptation, "verify_source", lambda *a: "source")
    monkeypatch.setattr(review_gate, "staleness_reason", lambda *a: None)
    monkeypatch.setattr(review_gate, "unlocked_reason", lambda *a: None)
    monkeypatch.setattr(model_lock, "require_model_lock", lambda *a: None)
    monkeypatch.setattr(
        admission, "verify_models", lambda: {"models": {"flux2-klein-4b-q4km": {"ok": True}}}
    )
    calls = []

    def fake_render(requests, backend):
        calls.extend(requests)
        rows = [dict(row, references=[], anchor=False) for row in requests]
        receipts = render_batch(rows, backend="stub")
        for request, receipt in zip(requests, receipts, strict=True):
            from echotales.pipeline.render.engine import renderer_spec
            receipt["renderer"] = renderer_spec(backend)
            receipt["conditioning"]["references"] = [
                {"path": p, "sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest()}
                for p in request["references"]
            ]
            receipt["conditioning"]["applied"] = bool(request["references"])
            assert request.get("anchor", False) is False  # Face anchors belong to Z-Image only.
        return receipts, {"peak_mib": 321}

    def fake_embed(paths):
        return (
            [
                {
                    "model": "test",
                    "revision": "test",
                    "image_sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest(),
                    "vector": [1.0],
                }
                for p in paths
            ],
            {"peak_mib": 123},
            None,
        )

    monkeypatch.setattr(adaptation, "_render", fake_render)
    monkeypatch.setattr(adaptation, "_embed", fake_embed)
    monkeypatch.setattr(adaptation, "_run_factual_visual_audit", lambda _items: {"status": "skipped", "reason": "synthetic test"})
    args = dict(
        data_root=tmp_path,
        quality="high",
        backend="klein",
        fmt="comic",
        store=store,
        source_metadata={"model": ""},
        corrections_path=tmp_path / "reviews.jsonl",
    )
    result = adapt_board(sample, **args)
    manifest = json.loads(Path(result["manifest"]).read_text())
    sheet = manifest["design_sheets"][0]
    assert not sheet["reused"] and manifest["design_sheet_gpu_sessions"][0]["peak_mib"] == 321
    assert not json.loads(Path(sheet["manifest_path"]).read_text()).get("approved", False)
    assert any(sheet["image_path"] in row["references"] for row in calls)
    assert load_manifests(tmp_path / "novels" / "synthetic") == []
    old_sheet_calls = sum(row["panel_id"].startswith("sheet_") for row in calls)
    resumed = adapt_board(sample, resume=True, **args)
    assert json.loads(Path(resumed["manifest"]).read_text())["design_sheets"][0]["reused"]
    assert sum(row["panel_id"].startswith("sheet_") for row in calls) == old_sheet_calls
    store.close()


def test_end_to_end_protected_clause_rejection_and_dispatch_digest_match(tmp_path, monkeypatch):
    import pytest
    from echotales.pipeline import adaptation
    from echotales.pipeline.render.engine import render_batch

    row = {
        "panel_id": "synthetic:1:0",
        "prompt": "A lantern on a pier",
        "protected": {"object": "silver lantern"},
        "output_path": str(tmp_path / "rejected.png"),
        "seed": 7,
        "width": 64,
        "height": 64,
        "references": [],
    }
    with pytest.raises(ValueError, match="protected prompt clauses missing: \\['object'\\]"):
        render_batch([row], backend="stub")
    assert not (tmp_path / "rejected.png").exists()

    dispatched = []
    real_render = adaptation._render

    def recording_render(requests, backend):
        dispatched.extend(dict(req) for req in requests)
        return real_render(requests, backend)

    monkeypatch.setattr(adaptation, "_render", recording_render)
    result = adapt_board(board(), data_root=tmp_path, fmt="comic")
    out = Path(result["out_dir"])
    manifest = json.loads(Path(result["manifest"]).read_text())
    panel_plan = json.loads((out / "panel_plan.jsonl").read_text().splitlines()[0])
    saved = manifest["panels"]["p"]
    assert len(dispatched) == 1
    assert dispatched[0]["prompt"] == saved["receipt"]["prompt"] == panel_plan["prompt"]
    assert panel_plan["execution_digest"] == saved["executed_request_digest"]
    assert saved["receipt"]["protected_coverage"] == {
        k: True for k in saved["executed_request"]["protected"]
    }


def test_render_dependency_tracks_verified_model_manifest(tmp_path):
    from echotales.pipeline.adaptation import _render_dependency_digest

    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"files": [{"path": "model", "sha256": "a"}]}))
    first = _render_dependency_digest("klein", {"root": str(tmp_path)})
    manifest.write_text(json.dumps({"files": [{"path": "model", "sha256": "b"}]}))
    assert _render_dependency_digest("klein", {"root": str(tmp_path)}) != first


def test_cross_version_resume_rejects_incomplete_receipt(tmp_path, monkeypatch):
    from echotales.pipeline import adaptation

    first = adapt_board(board(), data_root=tmp_path, fmt="comic")
    path = Path(first["manifest"])
    manifest = json.loads(path.read_text())
    manifest["digest"] = "force-new-version"
    for panel in manifest["panels"].values():
        panel["receipt"].pop("execution", None)
    path.write_text(json.dumps(manifest))
    calls = []
    original = adaptation._render

    def render(requests, backend):
        calls.extend(requests)
        return original(requests, backend)

    monkeypatch.setattr(adaptation, "_render", render)
    adapt_board(board(), data_root=tmp_path, fmt="comic", resume=True)
    assert calls


@pytest.mark.parametrize("damage", ["backend", "execution"])
def test_fresh_render_rejects_wrong_renderer_or_missing_execution(tmp_path, monkeypatch, damage):
    from echotales.pipeline import adaptation

    original = adaptation._render

    def render(requests, backend):
        receipts, measurements = original(requests, backend)
        for receipt in receipts:
            if damage == "backend":
                receipt["renderer"]["backend"] = "other"
            else:
                receipt.pop("execution")
        return receipts, measurements

    monkeypatch.setattr(adaptation, "_render", render)
    with pytest.raises(RuntimeError, match="renderer receipt mismatch"):
        adapt_board(board(), data_root=tmp_path, fmt="comic")
