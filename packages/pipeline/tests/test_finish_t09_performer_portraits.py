"""Exercise performer references with synthetic pixels, detector boxes and CCIP scores."""

import base64
import hashlib
import io
import json
import re
from pathlib import Path

import numpy as np
import pytest
from echotales.pipeline import adaptation, workers_zimage
from echotales.pipeline.bible import design, design_sheets
from echotales.pipeline.pages import face_eval
from echotales.pipeline.render import anchor, continuity, performer_portraits
from echotales.pipeline.render.engine import render_batch, renderer_spec
from echotales.pipeline.render.performer_slots import PerformerSlot
from echotales.pipeline.storyboard.schema import Segment, Shape, Storyboard
from echotales.pipeline.workers_contract import ImageWorkerResponse
from PIL import Image
from test_adaptation_integration import board as named_board
from test_finish_16_induction import add_chapter
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render
from test_finish_17_face_mapping import LEFT, RIGHT, face_input
from test_finish_r03_performer_slots import GENDER_AGE, PLAIN, ROLE, panel
from test_finish_r03_performer_slots import story_store as story_store


@pytest.fixture
def synthetic(monkeypatch, capture_requests):
    worker_calls = {}

    class Worker:
        def generate_many(self, requests):
            responses = []
            for request in requests:
                worker_calls[request.seed] = request
                rgb = tuple(hashlib.sha256(str(request.seed).encode()).digest()[:3])
                image = io.BytesIO()
                Image.new("RGB", (request.width, request.height), rgb).save(image, format="PNG")
                responses.append(ImageWorkerResponse(
                    image_b64=base64.b64encode(image.getvalue()).decode(),
                    seed=request.seed, duration_s=0.0,
                    face_anchors=[
                        dict(anchor.face_receipt_identity(a), box=None, status="skipped",
                             reason="uncertain_face_mapping", seed=None)
                        for a in request.face_anchors
                    ],
                ))
            return responses

    def dispatch(requests, backend):
        capture_requests.extend(requests)
        receipts = render_batch(requests, backend=backend if backend == "zimage" else "stub")
        for receipt in receipts:
            receipt["renderer"] = renderer_spec(backend)
        return receipts, None

    def embed(crop, embedder="ccip", *, device="cpu", local_only=False):
        assert (embedder, device, local_only) == ("ccip", "cpu", True)
        return np.array(crop.getpixel((0, 0)))

    def similarity(a, b, embedder="ccip", *, local_only=False):
        assert embedder == "ccip" and local_only
        return 0.999 if np.array_equal(a, b) else 0.1

    monkeypatch.setattr(workers_zimage, "LocalZImageWorker", Worker)
    monkeypatch.setattr(adaptation, "_render", dispatch)
    monkeypatch.setattr(adaptation, "_embed", lambda _: ([], None, "synthetic"))
    monkeypatch.setattr(anchor, "detect_panel_boxes", lambda _: {"faces": [], "persons": []})
    monkeypatch.setattr(anchor, "safe_detect_faces", lambda _: [(128, 128, 384, 384)])
    monkeypatch.setattr(face_eval, "embed_face", embed)
    monkeypatch.setattr(face_eval, "pair_similarity", similarity)
    return worker_calls


def make_story(store, blocks, panels=None):
    add_chapter(store, 1, *blocks)
    store.set_style_override("invented", "Crisp graphite linework", approved_by="Editor")
    return Storyboard(
        novel_id="invented", chapter=1,
        panels=panels if panels is not None else [panel(f"p{i}", i, block) for i, block in enumerate(blocks)],
        segments=[Segment(segment_id="s", chapter=1, block_from=0, block_to=len(blocks) - 1,
                          layer="present", place="gate")],
    )


def run(tmp_path, store, board, **kwargs):
    options = {"backend": "zimage", "quality": "high", **kwargs}
    result = render(tmp_path, board, store=store, **options)
    return json.loads(Path(result["manifest"]).read_text())


def split_requests(captured, board):
    ids = {p.panel_id for p in board.panels}
    return [r for r in captured if r["panel_id"] not in ids], {
        r["panel_id"]: r for r in captured if r["panel_id"] in ids
    }


