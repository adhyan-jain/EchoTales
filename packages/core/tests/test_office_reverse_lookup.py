"""Reviewed faction offices can be queried at a panel's two time coordinates."""

from echotales.core.models import DiscoursePosition, Office, OfficeOccupancy
from echotales.core.store import Store

NOVEL = "invented"


def test_reverse_lookup_scopes_promoted_holders_by_faction_and_time():
    learned = DiscoursePosition(chapter=5, offset=2)
    with Store() as store:
        for office_id, faction, name in (
            ("reed-elders", "reed", "elders"),
            ("flint-elder", "flint", "elder"),
            ("reed-officer", "reed", "officer"),
        ):
            store.add_office(
                Office(
                    id=office_id,
                    novel_id=NOVEL,
                    faction_id=faction,
                    name=name,
                    name_norm=name,
                    single_holder=False,
                )
            )

        for holder, office_id, evidence in (
            ("mira", "reed-elders", "Studio office promotion: Mira was an elder of Reed Guild."),
            ("oren", "flint-elder", "Studio office promotion: Oren was an elder of Flint Abbey."),
            ("iva", "reed-officer", "Studio office promotion: Iva was an officer of Reed Guild."),
            ("lio", "reed-elders", "An unreviewed tenure."),
        ):
            store.add_office_occupancy(
                OfficeOccupancy(
                    id=holder,
                    novel_id=NOVEL,
                    office_id=office_id,
                    holder_self_id=holder,
                    valid_from=2,
                    valid_until=7,
                    learned_at_pos=learned,
                    evidence=evidence,
                )
            )

        def holders(faction, position, knowledge_pos):
            return [
                row.holder_self_id
                for row in store.get_promoted_office_holders(
                    NOVEL,
                    faction,
                    "elder",
                    position=position,
                    knowledge_pos=knowledge_pos,
                )
            ]

        assert holders("reed", 2, learned) == ["mira"]
        assert holders("flint", 2, learned) == ["oren"]
        assert holders("reed", 1, learned) == []
        assert holders("reed", 7, learned) == []
        assert holders("reed", 3, DiscoursePosition(chapter=3)) == []
        assert holders("reed", 3, DiscoursePosition(chapter=5, offset=1)) == []
