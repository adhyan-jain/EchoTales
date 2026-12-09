"""Tests for EGIS core models, SQLite schema v4 migrations/CRUD, and StateResolver."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AliasStatus,
    AliasType,
    AssertedBy,
    AttributeCertainty,
    EntityStatus,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    AliasBinding,
    Attribute,
    CannotLinkConstraint,
    DiscoursePosition,
    MentionCandidateRecord,
    Office,
    OfficeOccupancy,
    Self,
)
from echotales.core.state import StateResolver
from echotales.core.store import SCHEMA_VERSION, Store


def test_store_egis_crud_and_state_of_firewall() -> None:
    store = Store(":memory:")
    nid = "egis-core"
    store.add_novel(nid, "EGIS Core", "en", "fantasy")
    meta_ver = store.conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0]
    assert int(meta_ver) == SCHEMA_VERSION == 4

    s_a = Self(
        id="self_a",
        novel_id=nid,
        canonical_label="Darius Vane",
        first_attested_pos=DiscoursePosition(chapter=1),
        status=EntityStatus.CONFIRMED,
    )
    s_b = Self(
        id="self_b",
        novel_id=nid,
        canonical_label="Arthur Vane",
        first_attested_pos=DiscoursePosition(chapter=1),
        status=EntityStatus.PROVISIONAL,
    )
    store.add_self(s_a)
    store.add_self(s_b)
    assert store.get_self("self_b").status is EntityStatus.PROVISIONAL

    # Unconfirmed OBSERVED alias must NOT leak into confirmed StateOfResult.aliases or resolve_alias
    store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Lord Vane",
            alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF,
            target_id="self_b",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            status=AliasStatus.OBSERVED,
            independent_confirmations=1,
        ),
    )
    ab_conf_id = store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Darius Vane",
            alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF,
            target_id="self_a",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            status=AliasStatus.CONFIRMED,
            independent_confirmations=2,
        ),
    )
    assert ab_conf_id > 0

    # Offices & temporal occupancy
    off = Office(id="off_sup", novel_id=nid, name="Supreme Elder", name_norm="supreme elder")
    store.add_office(off)
    store.add_office_occupancy(
        OfficeOccupancy(
            id="occ1",
            novel_id=nid,
            office_id="off_sup",
            office_name="Supreme Elder",
            holder_self_id="self_a",
            valid_from=1.0,
            valid_until=5.0,
            evidence="ch1 declaration",
        )
    )
    store.add_office_occupancy(
        OfficeOccupancy(
            id="occ2",
            novel_id=nid,
            office_id="off_sup",
            office_name="Supreme Elder",
            holder_self_id="self_b",
            valid_from=5.0,
            valid_until=None,
            evidence="ch5 succession",
        )
    )

    # Hard cannot-link is symmetric
    store.add_cannot_link(
        CannotLinkConstraint(
            id="cl_ab",
            novel_id=nid,
            self_a="self_b",
            self_b="self_a",
            reason="simultaneous_distinct_presence",
            chapter=1.0,
        )
    )
    assert store.is_cannot_link(nid, "self_a", "self_b") is True
    assert store.is_cannot_link(nid, "self_b", "self_a") is True

    # Character CLAIMED identity stays out of confirmed attributes and surfaces in `claims`
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="self_b",
            key="claimed_identity",
            value="Lord Vane",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            asserted_by=AssertedBy.CHARACTER,
            truth_status=TruthStatus.CLAIMED,
            attribute_certainty=AttributeCertainty.INFERRED,
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="self_a",
            key="hair_color",
            value="grey",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            attribute_certainty=AttributeCertainty.ESTABLISHED,
        ),
    )

    # Deferred provisional candidate queue
    store.upsert_deferred_candidate(
        MentionCandidateRecord(
            mention_id="m_def_1",
            novel_id=nid,
            chapter=2.0,
            surface="Lord Vane",
            mention_type="title_name",
            candidates=[{"entity_id": "self_a", "probability": 0.55}, {"entity_id": "self_b", "probability": 0.40}],
            unresolved_probability=0.05,
        )
    )
    store.conn.commit()

    resolver = StateResolver(store, nid)
    assert resolver.resolve_alias("Lord Vane", position=1.0) == []

    st_a1 = resolver.state_of("self_a", position=2.0)
    assert st_a1.aliases == ["Darius Vane"]
    assert st_a1.roles == ["Supreme Elder"]
    assert st_a1.attributes["hair_color"] == "grey"
    assert st_a1.attribute_certainty["hair_color"] is AttributeCertainty.ESTABLISHED
    assert st_a1.unresolved_references == ["m_def_1"]

    st_a5 = resolver.state_of("self_a", position=5.0)
    assert st_a5.roles == []
    st_b5 = resolver.state_of("self_b", position=5.0)
    assert st_b5.roles == ["Supreme Elder"]
    assert st_b5.aliases == []
    assert "claimed_identity" not in st_b5.attributes
    assert len(st_b5.claims) == 1
    assert st_b5.claims[0].truth_status is TruthStatus.CLAIMED

    # Promote self_b status & resolve deferred candidate
    store.update_self_status("self_b", EntityStatus.CONFIRMED)
    store.resolve_deferred_candidate("m_def_1", "self_b")
    assert store.get_self("self_b").status is EntityStatus.CONFIRMED
    assert store.list_deferred_candidates(nid, status="provisional") == []
