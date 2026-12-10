"""Phase E: typed designations and continuity edges (replan "An alias is not one thing", "Identity is a graph of continuities")."""

from __future__ import annotations

from echotales.core.enums import (
    AliasType,
    ContinuityKind,
    DesignationType,
    EdgeStatus,
    EntityStatus,
    designation_type_for,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import AliasBinding, DiscoursePosition, Self
from echotales.core.representation import ContinuityEdge
from echotales.core.store import Store

NID = "tn"


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    for sid, label in (("a", "Ilse Marrow"), ("b", "Tove Hallin")):
        s.add_self(Self(id=sid, novel_id=NID, canonical_label=label, first_attested_pos=DiscoursePosition(chapter=1),
                        status=EntityStatus.CONFIRMED))
    return s


def _binding(alias: str, at: AliasType = AliasType.RIGID_NAME, **kw: object) -> AliasBinding:
    from echotales.core.enums import TargetKind

    return AliasBinding(
        alias=alias, alias_type=at, target_kind=TargetKind.SELF, target_id="a",
        interval=FuzzyInterval(from_lb=1, from_ub=1, to_lb=1, to_ub=float("inf")),
        learned_at_pos=DiscoursePosition(chapter=1), observer_id="READER", **kw,  # type: ignore[arg-type]
    )


def test_designation_vocabulary_is_complete() -> None:
    assert {d.value for d in DesignationType} == {
        "NAME", "ORTHOGRAPHIC_VARIANT", "TRANSLATION_VARIANT", "NICKNAME", "KINSHIP_DESCRIPTION", "TITLE", "OFFICE",
        "INHERITED_TITLE", "PSEUDONYM", "SECRET_IDENTITY", "FALSE_IDENTITY", "IMPERSONATION", "PERFORMANCE_PERSONA",
        "ACCOUNT_HANDLE", "BODY_NAME", "RITUAL_NAME", "GROUP_LABEL", "ANONYMOUS_SLOT", "TEMPORARY_DESCRIPTION",
    }


def test_every_alias_type_maps_to_a_designation_type() -> None:
    for at in AliasType:
        assert isinstance(designation_type_for(at), DesignationType)


def test_old_alias_rows_read_back_with_the_derived_designation() -> None:
    s = _store()
    s.add_alias_binding(NID, _binding("Ilse"))
    s.add_alias_binding(NID, _binding("the Warden", AliasType.TRANSFERABLE_TITLE))
    s.conn.execute("UPDATE alias_binding SET designation_type=NULL, audience_scope=NULL, asserted_by_id=NULL")
    got = {b.alias: b for b in s.all_aliases(NID)}
    assert got["Ilse"].designation_type is None  # unrecorded stays unrecorded ...
    assert got["Ilse"].effective_designation_type is DesignationType.NAME  # ... and derives deterministically
    assert got["the Warden"].effective_designation_type is DesignationType.TITLE


def test_explicit_designation_fields_round_trip() -> None:
    s = _store()
    s.add_alias_binding(
        NID,
        _binding("Mx. Vale", designation_type=DesignationType.FALSE_IDENTITY, audience_scope="guild", asserted_by_id="b"),
    )
    b = s.all_aliases(NID)[0]
    assert (b.designation_type, b.audience_scope, b.asserted_by_id) == (DesignationType.FALSE_IDENTITY, "guild", "b")
    assert b.alias_type is AliasType.RIGID_NAME  # existing consumers still see the old field unchanged


def test_continuity_vocabulary_and_only_one_kind_approaches_identity() -> None:
    assert len(ContinuityKind) == 14
    assert [k for k in ContinuityKind if k.approaches_identity] == [ContinuityKind.CONTINUITY_OF_SELF]


def test_continuity_edges_never_merge_entities() -> None:
    s = _store()
    before = s.merged_into(NID)
    for kind in ContinuityKind:
        s.add_continuity_edge(
            NID,
            ContinuityEdge(kind=kind, src_id="a", dst_id="b", timeline_id="alt", evidence="e1"),
        )
    assert s.merged_into(NID) == before == {}
    assert s.get_self("a").status is EntityStatus.CONFIRMED and s.get_self("b").status is EntityStatus.CONFIRMED
    assert s.event_counts() == {}  # no merge, link or other event is written by an edge
    edges = s.list_continuity_edges(NID, kind=ContinuityKind.IMPERSONATES)
    assert len(edges) == 1 and edges[0].timeline_id == "alt" and edges[0].status is EdgeStatus.ACTIVE
    assert len(s.list_continuity_edges(NID, timeline_id="alt")) == 14
    s.set_continuity_edge_status(edges[0].source_row_id or 0, EdgeStatus.RETRACTED)
    assert s.list_continuity_edges(NID, status=EdgeStatus.RETRACTED)[0].kind is ContinuityKind.IMPERSONATES
