"""Phase D: frames (replan "Narrative frame is as important as timeline")."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    OBSERVER_SYSTEM,
    EntityStatus,
    FrameType,
    Modality,
    SegmentType,
    TargetKind,
)
from echotales.core.models import DiscoursePosition, NarrativeSegment, Self
from echotales.core.representation import ClaimObservation
from echotales.core.state import StateResolver
from echotales.core.store import Store

NID = "tn"


def _seg(sid: str, frame: FrameType = FrameType.PRIMARY, parent: str | None = None, rel: float | None = None) -> NarrativeSegment:
    return NarrativeSegment(
        id=sid, novel_id=NID, chapter_from=1, offset_from=0, chapter_to=1, offset_to=999,
        story_seq_from=1, story_seq_to=1, segment_type=SegmentType.MAIN,
        frame_type=frame, parent_segment_id=parent, frame_reliability=rel,
    )


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    s.add_self(Self(id="y", novel_id=NID, canonical_label="Mara Quell", first_attested_pos=DiscoursePosition(chapter=1),
                    status=EntityStatus.CONFIRMED))
    return s


def test_frame_vocabulary_is_the_union() -> None:
    assert {f.value for f in FrameType} >= {
        "PRIMARY", "DIALOGUE", "THOUGHT", "MEMORY", "DREAM", "VISION", "DIVINATION", "DOCUMENT", "LETTER", "DIARY",
        "RECORDED_SCENE", "LEGEND", "EMBEDDED_STORY", "PREDICTION", "HYPOTHETICAL", "COUNTERFACTUAL",
        "SYSTEM_MESSAGE", "META_NARRATIVE", "ALTERNATE_WORLD",
    }
    assert len(FrameType) == 19
    assert [f for f in FrameType if f.projects_to_world] == [FrameType.PRIMARY]


def test_frames_nest_and_round_trip_with_reliability() -> None:
    s = _store()
    s.add_segments([_seg("p"), _seg("d", FrameType.DIVINATION, "p", rel=0.4), _seg("q", FrameType.DREAM, "d")])
    got = {g.id: g for g in s.get_segments(NID)}
    assert got["d"].frame_type is FrameType.DIVINATION and got["d"].frame_reliability == 0.4
    assert s.frame_chain("q") == ["q", "d", "p"]
    assert s.frame_type_of("q") is FrameType.DREAM
    assert s.frame_type_of("missing") is FrameType.PRIMARY


def test_old_segment_rows_behave_as_primary() -> None:
    s = _store()
    s.add_segments([_seg("p")])
    s.conn.execute("UPDATE narrative_segment SET frame_type=NULL, parent_segment_id=NULL")
    assert s.get_segments(NID)[0].frame_type is FrameType.PRIMARY


def _claim(cid: str, frame: str, modality: Modality = Modality.ASSERTED) -> ClaimObservation:
    return ClaimObservation(
        id=cid, novel_id=NID, chapter_from=2, discourse_pos=DiscoursePosition(chapter=2), frame_id=frame,
        predicate="hair_colour", value="silver", modality=modality, extractor="t", extractor_version="1",
        source_ref="narrator", applies_to="y", asserted_at=DiscoursePosition(chapter=2),
    )


def test_claim_in_a_non_primary_frame_is_visible_as_a_claim_but_never_world_truth() -> None:
    s = _store()
    s.add_segments([_seg("p"), _seg("dream", FrameType.DREAM, "p")])
    s.add_ledger_observation(_claim("c_dream", "dream"))
    s.add_ledger_observation(_claim("c_main", "p"))
    r = StateResolver(s, NID).state_of("y", target_kind=TargetKind.SELF, knowledge_pos=DiscoursePosition(chapter=5))
    by_id = {c.claim_id: c for c in r.claims}
    assert set(by_id) == {"c_dream", "c_main"}
    assert by_id["c_dream"].frame_type == "DREAM" and by_id["c_main"].frame_type == "PRIMARY"
    # Neither, not even the primary-frame ASSERTED one, becomes an attribute without a promotion gate.
    assert "hair_colour" not in r.attributes


def test_claim_is_not_visible_before_it_is_read_or_to_other_observers() -> None:
    s = _store()
    s.add_segments([_seg("p")])
    s.add_ledger_observation(_claim("c", "p"))
    res = StateResolver(s, NID)
    assert res.state_of("y", knowledge_pos=DiscoursePosition(chapter=1)).claims == []
    assert res.state_of("y", observer_id="someone", knowledge_pos=DiscoursePosition(chapter=9)).claims == []
    assert len(res.state_of("y", observer_id=OBSERVER_SYSTEM).claims) == 1
    assert len(res.state_of("y", observer_id=OBSERVER_READER, knowledge_pos=DiscoursePosition(chapter=9)).claims) == 1