def test_four_identical_cues_dispatch_four_distinct_portrait_anchors(
    tmp_path, story_store, capture_requests, synthetic,
):
    sample = make_story(story_store, ["“I am young and wounded!”"] * 4)
    manifest = run(tmp_path, story_store, sample)
    portraits, panels = split_requests(capture_requests, sample)

    assert len(portraits) == 4
    assert capture_requests[:4] == portraits
    assert len({p["seed"] for p in portraits}) == 4
    # Identical text cues still need unlike faces: v13's four portraits shared one face when only the seed differed.
    assert len({p["prompt"] for p in portraits}) == 4
    assert {"young", "wounded"} <= set(re.findall(r"\w+", portraits[0]["prompt"]))
    assert all(p["width"] == p["height"] == 512 and not p.get("negative_prompt") for p in portraits)
    assert all(p["prompt"].startswith("Crisp graphite linework") for p in portraits)
    actors = [r["face_anchors"][0] for r in panels.values()]
    assert len({a["persona_id"] for a in actors}) == 4
    assert {a["path"] for a in actors} == {p["output_path"] for p in portraits}
    assert {a["source_type"] for a in actors} == {"performer_portrait"}
    assert all(a["index"] == 0 and a["self_id"] == ROLE and a["persona_id"].startswith("performer:")
               and not a.get("approved") for a in actors)
    assert {row["identity"]["source_span_id"] for row in manifest["performer_portraits"].values()} == {
        p.letters[0].source_span_id for p in sample.panels
    }
    assert all(p.cast[0].persona_id is None and p.letters[0].speaker_id == ROLE for p in sample.panels)
    saved = Path(portraits[0]["output_path"]).parent.parent / "storyboard.json"
    assert all(p.cast[0].persona_id is None and p.letters[0].speaker_id == ROLE
               for p in Storyboard.model_validate_json(saved.read_text()).panels)


def test_repeated_span_reuses_exact_bytes_and_panel_order_does_not_seed_portrait(
    tmp_path, story_store, capture_requests, synthetic,
):
    repeated = panel("again", 1, PLAIN[1])
    sample = make_story(story_store, list(PLAIN.values()), [
        panel("one", 0, PLAIN[0]), panel("two", 1, PLAIN[1]), repeated, panel("three", 2, PLAIN[2]),
    ])
    run(tmp_path, story_store, sample)
    portraits, panels = split_requests(capture_requests, sample)
    assert len(portraits) == 3
    a, b = panels["two"], panels["again"]
    assert a["seed"] != b["seed"]
    assert a["face_anchors"] == b["face_anchors"]
    ref_bytes = synthetic[a["seed"]].face_anchors[0]["image_b64"]
    assert ref_bytes == synthetic[b["seed"]].face_anchors[0]["image_b64"]
    assert base64.b64decode(ref_bytes) == Path(a["face_anchors"][0]["path"]).read_bytes()
    assert not (set(re.findall(r"\w+", portraits[0]["prompt"].lower())) & set(GENDER_AGE))
    before = {r["panel_id"]: r["seed"] for r in portraits}

    capture_requests.clear()
    sample.panels = [sample.panels[i] for i in (3, 2, 1, 0)]
    run(tmp_path, story_store, sample)
    after, _ = split_requests(capture_requests, sample)
    assert {r["panel_id"]: r["seed"] for r in after} == before


def test_only_visible_individual_speech_gets_a_portrait(tmp_path, story_store, capture_requests, synthetic, monkeypatch):
    blocks = ["The picket line shouted in unison, “Open!”", *PLAIN.values(), "“Again!”"]
    sample = make_story(story_store, blocks)
    sample.panels[1].withheld = True
    sample.panels[2].shape = Shape.TEXT_ONLY
    sample.panels[3].camera_axis = "rear view"
    sample.panels[5].visual = "A speaker talks off-camera"
    original = continuity.plan_continuity

    def project(board, path):
        plan = original(board, path)
        plan["panels"]["p4"]["visible_cast"] = []
        return plan

    monkeypatch.setattr(continuity, "plan_continuity", project)
    visible = panel("visible", 1, blocks[1])
    visible.letters[0].source_span_id += "-another"
    sample.panels.append(visible)
    run(tmp_path, story_store, sample)
    portraits, panels = split_requests(capture_requests, sample)
    assert len(portraits) == 1
    assert "p2" not in panels
    assert {pid for pid, row in panels.items() if row.get("face_anchors")} == {"visible"}


