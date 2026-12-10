"""Phase M: world rules (replan Phase M). A rule is a possibility offered to a caller, never a fact."""

from __future__ import annotations

from echotales.core.enums import EntityStatus
from echotales.core.interval import FuzzyInterval
from echotales.core.models import DiscoursePosition, Self
from echotales.core.representation import WorldRule
from echotales.core.state import StateResolver
from echotales.core.store import Store

NID = "tn"
TABLES = ("alias_binding", "attribute", "relation", "resolution_event", "ledger_observation", "hypothesis",
          "continuity_edge", "epistemic_state", "self_entity", "mention")


def _counts(s: Store) -> dict[str, int]:
    return {t: s.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}


def test_rules_round_trip_with_all_fields() -> None:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    s.add_world_rule(WorldRule(
        id="r1", novel_id=NID, antecedent="a sworn Warden holds the key", consequent="the gate stays shut",
        scope="north gate", interval=FuzzyInterval(from_lb=2, from_ub=3, to_lb=40, to_ub=float("inf")),
        source_claim_id="c9", exceptions=["unless the oath is broken"], certainty=0.7,
    ))
    (r,) = s.list_world_rules(NID, scope="north gate")
    assert (r.source_claim_id, r.exceptions, r.certainty) == ("c9", ["unless the oath is broken"], 0.7)
    assert r.interval.to_ub == float("inf")
    assert s.list_world_rules(NID, scope="elsewhere") == []


def test_rules_never_create_facts() -> None:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    s.add_self(Self(id="w", novel_id=NID, canonical_label="Warden", first_attested_pos=DiscoursePosition(chapter=1),
                    status=EntityStatus.CONFIRMED))
    before = _counts(s)
    state_before = StateResolver(s, NID).state_of("w", position=10).model_dump()
    s.add_world_rule(WorldRule(id="r1", novel_id=NID, antecedent="w holds the key", consequent="w is bound by an oath"))
    s.add_world_rule(WorldRule(id="r2", novel_id=NID, antecedent="w is bound by an oath", consequent="w cannot lie"))
    assert [r.id for r in s.possible_consequences(NID, position=10)] == ["r1", "r2"]
    assert _counts(s) == before  # chaining antecedent to consequent writes nothing
    assert StateResolver(s, NID).state_of("w", position=10).model_dump() == state_before


def test_possible_consequences_respect_the_validity_window() -> None:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    s.add_world_rule(WorldRule(id="late", novel_id=NID, antecedent="a", consequent="b",
                               interval=FuzzyInterval(from_lb=50, from_ub=50, to_lb=60, to_ub=60)))
    assert s.possible_consequences(NID, position=10) == []
    assert [r.id for r in s.possible_consequences(NID, position=55)] == ["late"]
