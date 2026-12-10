"""Mention-bound event observations (replan Phase C): classes, immutability under identity change, R088 proposals."""

from __future__ import annotations

import sqlite3

import pytest
from echotales.core.enums import AliasType, BlockType, Modality, ReferenceMode, SpanType, TargetKind
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, Self
from echotales.core.store import Store
from echotales.pipeline.knowledge.events import (
    EVENT_CLASSES,
    extract_block_events,
    extract_events,
    load_nlp,
)
from echotales.pipeline.resolve.correction import reassign_surface

pytest.importorskip("spacy")
try:
    NLP = load_nlp()
except OSError:  # model not installed on this box
    pytest.skip("en_core_web_sm not installed", allow_module_level=True)

NAMES = ("Tessaly", "Kaden", "Orrin", "Mirelle", "the Emberblade", "the harbour", "Warden")


def _build(text: str, targets: dict[str, str | None] | None = None) -> tuple[Store, list[Mention]]:
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid in ("n:self:a", "n:self:b", "n:self:c"):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=sid, first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)]))
    ms: list[Mention] = []
    for name in NAMES:
        i = text.find(name)
        if i < 0:
            continue
        ms.append(
            Mention(
                id=f"n:1:m{len(ms)}", novel_id="n", segment_id="s", chapter=1.0, offset=i, text=name,
                alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF if (targets or {}).get(name) else None, target_id=(targets or {}).get(name),
                block_index=0, end_offset=i + len(name),
            )
        )
    st.add_mentions(ms)
    st.conn.commit()
    return st, ms


def _classes(text: str) -> set[str]:
    _, ms = _build(text)
    return {c.event_class for c in extract_block_events(NLP(text), ms)}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tessaly walked to the harbour.", "movement"),
        ("Tessaly handed the Emberblade to Kaden.", "transfer"),
        ("Orrin told Mirelle about the bridge.", "communication"),
        ("Kaden struck Orrin on the shoulder.", "combat_contact"),
        ("Mirelle owned the Emberblade.", "possession_ownership"),
        ("Tessaly became Warden.", "transformation"),
        ("Orrin died at the harbour.", "death_life_state"),
        ("The council appointed Kaden as Warden.", "role_office_change"),
        ("Mirelle learned that Orrin had left.", "information_acquisition"),
    ],
)
def test_each_of_nine_classes_fires(text: str, expected: str) -> None:
    assert expected in _classes(text)
    assert expected in EVENT_CLASSES


def test_negation_and_quoted_speech_leave_no_event() -> None:
    assert _classes("Tessaly did not walk to the harbour.") == set()
    assert _classes("“Kaden struck Orrin,” she said quietly.") <= {"communication"}


def test_no_mention_bound_argument_means_no_event() -> None:
    assert _classes("The wind walked across the empty yard.") == set()


def test_future_and_conditional_modality() -> None:
    _, ms = _build("Tessaly will walk to the harbour.")
    assert extract_block_events(NLP("Tessaly will walk to the harbour."), ms)[0].modality is Modality.PREDICTED
    _, ms = _build("If Kaden hit Orrin, Mirelle would leave.")
    assert any(c.modality is Modality.COUNTERFACTUAL for c in extract_block_events(NLP("If Kaden hit Orrin, Mirelle would leave."), ms))


def test_arguments_are_mention_ids_and_rows_carry_provenance() -> None:
    st, ms = _build("Tessaly handed the Emberblade to Kaden.", {"Tessaly": "n:self:a", "Kaden": "n:self:b"})
    rep = extract_events("n", st, nlp=NLP)
    assert rep.events >= 1 and rep.by_class.get("transfer") == 1
    obs = st.list_ledger_observations("n")
    row = next(o for o in obs if o.predicate == "transfer")
    assert row.extractor == "spacy-event-rules" and row.extractor_version and row.evidence_hash and 0 < row.confidence <= 1
    mention_ids = {a.mention_id for a in row.arguments if a.mention_id}
    assert mention_ids <= {m.id for m in ms} and len(mention_ids) == 3
    assert not any(a.literal in ("n:self:a", "n:self:b") for a in row.arguments)
    # idempotent: rerun writes nothing new
    again = extract_events("n", st, nlp=NLP)
    assert again.events == 0 and again.skipped_existing >= 1


def test_identity_reassignment_rewrites_zero_ledger_rows() -> None:
    st, _ms = _build("Tessaly handed the Emberblade to Kaden.", {"Tessaly": "n:self:a", "Kaden": "n:self:b"})
    extract_events("n", st, nlp=NLP)
    row = next(o for o in st.list_ledger_observations("n") if o.predicate == "transfer")

    def snapshot() -> list[tuple]:
        return [tuple(r) for r in st.conn.execute("SELECT * FROM ledger_observation ORDER BY id")] + [
            tuple(r) for r in st.conn.execute("SELECT * FROM ledger_argument ORDER BY observation_id, role, ordinal")
        ]

    before = snapshot()
    resolved_before = dict(st.resolved_arguments(row.id))
    assert resolved_before["agent"] == "n:self:a"
    reassign_surface(st, "n", "Tessaly", "n:self:a", "n:self:c", DiscoursePosition(chapter=1))
    assert snapshot() == before  # zero ledger rows rewritten
    resolved_after = dict(st.resolved_arguments(row.id))
    assert resolved_after["agent"] == "n:self:c" and resolved_after["recipient"] == "n:self:b"
    with pytest.raises(sqlite3.DatabaseError):
        st.conn.execute("UPDATE ledger_argument SET mention_id='x' WHERE observation_id=?", (row.id,))


def test_ownership_possession_destruction_emit_hypotheses_only() -> None:
    st, _ = _build("Tessaly gave the Emberblade to Kaden.")
    extract_events("n", st, nlp=NLP)
    hyps = st.list_hypotheses("n")
    assert any(h.kind == "REL_OWNED_BY" for h in hyps)
    assert st.conn.execute("SELECT COUNT(*) FROM relation").fetchone()[0] == 0  # nothing became a relation
    st2, _ = _build("Orrin carried the Emberblade.")
    extract_events("n", st2, nlp=NLP)
    assert any(h.kind == "REL_POSSESSED_BY" for h in st2.list_hypotheses("n"))
    st3, _ = _build("Kaden destroyed the Emberblade at the harbour.")
    extract_events("n", st3, nlp=NLP)
    assert any(h.kind == "REL_DESTROYED_AT" for h in st3.list_hypotheses("n"))
