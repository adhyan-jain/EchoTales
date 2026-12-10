"""Phase C: observation ledger and claims (replan "Events must exist before identity is settled")."""

from __future__ import annotations

import sqlite3

import pytest
from echotales.core.enums import (
    AliasType,
    ClaimTruth,
    EntityStatus,
    EventType,
    Modality,
    ObservationKind,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
)
from echotales.core.models import DiscoursePosition, Mention, ResolutionEvent, Self
from echotales.core.representation import (
    ArgumentRef,
    ClaimObservation,
    EventObservation,
    claim_projectable_to_world,
)
from echotales.core.store import Store

NID = "tn"


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "Test Novel", "x", "generic")
    return s


def _self(s: Store, sid: str, label: str) -> None:
    s.add_self(
        Self(id=sid, novel_id=NID, canonical_label=label, first_attested_pos=DiscoursePosition(chapter=1),
             status=EntityStatus.CONFIRMED)
    )


def _mention(s: Store, mid: str, target: str | None, chapter: int = 1) -> None:
    s.add_mentions(
        [
            Mention(
                id=mid,
                novel_id=NID,
                segment_id="seg",
                chapter=chapter,
                offset=0,
                text="Quill",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_id=target,
            )
        ]
    )


def _event(oid: str, *mentions: str, version: str = "1") -> EventObservation:
    return EventObservation(
        id=oid,
        novel_id=NID,
        chapter_from=1,
        offset_from=10,
        discourse_pos=DiscoursePosition(chapter=1, offset=10),
        predicate="strikes",
        extractor="rules",
        extractor_version=version,
        arguments=[ArgumentRef(role="agent", mention_id=mentions[0]), ArgumentRef(role="patient", mention_id=mentions[1])],
    )


def test_ledger_roundtrip_and_arguments() -> None:
    s = _store()
    s.add_ledger_observation(_event("o1", "m1", "m2"))
    got = s.get_ledger_observation("o1")
    assert isinstance(got, EventObservation)
    assert got.kind is ObservationKind.EVENT
    assert [(a.role, a.mention_id) for a in got.arguments] == [("agent", "m1"), ("patient", "m2")]
    assert got.evidence_hash  # computed when the extractor gave none
    assert [o.id for o in s.list_ledger_observations(NID)] == ["o1"]


def test_argument_needs_a_referent() -> None:
    with pytest.raises(ValueError):
        ArgumentRef(role="agent")


def test_ledger_rows_are_immutable_except_supersession() -> None:
    s = _store()
    s.add_ledger_observation(_event("o1", "m1", "m2"))
    s.add_ledger_observation(_event("o2", "m1", "m2", version="2"))
    with pytest.raises(sqlite3.DatabaseError):
        s.conn.execute("UPDATE ledger_observation SET predicate='hits' WHERE id='o1'")
    with pytest.raises(sqlite3.DatabaseError):
        s.conn.execute("DELETE FROM ledger_observation WHERE id='o1'")
    with pytest.raises(sqlite3.DatabaseError):
        s.conn.execute("UPDATE ledger_argument SET mention_id='mX' WHERE observation_id='o1'")
    s.supersede_ledger_observation("o1", "o2")
    assert [o.id for o in s.list_ledger_observations(NID)] == ["o2"]
    assert {o.id for o in s.list_ledger_observations(NID, include_superseded=True)} == {"o1", "o2"}
    with pytest.raises(ValueError):
        s.supersede_ledger_observation("o1", "o2")  # already superseded: no re-pointing
    with pytest.raises(sqlite3.DatabaseError):
        s.conn.execute("UPDATE ledger_observation SET superseded_by='o9' WHERE id='o1'")


def test_identity_change_never_rewrites_a_ledger_row() -> None:
    s = _store()
    _self(s, "a", "Quill")
    _self(s, "b", "Quill the younger")
    _mention(s, "m1", "a")
    _mention(s, "m2", "b")
    s.add_ledger_observation(_event("o1", "m1", "m2"))
    before = s.conn.execute("SELECT * FROM ledger_observation").fetchall()
    before_args = s.conn.execute("SELECT * FROM ledger_argument").fetchall()
    assert dict(s.resolved_arguments("o1")) == {"agent": "a", "patient": "b"}

    # Merge b into a: the log learns of it, mentions are retargeted, the ledger is not touched.
    seq = s.next_seq()
    s.append_event(
        ResolutionEvent(id="e1", seq=seq, type=EventType.MERGE, payload={"from_id": f"{NID}:b", "into_id": f"{NID}:a"},
                        cause_pos=DiscoursePosition(chapter=2), method=ResolutionMethod.MANUAL)
    )
    s.conn.execute("UPDATE mention SET target_id=? WHERE id='m2'", (f"{NID}:b",))
    s.conn.execute("UPDATE mention SET target_id=? WHERE id='m1'", (f"{NID}:a",))
    assert dict(s.resolved_arguments("o1")) == {"agent": f"{NID}:a", "patient": f"{NID}:a"}
    assert [tuple(r) for r in s.conn.execute("SELECT * FROM ledger_observation")] == [tuple(r) for r in before]
    assert [tuple(r) for r in s.conn.execute("SELECT * FROM ledger_argument")] == [tuple(r) for r in before_args]


def _claim(cid: str = "c1", **kw: object) -> ClaimObservation:
    base = dict(
        id=cid,
        novel_id=NID,
        chapter_from=3,
        offset_from=0,
        discourse_pos=DiscoursePosition(chapter=3),
        predicate="is_heir",
        modality=Modality.BELIEVED,
        extractor="rules",
        extractor_version="1",
        source_ref="char_x",
        applies_to="char_y",
        value="true",
        asserted_at=DiscoursePosition(chapter=3),
        observer_scope=["char_x"],
    )
    base.update(kw)
    return ClaimObservation(**base)  # type: ignore[arg-type]


def test_refuting_a_claim_appends_and_never_deletes_the_belief() -> None:
    s = _store()
    s.add_ledger_observation(_claim())
    assert s.claim_truth("c1") is ClaimTruth.UNRESOLVED
    n_events = sum(s.event_counts().values())
    s.refute_claim("c1", DiscoursePosition(chapter=9), "revealed false")
    assert sum(s.event_counts().values()) == n_events + 1
    assert s.event_counts()[EventType.CLAIM_REFUTE.value] == 1
    assert s.claim_truth("c1") is ClaimTruth.REFUTED
    # Positional: before the refutation the claim was merely unresolved.
    assert s.claim_truth("c1", DiscoursePosition(chapter=5)) is ClaimTruth.UNRESOLVED
    claims = s.list_claims(NID, applies_to="char_y")
    assert [c.id for c in claims] == ["c1"] and claims[0].modality is Modality.BELIEVED
    s.support_claim("c1", DiscoursePosition(chapter=12))
    assert s.claim_truth("c1") is ClaimTruth.SUPPORTED


def test_only_asserted_primary_claims_are_projectable() -> None:
    assert claim_projectable_to_world(Modality.ASSERTED, "PRIMARY")
    assert not claim_projectable_to_world(Modality.BELIEVED, "PRIMARY")
    assert not claim_projectable_to_world(Modality.ASSERTED, "DREAM")
