"""Prefix-causal appearance traits from existing temporal attributes."""

from collections.abc import Iterable
from typing import TypedDict

from echotales.core.enums import OBSERVER_READER, AttributeCertainty, TargetKind, TruthStatus
from echotales.core.interval import Certainty, StoryPos
from echotales.core.models import MAIN_TIMELINE, Attribute, DiscoursePosition
from echotales.core.state import _temporal_certainty, _visible_to_observer


class EpochTraits(TypedDict):
    age_band: str | None
    outfit: str | None
    source_fact_ids: list[int]


def epoch_traits(
    facts: Iterable[Attribute],
    target_id: str,
    position: StoryPos,
    *,
    target_kind: TargetKind = TargetKind.PERSONA,
    timeline_id: str = MAIN_TIMELINE,
    knowledge_pos: DiscoursePosition,
) -> EpochTraits:
    """Select reader-visible facts at story and discourse positions."""
    selected: dict[str, Attribute] = {}
    # Q3: a designed adult default or a future reveal must not define a child panel.
    for fact in facts:
        key = {
            "age_band": "age_band",
            "attire": "outfit",
            "typical_attire": "outfit",
            "outfit": "outfit",
        }.get(fact.key)
        if (
            key is None
            or fact.target_id != target_id
            or fact.target_kind != target_kind
            or fact.truth_status is TruthStatus.CLAIMED
            or fact.attribute_certainty in (AttributeCertainty.UNKNOWN, AttributeCertainty.DESIGNED)
            or not fact.value.strip()
            or not _visible_to_observer(fact, OBSERVER_READER, knowledge_pos)
            or _temporal_certainty(fact, timeline_id, position) is Certainty.EXCLUDED
        ):
            continue
        previous = selected.get(key)
        if previous is None or (fact.interval.from_lb, fact.learned_at_pos) >= (
            previous.interval.from_lb,
            previous.learned_at_pos,
        ):
            selected[key] = fact
    return {
        "age_band": selected["age_band"].value if "age_band" in selected else None,
        "outfit": selected["outfit"].value if "outfit" in selected else None,
        "source_fact_ids": [
            selected[k].source_row_id
            for k in ("age_band", "outfit")
            if k in selected and selected[k].source_row_id is not None
        ],
    }
