"""WP12 Part D (R013): every mental-state field the replan names is representable and round-trips through the store.

known_by=KNOWS, believed_by=BELIEVES, suspected_by=SUSPECTS, intended_by=INTENDS, communicated_to=COMMUNICATES +
`communicated_to`, withheld_from=WITHHOLDS + `communicated_to` (the party kept in the dark), learned_at / forgotten_at
are fields. No new column was needed.
"""

from __future__ import annotations

import pytest

from echotales.core.enums import Attitude
from echotales.core.models import DiscoursePosition as P
from echotales.core.representation import EpistemicState
from echotales.core.store import Store

REPLAN_FIELDS = {
    "known_by": Attitude.KNOWS, "believed_by": Attitude.BELIEVES, "suspected_by": Attitude.SUSPECTS,
    "intended_by": Attitude.INTENDS, "communicated_to": Attitude.COMMUNICATES, "withheld_from": Attitude.WITHHOLDS,
}


@pytest.mark.parametrize("name,attitude", REPLAN_FIELDS.items())
def test_each_replan_attitude_round_trips(name: str, attitude: Attitude) -> None:
    s = Store(":memory:")
    s.add_novel("n", "N", "n.epub", "generic")
    other = "agent_b" if attitude in (Attitude.COMMUNICATES, Attitude.WITHHOLDS) else None
    s.add_epistemic_state("n", EpistemicState(agent_id="agent_a", attitude=attitude, proposition_ref="fact:x",
                                              learned_at=P(chapter=3), forgotten_at=P(chapter=9), communicated_to=other))
    (row,) = s.list_epistemic_states("n")
    assert row.attitude is attitude and row.agent_id == "agent_a"
    assert row.learned_at == P(chapter=3) and row.forgotten_at == P(chapter=9)
    assert row.communicated_to == other


def test_learned_at_and_forgotten_at_bound_what_is_held() -> None:
    st = EpistemicState(agent_id="a", attitude=Attitude.KNOWS, proposition_ref="fact:x", learned_at=P(chapter=3), forgotten_at=P(chapter=9))
    assert not st.holds_at(P(chapter=2)) and st.holds_at(P(chapter=5)) and not st.holds_at(P(chapter=9))


def test_attitude_enum_covers_all_eight_replan_fields() -> None:
    assert {"KNOWS", "BELIEVES", "SUSPECTS", "INTENDS", "COMMUNICATES", "WITHHOLDS", "LEARNS", "FORGETS"} <= {a.value for a in Attitude}
    assert {"learned_at", "forgotten_at"} <= set(EpistemicState.model_fields)
