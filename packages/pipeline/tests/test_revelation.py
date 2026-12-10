"""Phase J: apply_revelation repairs by dependency and never rewrites observer beliefs."""

from __future__ import annotations

from echotales.core.enums import (
    Attitude,
    ClaimTruth,
    EntityStatus,
    HypothesisStatus,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition, Self
from echotales.core.representation import EpistemicState, Hypothesis
from echotales.core.store import Store
from echotales.pipeline.resolve.revelation import (
    MAX_COMPONENT,
    Revelation,
    RevelationKind,
    apply_revelation,
)

NID = "tn"
ALWAYS = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)


def _pos(c: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=c)


def _store() -> Store:
    s = Store(":memory:")
    s.add_novel(NID, "T", "x", "generic")
    for sid in ("Veska", "Dorun", "Mirel", "vault"):
        s.add_self(Self(id=sid, novel_id=NID, canonical_label=sid, first_attested_pos=_pos(1), status=EntityStatus.CONFIRMED))
    return s


def _writer(s: Store):
    def w(h: Hypothesis) -> str | None:
        if h.candidate_id == "NONE":
            return None
        a = Attribute(target_kind=TargetKind.SELF, target_id=h.candidate_id, key=h.subject_id, value="v", interval=ALWAYS,
                      learned_at_pos=_pos(2), observer_id="READER", truth_status=TruthStatus.TRUE)
        return f"attr:{s.add_attribute(NID, a)}"
    return w


def _h(hid: str, subj: str, cand: str, *, support: int = 1, status: HypothesisStatus = HypothesisStatus.ACTIVE,
       dep: list[str] | None = None) -> Hypothesis:
    return Hypothesis(id=hid, novel_id=NID, kind="owner", subject_id=subj, candidate_id=cand, score=0.6, status=status,
                      support=[f"{hid}:e{i}" for i in range(support)], dependency=dep or [], created_pos=_pos(2))


def _standing(s: Store) -> set[tuple[str, str]]:
    return {(r["target_id"], r["key"]) for r in s.conn.execute("SELECT target_id,key FROM attribute WHERE retracted_chapter IS NULL")}


def _world() -> Store:
    s = _store()
    s.add_hypothesis(_h("bad", "mark", "Veska"))
    s.add_hypothesis(_h("good", "mark", "Dorun", support=0, status=HypothesisStatus.SUPERSEDED))
    s.add_hypothesis(_h("kid", "scar", "Veska", dep=["bad"]))
    s.add_hypothesis(_h("kid2", "scar", "Dorun", status=HypothesisStatus.SUPERSEDED, dep=["good"]))
    s.add_hypothesis(_h("ctl", "ring", "Mirel", support=2))
    for hid in ("bad", "kid", "ctl"):
        s.promote_hypothesis(hid, _writer(s), _pos(2))
    s.add_epistemic_state(NID, EpistemicState(agent_id="Mirel", attitude=Attitude.BELIEVES, proposition_ref="p", learned_at=_pos(3)))
    return s


def test_repairs_only_dependents_and_keeps_epistemic_rows() -> None:
    s = _world()
    before = _standing(s)
    epi = s.list_epistemic_states(NID)
    res = apply_revelation(s, NID, Revelation(RevelationKind.FALSE_IDENTITY, _pos(9), "ev:x", contradicts=["bad"], supports=["good"]),
                           writers={"owner": _writer(s)})
    assert res.status == "repaired"
    assert _standing(s) == {("Dorun", "mark"), ("Dorun", "scar"), ("Mirel", "ring")}
    assert ("Mirel", "ring") in before  # control row untouched, never retracted
    assert s.get_hypothesis("bad").status is HypothesisStatus.REJECTED
    assert s.get_hypothesis("good").status is HypothesisStatus.PROMOTED
    assert s.list_epistemic_states(NID) == epi


def test_tied_alternatives_defer_instead_of_guessing() -> None:
    s = _world()
    s.add_hypothesis(_h("rival", "mark", "Mirel", support=0, status=HypothesisStatus.SUPERSEDED))
    res = apply_revelation(s, NID, Revelation(RevelationKind.TITLE_HOLDER_CHANGED, _pos(9), "ev:x", contradicts=["bad"], supports=["good"]),
                           writers={"owner": _writer(s)})
    assert ("Veska", "mark") not in _standing(s)  # wrong row gone
    assert ("Dorun", "mark") in _standing(s)  # evidence 1 supports vs 0 for rival passes the margin
    s2 = _world()
    s2.add_hypothesis(_h("rival", "mark", "Mirel", support=1, status=HypothesisStatus.SUPERSEDED))
    r2 = apply_revelation(s2, NID, Revelation(RevelationKind.TITLE_HOLDER_CHANGED, _pos(9), "ev:x", contradicts=["bad"], supports=["good"]),
                          writers={"owner": _writer(s2)})
    assert not any(k == "mark" for _, k in _standing(s2))
    assert r2.deferred_hypotheses and res.status == "repaired"


def test_oversize_component_defers_without_writing() -> None:
    s = _store()
    s.add_hypothesis(_h("root", "mark", "Veska"))
    s.promote_hypothesis("root", _writer(s), _pos(2))
    for i in range(MAX_COMPONENT + 2):
        s.add_hypothesis(_h(f"d{i}", f"f{i}", "Veska", dep=["root"]))
    before = _standing(s)
    res = apply_revelation(s, NID, Revelation(RevelationKind.IDENTITY_REVELATION, _pos(9), "ev:x", contradicts=["root"]),
                           writers={"owner": _writer(s)})
    assert res.status == "deferred" and _standing(s) == before
    assert s.get_hypothesis("root").status is HypothesisStatus.PROMOTED


def test_claim_contradiction_appends_refutation_and_frame_reassignment_projects_nothing() -> None:
    s = _world()
    s.add_hypothesis(_h("memo", "mark", "NONE", support=0, status=HypothesisStatus.SUPERSEDED))
    res = apply_revelation(s, NID, Revelation(RevelationKind.FRAME_REASSIGNED, _pos(9), "ev:x", contradicts=["bad"], supports=["memo"],
                                              target_frame_type="MEMORY"), writers={"owner": _writer(s)})
    assert res.projected_refs == []
    assert ("Veska", "mark") not in _standing(s) and ("Mirel", "ring") in _standing(s)


def test_claim_contradiction_appends_refute_event() -> None:
    from echotales.core.enums import Modality, ObservationKind
    from echotales.core.representation import ClaimObservation

    s = _world()
    s.add_ledger_observation(ClaimObservation(id="cl", novel_id=NID, kind=ObservationKind.CLAIM, chapter_from=2, discourse_pos=_pos(2),
                                              predicate="said", modality=Modality.ASSERTED, extractor="t", extractor_version="1",
                                              source_ref="Veska", applies_to="Dorun", value="x"))
    apply_revelation(s, NID, Revelation(RevelationKind.CLAIM_CONTRADICTED, _pos(9), "ev:x", contradicts=["bad"], claim_id="cl"),
                     writers={"owner": _writer(s)})
    assert s.claim_truth("cl", _pos(10)) is ClaimTruth.REFUTED
    assert s.get_ledger_observation("cl") is not None  # the claim row stays: someone did say it


def test_unknown_contradiction_is_a_noop() -> None:
    s = _world()
    res = apply_revelation(s, NID, Revelation(RevelationKind.IDENTITY_REVELATION, _pos(9), "ev:x", contradicts=["nope"]), writers={})
    assert res.status == "noop"
