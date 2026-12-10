"""Phase K/P: at observer=READER, compile_generation_state never exposes what is learned after the reader's position."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    Attitude,
    EntityStatus,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import AliasBinding, Attribute, DiscoursePosition, Self
from echotales.core.readset import EpistemicLeakageValidator
from echotales.core.representation import EpistemicState
from echotales.core.state import compile_generation_state
from echotales.core.store import Store

NID = "tn"
PAST = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)


def _pos(c: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=c)


def _world() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    s.add_self(Self(id="hero", novel_id=NID, canonical_label="Aveline", first_attested_pos=_pos(1), status=EntityStatus.CONFIRMED))
    for key, val, ch in (("scar", "a scar on the left cheek", 3), ("secret_heir", "the lost heir of Marrow", 10)):
        s.add_attribute(NID, Attribute(target_kind=TargetKind.SELF, target_id="hero", key=key, value=val, interval=PAST,
                                       learned_at_pos=_pos(ch), observer_id=OBSERVER_READER, truth_status=TruthStatus.TRUE))
    s.add_alias_binding(NID, AliasBinding(alias="Duskwalker", alias_type=AliasType.RIGID_NAME, target_kind=TargetKind.SELF,
                                          target_id="hero", interval=PAST, learned_at_pos=_pos(12), observer_id=OBSERVER_READER))
    s.add_epistemic_state(NID, EpistemicState(agent_id="hero", attitude=Attitude.BELIEVES, proposition_ref="the miller is loyal",
                                              learned_at=_pos(2)))
    s.conn.commit()
    return s


def test_reader_state_excludes_facts_learned_after_the_knowledge_position() -> None:
    s = _world()
    early = compile_generation_state(s, NID, ["hero"], position=5.0, observer_id=OBSERVER_READER, knowledge_pos=_pos(5))
    text = " ".join(early.allowed_facts)
    assert "scar" in text
    assert "secret_heir" not in text and "Duskwalker" not in text
    late = compile_generation_state(s, NID, ["hero"], position=5.0, observer_id=OBSERVER_READER, knowledge_pos=_pos(15))
    assert "secret_heir" in " ".join(late.allowed_facts) and "Duskwalker" in " ".join(late.allowed_facts)


def test_validator_flags_a_prompt_that_leaks_a_later_fact() -> None:
    s = _world()
    st = compile_generation_state(s, NID, ["hero"], position=5.0, observer_id=OBSERVER_READER, knowledge_pos=_pos(5))
    v = EpistemicLeakageValidator()
    assert not v.validate(st, "Aveline, the Duskwalker, rides out").is_valid
    assert v.validate(st, "Aveline rides out under a grey sky").is_valid


def test_a_characters_belief_never_enters_reader_state() -> None:
    s = _world()
    st = compile_generation_state(s, NID, ["hero"], position=5.0, observer_id=OBSERVER_READER, knowledge_pos=_pos(15))
    assert "miller" not in " ".join(st.allowed_facts) + " ".join(str(t.self_attributes) for t in st.targets)
