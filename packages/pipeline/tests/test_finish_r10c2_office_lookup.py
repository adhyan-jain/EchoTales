"""Only a disclosed, reviewed faction office can qualify an anonymous cast label."""

import hashlib
import json
from pathlib import Path

from echotales.core.enums import OBSERVER_READER
from echotales.core.interval import Certainty, FuzzyInterval
from echotales.core.models import (
    DiscoursePosition,
    Office,
    OfficeOccupancy,
    Persona,
    SelfPersonaBinding,
)
from echotales.core.visual_memory import FactProvenance, VisualAssetKind, VisualAssetRecord
from echotales.pipeline import paths
from echotales.pipeline.resolve.office_promotion import promote_offices
from echotales.pipeline.storyboard.schema import CastMember
from PIL import Image
from test_finish_16_prompt import capture_requests as capture_requests
from test_finish_16_prompt import render
from test_finish_r10a_group_evidence import _board
from test_finish_r10b_office_proposals import NOVEL, _chapter
from test_finish_r10b_office_proposals import store as store

REED_TENURE = "Mira, an elder of Reed Guild, opened a window."
FLINT_TENURE = "Oren, an elder of Flint Abbey, closed a book."


def _scene_board(chapter, *scenes):
    board = _board(*scenes)
    board.chapter = chapter
    for segment in board.segments:
        segment.chapter = chapter
    return board


def _promote(tmp_path, store, *factions):
    records = {
        "reed": ("Reed Guild", "Mira", REED_TENURE),
        "flint": ("Flint Abbey", "Oren", FLINT_TENURE),
    }
    path = tmp_path / "offices.jsonl"
    rows = []
    for key in factions:
        org, holder, quote = records[key]
        rows.append(
            json.dumps(
                {
                    "title": "elders",
                    "org": org,
                    "holder": holder,
                    "evidence_quote": quote,
                    "id": key,
                    "status": "human_independent",
                    "valid_from": 1,
                }
            )
        )
    path.write_text("\n".join(rows), encoding="utf-8")
    promote_offices(store, NOVEL, path)


def test_new_promotion_invalidates_resume_without_adding_a_holder(
    tmp_path,
    store,
    capture_requests,
):
    _chapter(store, REED_TENURE, FLINT_TENURE, "The Reed Guild elders gathered.")
    store.set_style_override(NOVEL, "Engraved linework", approved_by="Editor")
    office = Office(
        id="reed-elders",
        novel_id=NOVEL,
        name="elders",
        name_norm="elders",
        faction_id="reed",
        single_holder=False,
    )
    store.add_office(office)
    store.add_office_occupancy(
        OfficeOccupancy(
            id="unreviewed",
            novel_id=NOVEL,
            office_id=office.id,
            holder_self_id="oren",
            valid_from=1,
            evidence="An unreviewed tenure.",
        )
    )
    _promote(tmp_path, store, "flint")
    board = _scene_board(5, (2, 2, "elders"))
    first = render(tmp_path, board, backend="zimage", store=store, resume=True)
    (before,) = capture_requests
    assert before["protected"]["cast"] == "present characters: elders"

    _promote(tmp_path, store, "reed")
    capture_requests.clear()
    second = render(tmp_path, board, backend="zimage", store=store, resume=True)
    assert (
        json.loads(Path(first["manifest"]).read_text())["digest"]
        != json.loads(Path(second["manifest"]).read_text())["digest"]
    )
    (after,) = capture_requests
    assert after["protected"]["cast"] == "present characters: the Reed Guild elders"
    assert "the Reed Guild elders" in after["prompt"]
    for name in ("Mira", "Oren", "Flint Abbey"):
        assert name not in after["prompt"]
    assert not after["references"] and not after.get("face_anchors")
    assert [member.name for member in board.panels[0].cast] == ["elders"]


