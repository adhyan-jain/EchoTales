"""Designation typer and continuity proposer (replan Phase E): invented names, generic cues only."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    BlockType,
    ContinuityKind,
    DesignationType,
    EdgeStatus,
    ReferenceMode,
    SpanType,
    TargetKind,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    AliasBinding,
    Block,
    Chapter,
    DiscoursePosition,
    Mention,
    Persona,
    Self,
    SelfPersonaBinding,
    Span,
)
from echotales.core.store import Store
from echotales.pipeline.resolve.continuity import propose_continuity
from echotales.pipeline.resolve.designations import (
    classify_designation,
    fill_designation_types,
    type_binding,
)

D = DesignationType
A = AliasType


def test_designation_cues_cover_title_office_kinship_handle_pseudonym_anonymous() -> None:
    assert classify_designation("Lady Marenne", A.RIGID_NAME) is D.TITLE
    assert classify_designation("the Warden", A.TRANSFERABLE_TITLE) is D.OFFICE
    assert classify_designation("his mother", A.RELATIONAL_DEICTIC) is D.KINSHIP_DESCRIPTION
    assert classify_designation("@quillfox", A.RIGID_NAME) is D.ACCOUNT_HANDLE
    assert classify_designation("shadowfox99", A.RIGID_NAME) is D.ACCOUNT_HANDLE
    assert classify_designation("Tessály", A.RIGID_NAME, known_names=("Tessaly",)) is D.ORTHOGRAPHIC_VARIANT
    assert classify_designation("Tessaly", A.RIGID_NAME) is D.NAME
    assert classify_designation("a stranger", A.GENERIC_DESCRIPTOR) is D.ANONYMOUS_SLOT
    assert classify_designation("the guards", A.GENERIC_DESCRIPTOR) is D.GROUP_LABEL
    assert classify_designation("the tall man", A.GENERIC_DESCRIPTOR) is D.TEMPORARY_DESCRIPTION
    assert classify_designation("The Lantern", A.EPITHET) is D.NICKNAME  # alias_type default survives


def test_title_change_pseudonym_impersonation_use_context_before_the_form() -> None:
    assert classify_designation("the Duke", A.TRANSFERABLE_TITLE, context="he inherited the title of ") is D.INHERITED_TITLE
    assert classify_designation("Gale", A.RIGID_NAME, context="Corin, calling himself ") is D.PSEUDONYM
    assert classify_designation("Pell", A.RIGID_NAME, context="Vessa was posing as ") is D.IMPERSONATION
    assert classify_designation("Pell", A.RIGID_NAME, context="she had a false identity as ") is D.FALSE_IDENTITY
    assert classify_designation("Rue", A.RIGID_NAME, context="known only by her stage name ") is D.PERFORMANCE_PERSONA
    assert classify_designation("Orrin", A.RIGID_NAME, context="nobody pretended anything near ") is D.NAME


def _binding(alias: str, at: AliasType, evidence: str = "", dt: DesignationType | None = None) -> AliasBinding:
    return AliasBinding(
        alias=alias, alias_type=at, target_kind=TargetKind.SELF, target_id="n:self:a",
        interval=FuzzyInterval.open_ended(1), learned_at_pos=DiscoursePosition(chapter=1), observer_id=OBSERVER_READER,
        evidence=evidence, designation_type=dt,
    )


def test_fill_types_only_null_rows_and_never_touches_alias_type() -> None:
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    st.add_self(Self(id="n:self:a", novel_id="n", kind=TargetKind.SELF, canonical_label="Tessaly", first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_alias_binding("n", _binding("Tessaly", A.RIGID_NAME))
    st.add_alias_binding("n", _binding("the Warden", A.TRANSFERABLE_TITLE))
    st.add_alias_binding("n", _binding("Gale", A.RIGID_NAME, evidence="alias used by Tessaly"))
    st.add_alias_binding("n", _binding("Kip", A.EPITHET, dt=D.PSEUDONYM))
    st.conn.commit()
    rep = fill_designation_types(st, "n")
    assert rep.bindings_seen == 3 and rep.typed == 3
    rows = {r["alias"]: (r["alias_type"], r["designation_type"]) for r in st.conn.execute("SELECT * FROM alias_binding")}
    assert rows["Tessaly"] == ("RIGID_NAME", "NAME")
    assert rows["the Warden"] == ("TRANSFERABLE_TITLE", "OFFICE")
    assert rows["Gale"] == ("RIGID_NAME", "PSEUDONYM")
    assert rows["Kip"] == ("EPITHET", "PSEUDONYM")  # pre-typed row untouched
    assert fill_designation_types(st, "n").typed == 0
    assert type_binding(_binding("Gale", A.RIGID_NAME), context="calling himself ").designation_type is D.PSEUDONYM
    assert type_binding(_binding("Kip", A.EPITHET, dt=D.NICKNAME)).designation_type is D.NICKNAME


# ---- continuity ----------------------------------------------------------

LABELS = ("Mara", "Joren", "Vessa", "Pell", "Corin", "Gale")


def _world(blocks: list[str]) -> Store:
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for lab in LABELS:
        st.add_self(Self(id=f"n:self:{lab.lower()}", novel_id="n", kind=TargetKind.SELF, canonical_label=lab, first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=i, block_type=BlockType.PROSE, text=t) for i, t in enumerate(blocks)]))
    st.conn.commit()
    return st


def _edges(st: Store, kind: ContinuityKind | None = None):
    return st.list_continuity_edges("n", kind=kind)


def _no_identity_side_effects(st: Store) -> None:
    assert st.conn.execute("SELECT COUNT(*) FROM alias_binding").fetchone()[0] == 0
    assert not [e for e in st.iter_events() if e.type.value in ("merge", "link", "rebind")]
    assert len(st.all_selves("n")) == len(LABELS)
    assert all(e.status is EdgeStatus.PROPOSED for e in _edges(st))


def test_transmigration_direct_cue_proposes_edge_not_merge() -> None:
    st = _world(["Mara woke up in the body of Joren and stared at the unfamiliar ceiling."])
    rep = propose_continuity("n", st)
    es = _edges(st, ContinuityKind.CONTINUITY_OF_SELF)
    assert [(e.src_id, e.dst_id) for e in es] == [("n:self:mara", "n:self:joren")]
    assert es[0].evidence and "body of" not in es[0].evidence  # counts and positions only, no passage text
    assert rep.proposed == 1
    _no_identity_side_effects(st)
    assert propose_continuity("n", st).proposed == 0  # idempotent


def test_transmigration_aggregate_needs_two_kinds_of_evidence() -> None:
    cue = ["Mara wondered whether she had transmigrated.", "Mara touched this body again and doubted it."]
    body = ["Mara read Joren's memories with unease.", "Joren's muscle memory guided Mara's hands."]
    assert _edges(_after(_world(cue))) == []
    assert _edges(_after(_world(body))) == []
    es = _edges(_after(_world(cue + body)), ContinuityKind.CONTINUITY_OF_SELF)
    assert [(e.src_id, e.dst_id) for e in es] == [("n:self:mara", "n:self:joren")]


def _after(st: Store) -> Store:
    propose_continuity("n", st)
    return st


def test_remembering_or_mourning_someone_proposes_nothing() -> None:
    st = _after(_world(["Mara remembered Joren's smile.", "Mara mourned how Joren had died.", "Mara lit a candle for Joren's memory."]))
    assert _edges(st) == []


def test_impersonation_and_pseudonym_edges() -> None:
    st = _world(["Vessa impersonated Pell at the gate.", "Corin, who called himself Gale, left before dawn."])
    propose_continuity("n", st)
    imp = _edges(st, ContinuityKind.IMPERSONATES)
    assert [(e.src_id, e.dst_id) for e in imp] == [("n:self:vessa", "n:self:pell")]
    ps = _edges(st, ContinuityKind.ASSUMES_DESIGNATION)
    assert [(e.src_id, e.dst_id) for e in ps] == [("n:self:corin", "n:self:gale")]
    _no_identity_side_effects(st)


def test_title_change_is_not_continuity() -> None:
    st = _after(_world(["Pell succeeded Vessa as Warden of the harbour.", "Vessa resigned, and Pell took the title."]))
    assert _edges(st) == []
    assert classify_designation("the Warden", AliasType.TRANSFERABLE_TITLE) is DesignationType.OFFICE


def test_second_persona_proposes_occupies_persona() -> None:
    st = _world(["Mara slept."])
    for pid in ("n:persona:mara-1", "n:persona:mara-2"):
        st.add_persona(Persona(id=pid, novel_id="n", body_label=pid, first_attested_pos=DiscoursePosition(chapter=1)))
    ch = 1
    for pid in ("n:persona:mara-1", "n:persona:mara-2"):
        st.add_self_persona_binding(
            SelfPersonaBinding(self_id="n:self:mara", persona_id=pid, interval=FuzzyInterval.open_ended(ch), learned_at_pos=DiscoursePosition(chapter=ch), observer_id=OBSERVER_READER)
        )
        ch += 3
    propose_continuity("n", st)
    es = _edges(st, ContinuityKind.OCCUPIES_PERSONA)
    assert [(e.src_id, e.dst_id, e.dst_kind) for e in es] == [("n:self:mara", "n:persona:mara-2", TargetKind.PERSONA)]


def test_reveal_of_unnamed_placeholder_proposes_continuity() -> None:
    text = "The cloaked one waited. The cloaked one coughed. This was none other than Vessa."
    st = _world([text])
    st.add_self(Self(id="n:self:cloak", novel_id="n", kind=TargetKind.SELF, canonical_label="the cloaked one", first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_spans([Span(id="n:s0", novel_id="n", chapter=1.0, block_index=0, start=0, end=len(text), span_type=SpanType.NARRATION_ACTION, text=text)])
    st.add_mentions(
        [
            Mention(id=f"n:m{i}", novel_id="n", segment_id="s", chapter=1.0, offset=off, text="The cloaked one", alias_type=AliasType.TRANSFERABLE_TITLE,
                    span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="n:self:cloak", block_index=0)
            for i, off in enumerate((0, 24))
        ]
    )
    st.add_mentions(
        [Mention(id="n:mv", novel_id="n", segment_id="s", chapter=1.0, offset=64, text="Vessa", alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
                 reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="n:self:vessa", block_index=0)]
    )
    st.conn.commit()
    propose_continuity("n", st)
    es = _edges(st, ContinuityKind.CONTINUITY_OF_SELF)
    assert [(e.src_id, e.dst_id) for e in es] == [("n:self:cloak", "n:self:vessa")]
    assert es[0].status is EdgeStatus.PROPOSED
