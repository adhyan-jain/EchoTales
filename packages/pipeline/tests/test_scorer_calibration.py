"""Tests for E2 scorer calibration, balanced fitting, and honorific surface guards."""

from __future__ import annotations

from echotales.core.enums import AliasType, Decision, ReferenceMode, SpanType, TargetKind
from echotales.core.models import Candidate, EvidenceVector, Mention
from echotales.pipeline.resolve.evidence import EvidenceContext, score_evidence
from echotales.pipeline.resolve.gate import ConformalGate
from echotales.pipeline.resolve.retrieve import EntityProfile
from echotales.pipeline.resolve.score import ScoringModel


def _mention(text: str) -> Mention:
    return Mention(
        id="m0",
        novel_id="n",
        segment_id="s0",
        chapter=5.0,
        offset=0,
        block_index=0,
        text=text,
        alias_type=AliasType.RIGID_NAME,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )


def _cand_profile(label: str, aliases: set[str]) -> tuple[Candidate, EntityProfile]:
    cand = Candidate(
        target_id="n:self:c1",
        target_kind=TargetKind.SELF,
        label=label,
        retrieval_score=0.5,
    )
    prof = EntityProfile(
        target_id="n:self:c1",
        target_kind=TargetKind.SELF,
        label=label,
        aliases=set(aliases),
    )
    return cand, prof


def test_default_weights_reach_link_threshold_for_strong_surface_and_context() -> None:
    model = ScoringModel()
    ev = EvidenceVector(
        surface_similarity=0.90,
        context_embedding_similarity=0.65,
        temporal_validity=1.0,
    )
    cand = Candidate(
        target_id="n:self:c1",
        target_kind=TargetKind.SELF,
        label="Basil Hallward",
        retrieval_score=0.5,
        evidence=ev,
    )
    [scored] = model.score_candidates([cand])
    assert scored.probability >= 0.80
    decision = ConformalGate().decide([scored])
    assert decision.decision is Decision.LINK


def test_borderline_surface_coincidence_does_not_stall_in_defer() -> None:
    model = ScoringModel()
    ev = EvidenceVector(
        surface_similarity=0.805,
        context_embedding_similarity=0.20,
        temporal_validity=1.0,
    )
    assert model.probability(ev) < 0.35


def test_context_without_surface_below_floor_remains_new_entity() -> None:
    model = ScoringModel()
    ev = EvidenceVector(
        surface_similarity=0.60,
        context_embedding_similarity=1.0,
        temporal_validity=1.0,
    )
    cand = Candidate(
        target_id="n:self:c1",
        target_kind=TargetKind.SELF,
        label="Some Person",
        retrieval_score=0.5,
        evidence=ev,
    )
    [scored] = model.score_candidates([cand])
    assert scored.probability < 0.35
    decision = ConformalGate().decide([scored])
    assert decision.decision is Decision.NEW


def test_fit_with_class_balance_handles_skewed_candidates() -> None:
    pos = EvidenceVector(surface_similarity=0.91, context_embedding_similarity=0.60, temporal_validity=1.0)
    neg = EvidenceVector(surface_similarity=0.50, context_embedding_similarity=0.40, temporal_validity=1.0)
    examples = [(pos, True)] + [(neg, False)] * 25
    fitted = ScoringModel().fit(examples, epochs=300, learning_rate=0.2, balance_classes=True)
    assert fitted.probability(pos) > 0.70
    assert fitted.probability(neg) < 0.35


def test_score_evidence_blocks_bare_honorific_and_incompatible_titles() -> None:
    ctx = EvidenceContext()
    for query, label, aliases in [
        ("Miss", "Jane", {"Jane", "Miss"}),
        ("Mrs. Hurst", "Mr. Hurst", {"Mr. Hurst"}),
        ("Miss Birch", "Mrs. Birch", {"Mrs. Birch"}),
        ("Miss Lucas", "Lady Lucas", {"Lady Lucas"}),
        ("Miss Lucas", "Miss Lucases", {"Miss Lucases"}),
        ("Mizzle", "Chizzle", {"Chizzle"}),
    ]:
        cand, prof = _cand_profile(label, aliases)
        ev = score_evidence(_mention(query), cand, prof, ctx)
        assert ev.surface_similarity == 0.0, f"expected 0.0 for {query!r} vs {aliases!r}, got {ev.surface_similarity}"

    cand, prof = _cand_profile("Elizabeth Bennet", {"Elizabeth", "Elizabeth Bennet"})
    ev_ok = score_evidence(_mention("Eliza"), cand, prof, ctx)
    assert ev_ok.surface_similarity >= 0.90