@pytest.mark.parametrize("case", ["dominant", "equal", "overlap", "two_owners", "named"])
def test_only_a_clear_foreground_face_gets_a_crowd_portrait(monkeypatch, case):
    actor = dict(face_input(0, None, ROLE), source_type="performer_portrait")
    big = (38, 30, 98, 90)
    faces = [RIGHT, big, (205, 35, 227, 58)]
    people = [(130, 20, 195, 180), (20, 20, 112, 180), (197, 20, 237, 180)]
    if case == "equal":
        faces[1] = LEFT
    if case == "overlap":
        faces[0] = (110, 40, 140, 70)
        people[0] = (108, 20, 195, 180)
    if case == "two_owners":
        people[0] = (35, 20, 195, 180)
    if case == "named":
        actor.update(self_id="alice", source_type="cast_portrait")
    monkeypatch.setattr(anchor, "detect_panel_boxes", lambda _: {"faces": faces, "persons": people})
    calls = []
    _, (receipt,) = anchor.refine_panel_faces(
        Image.new("RGB", (240, 200)), [actor],
        lambda crop, who, seed: calls.append((who["self_id"], seed)) or crop, seed=77,
    )
    if case == "dominant":
        assert calls == [(ROLE, 577)]
        assert receipt["box"] == list(big) and receipt["status"] == "applied"
    else:
        assert not calls
        assert receipt["reason"] == "uncertain_face_mapping"


def test_mixed_cast_preserves_named_reference_and_index(tmp_path, story_store, capture_requests, synthetic, monkeypatch):
    sample = make_story(story_store, [PLAIN[0]])
    lead = named_board().panels[0].cast[0].model_copy(update={"persona_id": "alice-body"})
    sample.panels[0].cast.append(lead)
    lead_ref = tmp_path / "alice.png"
    lead_ref.write_bytes(b"exact scoped Alice reference")
    ref = {
        "self_id": "alice", "persona_id": "alice-body", "asset_id": "alice-pick", "source_type": "cast_portrait",
        "path": str(lead_ref), "sha256": hashlib.sha256(lead_ref.read_bytes()).hexdigest(),
        "traits": {"hair_color": "black"},
    }
    original = design.build_design_plan

    def design_with_lead(*args, **kwargs):
        result = original(*args, **kwargs)
        result["panels"]["p0"]["face_anchors"].append(ref)
        return result

    monkeypatch.setattr(design, "build_design_plan", design_with_lead)
    run(tmp_path, story_store, sample)
    _, panels = split_requests(capture_requests, sample)
    anon, named = panels["p0"]["face_anchors"]
    assert anon["self_id"] == ROLE and anon["index"] == 0 and anon["source_type"] == "performer_portrait"
    assert named["index"] == 1
    assert all(named[key] == value for key, value in ref.items() if key != "traits")
    assert "black" in named["prompt"]
    assert base64.b64decode(synthetic[panels["p0"]["seed"]].face_anchors[1]["image_b64"]) == lead_ref.read_bytes()


def test_ccip_lookalike_gets_one_reseed_then_unresolved(tmp_path, story_store, capture_requests, synthetic, monkeypatch):
    sample = make_story(story_store, [PLAIN[0], PLAIN[1]])
    embeddings = iter([np.array([1., 0.]), np.array([1., .0001]), np.array([1., -.0001])])
    monkeypatch.setattr(face_eval, "embed_face", lambda *a, **k: next(embeddings))
    monkeypatch.setattr(face_eval, "pair_similarity", lambda a, b, embedder, **k: float(a @ b))
    manifest = run(tmp_path, story_store, sample)
    portraits, panels = split_requests(capture_requests, sample)

    assert len(portraits) == len({p["seed"] for p in portraits}) == 3
    assert sum(bool(row.get("face_anchors")) for row in panels.values()) == 1
    unresolved, = [r for r in manifest["performer_portraits"].values() if r["status"] == "unresolved"]
    assert unresolved["reason"] == "portrait_lookalike"
    assert [row["reason"] for row in unresolved["attempts"]] == ["portrait_lookalike"] * 2
    assert {row["seed"] for row in unresolved["attempts"]} < {p["seed"] for p in portraits}


@pytest.mark.parametrize(("faces", "reason"), [
    ([], "portrait_face_count"), ([LEFT, RIGHT], "portrait_face_count"), (None, "face_detector_unavailable"),
])
def test_portrait_face_detection_fails_open_to_prompt(
    tmp_path, story_store, capture_requests, synthetic, monkeypatch, faces, reason,
):
    sample = make_story(story_store, [PLAIN[0]])
    monkeypatch.setattr(anchor, "safe_detect_faces", lambda _: faces)
    manifest = run(tmp_path, story_store, sample)
    _, panels = split_requests(capture_requests, sample)
    row, = manifest["performer_portraits"].values()
    assert row["status"] == "unresolved" and row["reason"] == reason
    assert not panels["p0"].get("face_anchors")


