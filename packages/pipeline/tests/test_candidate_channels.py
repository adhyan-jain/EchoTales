"""Synthetic checks for the extra candidate channels (resolve/channels.py)."""

from echotales.pipeline.resolve.channels import (
    ChannelState,
    designation_channel,
    persona_channel,
    proposal_channel,
    recent_channel,
    surface_channel,
    union_topk,
)
from echotales.pipeline.resolve.retrieve import CandidateRetriever


def _world():
    r = CandidateRetriever()
    st = ChannelState()
    for tid, label, ch in (("a", "Elena Marsh", 1), ("b", "Jonas Marsh", 1), ("c", "Pia Vance", 3)):
        r.observe(tid, label, f"{label} spoke in the hall", ch, label=label, confirmed=True)
        st.observe(tid, ch)
    return r, st


def test_designation_reaches_bare_family_name():
    r, _ = _world()
    assert set(designation_channel(r, "Miss Marsh", 5)) == {"a", "b"}
    assert designation_channel(r, "Marsh", 5) == []  # no honorific stripped -> not a designation


def test_recent_most_recent_first_and_bounded():
    r, st = _world()
    assert recent_channel(st, r, 2) == ["c", "b"]


def test_persona_excludes_stale_and_future_entities():
    r, st = _world()
    assert persona_channel(st, r, 7, 5) == []  # nobody active in chapters 5-7
    assert persona_channel(st, r, 3, 5, window=1) == ["c"]


def test_proposal_ranks_by_agreement_and_drops_unknown():
    r, _ = _world()
    assert proposal_channel(r, ["a", "a", "b", None, "zzz"], 5) == ["a", "b"]


def test_surface_and_union():
    r, _ = _world()
    assert "c" in surface_channel(r, "Pia Vance", 3)
    assert union_topk([["a", "b"], ["b", "c"]], 1) == ["a", "b"]
