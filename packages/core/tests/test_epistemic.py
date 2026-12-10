"""Phase K: epistemic states and the spoiler boundary (replan "Truth must be a layered object", Phase K)."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    OBSERVER_SYSTEM,
    Attitude,
    EntityStatus,
    Modality,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition, Observation, Self
from echotales.core.representation import ClaimObservation, EpistemicState
from echotales.core.state import StateResolver
from echotales.core.store import Store

NID = "tn"
ALWAYS = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)


def _pos(c: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=c)


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    for sid in ("hero", "other"):
        s.add_self(Self(id=sid, novel_id=NID, canonical_label=sid, first_attested_pos=_pos(1), status=EntityStatus.CONFIRMED))
    return s


def _attr(key: str, value: str, learned: int) -> Attribute:
    return Attribute(
        target_kind=TargetKind.SELF, target_id="hero", key=key, value=value, interval=ALWAYS,
        learned_at_pos=_pos(learned), observer_id=OBSERVER_READER, truth_status=TruthStatus.TRUE,
    )


def test_attitude_vocabulary() -> None:
    assert {a.value for a in Attitude} == {
        "KNOWS", "BELIEVES", "SUSPECTS", "INTENDS", "CLAIMS", "COMMUNICATES", "WITHHOLDS", "LEARNS", "FORGETS",
    }


def test_beliefs_of_respects_learning_and_forgetting() -> None:
    s = _store()
    s.add_epistemic_state(NID, EpistemicState(agent_id="other", attitude=Attitude.BELIEVES, proposition_ref="p1",
                                              learned_at=_pos(3), forgotten_at=_pos(8)))
    s.add_epistemic_state(NID, EpistemicState(agent_id="other", attitude=Attitude.INTENDS, proposition_ref="p2",
                                              learned_at=_pos(3)))
    r = StateResolver(s, NID)
    assert r.beliefs_of("other", _pos(2)) == []
    assert [b.proposition_ref for b in r.beliefs_of("other", _pos(5))] == ["p1"]  # INTENDS is not doxastic
    assert r.beliefs_of("other", _pos(8)) == []
    assert [b.proposition_ref for b in r.beliefs_of("other", _pos(5), attitudes=[Attitude.INTENDS])] == ["p2"]


def test_reader_knowledge_is_never_copied_into_a_character() -> None:
    s = _store()
    s.add_attribute(NID, _attr("secret", "is the heir", 2))
    # The reader knows from ch2; nobody told `other`.
    r = StateResolver(s, NID)
    assert r.beliefs_of("other", _pos(50)) == []
    assert "secret" not in r.state_of("hero", observer_id="other", knowledge_pos=_pos(50), position=100).attributes
    assert r.state_of("hero", observer_id=OBSERVER_READER, knowledge_pos=_pos(50), position=100).attributes["secret"] == "is the heir"
    # The only door is an explicit observation of that character.
    s.add_observation(Observation(observer_id="other", fact_ref="attr:hero:secret:is the heir", learned_at_pos=_pos(9)))
    r = StateResolver(s, NID)  # observations are cached per resolver
    assert "secret" in r.state_of("hero", observer_id="other", knowledge_pos=_pos(50), position=100).attributes
    assert "secret" not in r.state_of("hero", observer_id="other", knowledge_pos=_pos(5), position=100).attributes


def test_a_character_belief_never_becomes_world_truth() -> None:
    s = _store()
    s.add_ledger_observation(ClaimObservation(
        id="c1", novel_id=NID, chapter_from=4, discourse_pos=_pos(4), predicate="origin", value="foreign", modality=Modality.BELIEVED,
        extractor="t", extractor_version="1", source_ref="other", applies_to="hero", asserted_at=_pos(4),
        observer_scope=["other", "READER"],
    ))
    s.add_epistemic_state(NID, EpistemicState(agent_id="other", attitude=Attitude.BELIEVES, proposition_ref="c1", learned_at=_pos(4)))
    r = StateResolver(s, NID)
    assert [b.proposition_ref for b in r.beliefs_of("other", _pos(6))] == ["c1"]
    for observer in (OBSERVER_READER, OBSERVER_SYSTEM, "other"):
        res = r.state_of("hero", observer_id=observer, knowledge_pos=_pos(6), position=100)
        assert "origin" not in res.attributes
    assert s.get_attributes(TargetKind.SELF, "hero") == []


def test_reader_query_never_returns_facts_learned_after_knowledge_pos() -> None:
    s = _store()
    s.add_attribute(NID, _attr("rank", "novice", 2))
    s.add_attribute(NID, _attr("twist", "traitor", 9))
    s.add_ledger_observation(ClaimObservation(
        id="late", novel_id=NID, chapter_from=9, discourse_pos=_pos(9), predicate="allegiance", value="enemy",
        extractor="t", extractor_version="1", source_ref="narrator", applies_to="hero", asserted_at=_pos(9),
    ))
    s.add_epistemic_state(NID, EpistemicState(agent_id=OBSERVER_READER, attitude=Attitude.KNOWS, proposition_ref="late", learned_at=_pos(9)))
    r = StateResolver(s, NID)
    early = r.state_of("hero", observer_id=OBSERVER_READER, knowledge_pos=_pos(5), position=100)
    assert early.attributes == {"rank": "novice"}
    assert early.claims == []
    assert r.beliefs_of(OBSERVER_READER, _pos(5)) == []
    late = r.state_of("hero", observer_id=OBSERVER_READER, knowledge_pos=_pos(9), position=100)
    assert late.attributes["twist"] == "traitor" and [c.claim_id for c in late.claims] == ["late"]
