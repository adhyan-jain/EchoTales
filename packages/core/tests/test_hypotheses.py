"""Phase I: hypotheses, top-k bound, promotion with projection support (replan "Canonical projection only via promotion gates")."""

from __future__ import annotations

import pytest
from echotales.core.enums import AliasType, EntityStatus, HypothesisStatus, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import AliasBinding, DiscoursePosition, Self
from echotales.core.representation import HYPOTHESIS_TOP_K, Hypothesis
from echotales.core.store import Store

NID = "tn"


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    for sid in ("m", "c1", "c2", "c3", "c4"):
        s.add_self(Self(id=sid, novel_id=NID, canonical_label=sid, first_attested_pos=DiscoursePosition(chapter=1),
                        status=EntityStatus.CONFIRMED))
    return s


def _h(hid: str, cand: str, score: float, **kw: object) -> Hypothesis:
    return Hypothesis(id=hid, novel_id=NID, kind="mention_link", subject_id="m", candidate_id=cand, score=score,
                      created_pos=DiscoursePosition(chapter=2), **kw)  # type: ignore[arg-type]


def test_store_keeps_at_most_three_active_per_kind_and_subject() -> None:
    s = _store()
    assert HYPOTHESIS_TOP_K == 3
    for i, sc in enumerate((0.2, 0.9, 0.5, 0.7)):
        s.add_hypothesis(_h(f"h{i}", f"c{i}", sc))
    active = s.list_hypotheses(NID, subject_id="m", status=HypothesisStatus.ACTIVE)
    assert [h.id for h in active] == ["h1", "h3", "h2"]  # best three by score
    assert s.get_hypothesis("h0").status is HypothesisStatus.SUPERSEDED  # demoted, still on record
    # A later revision that lifts the loser re-applies the bound rather than exceeding it.
    s.set_hypothesis_status("h0", HypothesisStatus.ACTIVE)
    assert len(s.list_hypotheses(NID, subject_id="m", status=HypothesisStatus.ACTIVE)) == 3
    s.revise_hypothesis("h2", score=0.99, at=DiscoursePosition(chapter=3))
    assert len(s.list_hypotheses(NID, subject_id="m", status=HypothesisStatus.ACTIVE)) == 3


def test_other_subjects_do_not_share_the_bound() -> None:
    s = _store()
    for i in range(3):
        s.add_hypothesis(_h(f"a{i}", f"c{i}", 0.5))
        s.add_hypothesis(Hypothesis(id=f"b{i}", novel_id=NID, kind="mention_link", subject_id="m2", candidate_id="c1",
                                    score=0.5))
    assert len(s.list_hypotheses(NID, status=HypothesisStatus.ACTIVE)) == 6


def test_promotion_writes_canonical_row_via_store_api_and_records_support() -> None:
    s = _store()
    s.add_hypothesis(_h("h1", "c1", 0.9, support=["obs:1", "obs:2"], dependency=["h0"]))
    s.add_hypothesis(_h("h2", "c2", 0.4))
    assert s.all_aliases(NID) == []  # a hypothesis alone writes nothing canonical

    def writer(h: Hypothesis) -> str:
        s.add_alias_binding(
            NID,
            AliasBinding(alias="Quill", alias_type=AliasType.RIGID_NAME, target_kind=TargetKind.SELF,
                         target_id=h.candidate_id,
                         interval=FuzzyInterval(from_lb=1, from_ub=1, to_lb=1, to_ub=float("inf")),
                         learned_at_pos=DiscoursePosition(chapter=2), observer_id="READER"),
        )
        return f"alias:{h.candidate_id}:quill"

    ref = s.promote_hypothesis("h1", writer, DiscoursePosition(chapter=4))
    assert [b.target_id for b in s.all_aliases(NID)] == ["c1"]
    assert s.projection_support_for(ref) == [("h1", "obs:1"), ("h1", "obs:2")]
    assert s.get_hypothesis("h1").status is HypothesisStatus.PROMOTED
    assert s.get_hypothesis("h2").status is HypothesisStatus.SUPERSEDED
    with pytest.raises(ValueError):
        s.promote_hypothesis("h1", writer, DiscoursePosition(chapter=5))


def test_failed_writer_leaves_hypothesis_active() -> None:
    s = _store()
    s.add_hypothesis(_h("h1", "c1", 0.9))

    def boom(h: Hypothesis) -> str:
        raise RuntimeError("gate refused")

    with pytest.raises(RuntimeError):
        s.promote_hypothesis("h1", boom, DiscoursePosition(chapter=4))
    assert s.get_hypothesis("h1").status is HypothesisStatus.ACTIVE
    assert s.projection_support_for("anything") == []