def test_group_labels_require_one_resolved_owner_and_a_disclosed_tenure(
    tmp_path,
    store,
    capture_requests,
):
    reed = ("The gates of Reed Guild opened.", "The guild’s elders waited.")
    flint = ("A bell rang at Flint Abbey.", "The abbey’s elders waited.")
    _chapter(store, *reed, number=3)
    _chapter(
        store,
        REED_TENURE,
        FLINT_TENURE,
        *reed,
        *flint,
        "The guild’s elders waited.",
        "The gates of Reed Guild and Pine Guild opened. The guild’s elders waited.",
        "The Reed Guild elders greeted the Flint Abbey elders.",
        "If the elders of Reed Guild arrived, the gates would open.",
    )
    store.set_style_override(NOVEL, "Engraved linework", approved_by="Editor")
    _promote(tmp_path, store, "reed", "flint")

    render(tmp_path, _scene_board(3, (0, 1, "guild elders")), backend="zimage", store=store)
    (early,) = capture_requests
    assert early["protected"]["cast"] == "present characters: guild elders"

    capture_requests.clear()
    board = _scene_board(
        5,
        (2, 3, "guild elders"),
        (4, 5, "abbey elders"),
        (6, 6, "guild elders"),
        (7, 7, "guild elders"),
        (8, 8, "elders"),
        (9, 9, "elders"),
    )
    render(tmp_path, board, backend="zimage", store=store)
    assert [request["protected"]["cast"] for request in capture_requests] == [
        "present characters: the Reed Guild elders",
        "present characters: the Flint Abbey elders",
        "present characters: guild elders",
        "present characters: guild elders",
        "present characters: elders",
        "present characters: elders",
    ]


def test_approved_face_plan_still_requires_independent_panel_presence(
    tmp_path, store, capture_requests
):
    learned = DiscoursePosition(chapter=1)
    interval = FuzzyInterval.open_ended(1, last_evidence=6)
    store.add_persona(
        Persona(id="mira-body", novel_id=NOVEL, body_label="Mira", first_attested_pos=learned)
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="mira",
            persona_id="mira-body",
            interval=interval,
            learned_at_pos=learned,
            observer_id=OBSERVER_READER,
        )
    )
    ref = paths.novel_root(NOVEL, data_root=tmp_path) / "refs" / "mira.png"
    ref.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64)).save(ref)
    portrait = VisualAssetRecord(
        asset_id="mira-face",
        asset_kind=VisualAssetKind.CHARACTER_PORTRAIT,
        self_id="mira",
        persona_id="mira-body",
        story_interval=interval,
        effective_cutoff=learned,
        image_path=str(ref),
        image_content_digest=hashlib.sha256(ref.read_bytes()).hexdigest(),
        source_facts=(
            FactProvenance(
                fact_ref="mira-portrait",
                learned_at_pos=learned,
                valid_interval=interval,
                certainty=Certainty.CERTAIN,
            ),
        ),
    )
    ref.with_name("mira_manifest.json").write_text(
        json.dumps({**portrait.to_dict(), "approved": True}),
        encoding="utf-8",
    )
    _chapter(
        store,
        REED_TENURE,
        "The Reed Guild elders gathered.",
        "Mira sat beside the Reed Guild elders.",
    )
    _promote(tmp_path, store, "reed")
    board = _scene_board(5, (1, 1, "elders"), (2, 2, "elders"))
    board.panels[1].cast.append(CastMember(entity_id="mira", name="Mira"))

    result = render(tmp_path, board, backend="zimage", store=store, quality="high", plan_only=True)
    assert not capture_requests
    anchors = json.loads(Path(result["manifest"]).read_text())["anchors"]
    assert not anchors["p0"]["planned"]
    assert [actor for actor in anchors["p0"]["actors"] if actor.get("path")] == []
    (lead,) = (actor for actor in anchors["p1"]["actors"] if actor.get("path"))
    assert anchors["p1"]["planned"]
    assert (lead["self_id"], lead["path"]) == ("mira", str(ref))