def test_portrait_cache_reuses_valid_entry_and_invalidates_all_bound_fields(
    tmp_path, story_store, capture_requests, synthetic,
):
    sample = make_story(story_store, [PLAIN[0]])
    run(tmp_path, story_store, sample)
    (portrait,), _ = split_requests(capture_requests, sample)
    path = Path(portrait["output_path"])
    record_path = path.with_suffix(".json")

    capture_requests.clear()
    run(tmp_path, story_store, sample, resume=True)
    assert not capture_requests

    for field in ("identity", "prompt", "seed", "rendering_dependency", "sha256", "receipt", "image"):
        record = json.loads(record_path.read_text())
        if field == "image":
            path.write_bytes(b"changed portrait")
        else:
            record[field] = None
            record_path.write_text(json.dumps(record))
        capture_requests.clear()
        run(tmp_path, story_store, sample, resume=True)
        regenerated, _ = split_requests(capture_requests, sample)
        assert regenerated == [portrait], field


@pytest.mark.parametrize(("quality", "backend", "plan_only"), [
    ("high", "zimage", True), ("preview", "zimage", False), ("standard", "zimage", False),
    ("high", "klein", False), ("high", "stub", False),
])
def test_portrait_generation_is_high_zimage_execution_only(
    tmp_path, story_store, capture_requests, synthetic, monkeypatch, quality, backend, plan_only,
):
    monkeypatch.setattr(design_sheets, "generate_design_sheets", lambda *a, **k: {"sheets": [], "measurements": None})
    sample = make_story(story_store, [PLAIN[0]])
    manifest = run(tmp_path, story_store, sample, quality=quality, backend=backend, plan_only=plan_only)
    portraits, panels = split_requests(capture_requests, sample)
    assert not portraits and "performer_portraits" not in manifest
    assert not list(tmp_path.rglob("performer_portraits"))
    if plan_only:
        assert not panels


@pytest.mark.parametrize("age,drawn", [
    ("middle-aged man", "middle-aged man, lined face"),
    ("old woman", "elderly woman, deeply wrinkled face"),
    ("elderly woman", "elderly woman, deeply wrinkled face"),
    ("older man", "elderly man, deeply wrinkled face"),
    ("young man", "young man, smooth youthful face"),
    ("about fifty", "about fifty"),
    ("old, aged woman", "elderly, aged woman, deeply wrinkled face"),
    ("older", "elderly, deeply wrinkled face, grey hair"),
    ("young", "young, smooth youthful face"),
    ("middle-aged", "middle-aged, lined face"),
])
def test_an_age_with_a_sex_noun_is_still_drawn_as_that_age(age, drawn):
    slot = PerformerSlot("", "cast", "", 0, "", age, "red hair")
    prompt = performer_portraits.portrait_prompt("Ink", slot, token_counter=len, limit=10_000)
    assert prompt == f"Ink, close-up portrait, one centered face, {drawn}, red hair"


def test_a_new_face_may_not_look_like_an_approved_one(tmp_path, synthetic, caplog):
    def draw(out, **kwargs):
        rows, _ = performer_portraits.generate_performer_portraits(
            {("invented", 0, "cast", "odo"): "a face"}, out=out, rendering_dependency="d",
            render=adaptation._render, receipt_matches=adaptation._receipt_matches_request, **kwargs)
        (row,) = rows.values()
        return row

    approved = draw(tmp_path / "earlier")
    row = draw(tmp_path / "later", known=[tmp_path / "gone.png", approved["path"]])
    assert [a["reason"] for a in row["attempts"]] == ["portrait_lookalike", None]
    assert row["sha256"] != approved["sha256"]
    assert "gone.png" in caplog.text


def test_with_a_limit_a_twice_refused_lookalike_still_gets_its_own_face(tmp_path, synthetic, monkeypatch):
    monkeypatch.setattr(performer_portraits, "_screen", lambda pixels, accepted, alike=None: ("e", "portrait_lookalike"))
    for alike, status in ((None, "unresolved"), (.95, "ready")):
        rows, _ = performer_portraits.generate_performer_portraits(
            {("invented", 0, "cast", "odo"): "a face"}, out=tmp_path / str(alike), rendering_dependency="d", alike=alike,
            render=adaptation._render, receipt_matches=adaptation._receipt_matches_request)
        (row,) = rows.values()
        assert row["status"] == status and len(row["attempts"]) == 2
