"""A backdated office tenure stays hidden until the reader learns who holds it."""

from __future__ import annotations

from echotales.core.models import DiscoursePosition, OfficeOccupancy
from echotales.core.state import StateResolver
from echotales.core.store import Store

NOVEL = "flint-abbey"
OFFICE = "abbot"
HOLDER = "corran"


def test_state_of_hides_backdated_occupancy_until_disclosed() -> None:
    with Store() as store:
        occupancy = OfficeOccupancy(
            id="tenure",
            novel_id=NOVEL,
            office_id=OFFICE,
            office_name="Abbot of Flint Abbey",
            holder_self_id=HOLDER,
            valid_from=1,
            learned_at_pos=DiscoursePosition(chapter=20),
        )
        store.add_office_occupancy(occupancy)
        resolver = StateResolver(store, NOVEL)

        early = resolver.state_of(HOLDER, position=3)
        assert early.office_occupancy == []
        assert early.roles == []

        disclosed = resolver.state_of(HOLDER, position=20)
        assert disclosed.office_occupancy == [occupancy]
        assert disclosed.roles == ["Abbot of Flint Abbey"]


def test_legacy_occupancy_falls_back_to_valid_from_for_disclosure() -> None:
    with Store() as store:
        occupancy = OfficeOccupancy(
            id="legacy-tenure", novel_id=NOVEL, office_id=OFFICE, holder_self_id=HOLDER, valid_from=5
        )
        store.add_office_occupancy(occupancy)
        resolver = StateResolver(store, NOVEL)

        assert resolver.state_of(
            HOLDER, position=5, knowledge_pos=DiscoursePosition(chapter=4)
        ).office_occupancy == []
        assert resolver.state_of(HOLDER, position=5).office_occupancy == [occupancy]


def test_occupancy_story_interval_and_knowledge_position_are_independent() -> None:
    with Store() as store:
        learned_at = DiscoursePosition(chapter=20, offset=4)
        occupancy = OfficeOccupancy(
            id="past-tenure",
            novel_id=NOVEL,
            office_id=OFFICE,
            holder_self_id=HOLDER,
            valid_from=1,
            valid_until=10,
            learned_at_pos=learned_at,
        )
        store.add_office_occupancy(occupancy)
        resolver = StateResolver(store, NOVEL)

        assert resolver.state_of(HOLDER, position=3, knowledge_pos=learned_at).office_occupancy == [
            occupancy
        ]
        assert resolver.state_of(HOLDER, position=10, knowledge_pos=learned_at).office_occupancy == []
        assert store.get_office_holders(NOVEL, OFFICE, position=3) == [occupancy]
        assert store.get_office_holders(
            NOVEL, OFFICE, position=3, knowledge_pos=DiscoursePosition(chapter=20, offset=3)
        ) == []
        assert store.get_office_holders(NOVEL, OFFICE, position=3, knowledge_pos=learned_at) == [
            occupancy
        ]
