"""Phase L: type versus instance (replan "Type versus instance")."""

from __future__ import annotations

from echotales.core import representation as rep
from echotales.core.enums import AliasType, EntityStatus, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import AliasBinding, DiscoursePosition, Relation, Self
from echotales.core.store import Store

NID = "tn"
IV = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)


def _self(s: Store, sid: str, label: str, kind: TargetKind) -> None:
    s.add_self(Self(id=sid, novel_id=NID, canonical_label=label, kind=kind, first_attested_pos=DiscoursePosition(chapter=1),
                    status=EntityStatus.CONFIRMED))


def _rel(src: str, dst: str, key: str) -> Relation:
    return Relation(src_self=src, dst_self=dst, type=key, interval=IV, learned_at_pos=DiscoursePosition(chapter=1),
                    observer_id="READER")


def test_entity_type_is_a_kind_but_not_a_person() -> None:
    assert TargetKind.ENTITY_TYPE.value == "ENTITY_TYPE"
    assert not TargetKind.ENTITY_TYPE.is_person  # cast/voice/panel code gates on is_person
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    _self(s, "t", "Lantern", TargetKind.ENTITY_TYPE)
    assert s.get_self("t").kind is TargetKind.ENTITY_TYPE


def test_relation_key_constants() -> None:
    assert rep.TYPE_INSTANCE_RELATION_KEYS == (
        "INSTANCE_OF", "DERIVED_FROM", "OWNED_BY", "POSSESSED_BY", "CONTROLLED_BY", "LOCATED_AT", "USED_IN",
        "CREATED_BY", "DESTROYED_AT",
    )


def test_same_surface_never_implies_same_instance() -> None:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    _self(s, "type_lantern", "lantern", TargetKind.ENTITY_TYPE)
    _self(s, "lantern_a", "the lantern", TargetKind.ITEM)
    _self(s, "lantern_b", "the lantern", TargetKind.ITEM)
    for inst in ("lantern_a", "lantern_b"):
        s.add_relation(NID, _rel(inst, "type_lantern", rep.INSTANCE_OF))
        s.add_alias_binding(
            NID,
            AliasBinding(alias="the lantern", alias_type=AliasType.EPITHET, target_kind=TargetKind.ITEM, target_id=inst,
                         interval=IV, learned_at_pos=DiscoursePosition(chapter=1), observer_id="READER"),
        )
    # One surface, two live candidates: the store must not collapse them, and nothing is merged.
    assert {b.target_id for b in s.find_alias_bindings(NID, "the lantern")} == {"lantern_a", "lantern_b"}
    assert s.merged_into(NID) == {}
    assert s.get_self("lantern_a").status is EntityStatus.CONFIRMED
    # Both are instances of the one type, which is a third entity, not either of them.
    assert {r.src_self for r in s.get_relations("type_lantern", as_src=False)} == {"lantern_a", "lantern_b"}
