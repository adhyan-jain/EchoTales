from echotales.core.enums import OBSERVER_READER, AttributeCertainty, TargetKind
from echotales.core.epoch_traits import epoch_traits
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition


def test_epoch_traits_are_prefix_causal() -> None:
    def fact(key: str, value: str, start: int, row: int, **kwargs: object) -> Attribute:
        return Attribute(
            target_kind=TargetKind.PERSONA,
            target_id="body",
            key=key,
            value=value,
            interval=FuzzyInterval.open_ended(start),
            learned_at_pos=DiscoursePosition(chapter=start),
            observer_id=OBSERVER_READER,
            source_row_id=row,
            **kwargs,
        )

    facts = [
        fact("age_band", "child", 2, 1),
        fact("age_band", "adult", 5, 2),
        fact("typical_attire", "blue robes", 5, 3),
        fact("age_band", "adult", 1, 4, attribute_certainty=AttributeCertainty.DESIGNED),
    ]

    def at(chapter: int) -> dict:
        return epoch_traits(
            facts, "body", chapter, knowledge_pos=DiscoursePosition(chapter=chapter)
        )

    assert at(1) == {"age_band": None, "outfit": None, "source_fact_ids": []}
    assert at(2) == {"age_band": "child", "outfit": None, "source_fact_ids": [1]}
    assert at(5) == {"age_band": "adult", "outfit": "blue robes", "source_fact_ids": [2, 3]}
    assert (
        epoch_traits(facts, "body", 5, knowledge_pos=DiscoursePosition(chapter=2))["age_band"]
        == "child"
    )
