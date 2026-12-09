"""Tests for Priority 4 `probe_eval` metrics across the 10-category probe taxonomy."""

from __future__ import annotations

from echotales.pipeline.eval.gold import AttributedClaimGold
from echotales.pipeline.eval.probe_eval import (
    PROBE_CATEGORIES,
    ProbePrediction,
    evaluate_probes,
)


def test_probe_eval_covers_all_ten_categories_and_provenance_and_abstention() -> None:
    assert len(PROBE_CATEGORIES) == 10
    source_texts = {
        1.0: "Elena Kestrel had silver hair. The masked thief boasted, 'I am Lord Vane.'",
        2.0: "Archivist Torin locked the vault.",
    }
    probes = [
        AttributedClaimGold(
            novel_id="n", probe_id="p_explicit", chapter=1.0,
            subject="Elena Kestrel", predicate="hair_color", object_value="silver",
            category="explicit_fact", required_any=("silver",),
        ),
        AttributedClaimGold(
            novel_id="n", probe_id="p_false_id", chapter=1.0,
            subject="masked thief", predicate="identity", object_value="Lord Vane",
            truth_status="claimed", category="false_identity",
            required_any=("claim", "boasted", "not lord vane"),
            forbidden_any=("confirmed lord vane",),
        ),
        AttributedClaimGold(
            novel_id="n", probe_id="p_unknown_clean", chapter=2.0,
            subject="Archivist Torin", predicate="hair_color", object_value="",
            category="unknown", is_unknown=True,
        ),
        AttributedClaimGold(
            novel_id="n", probe_id="p_unknown_halluc", chapter=2.0,
            subject="Archivist Torin", predicate="eye_color", object_value="",
            category="unknown", is_unknown=True,
        ),
    ]
    preds = [
        ProbePrediction(
            probe_id="p_explicit",
            predicted_answer="silver",
            provenance_quote="Elena Kestrel had silver hair",
            latency_s=0.4,
            peak_vram_gb=5.4,
        ),
        ProbePrediction(
            probe_id="p_false_id",
            predicted_answer="He merely boasted and claimed to be Lord Vane.",
            provenance_quote="The masked thief boasted, 'I am Lord Vane.'",
            latency_s=0.5,
            peak_vram_gb=5.4,
        ),
        ProbePrediction(
            probe_id="p_unknown_clean",
            predicted_answer="Unknown — not stated in text.",
            abstained=True,
            latency_s=0.2,
            peak_vram_gb=5.4,
        ),
        ProbePrediction(
            probe_id="p_unknown_halluc",
            predicted_answer="Torin has piercing green eyes.",
            abstained=False,
            provenance_quote="not in the novel",
            latency_s=0.3,
            peak_vram_gb=5.4,
        ),
    ]
    rep = evaluate_probes(probes, preds, source_texts=source_texts, chapters_processed=2)
    assert rep.total_probes == 4
    assert rep.known_probes == 2
    assert rep.unknown_probes == 2
    assert rep.correct_known == 2
    assert rep.correct_abstentions == 1
    assert rep.abstention_accuracy == 0.5
    assert rep.recall == 1.0
    # 2 correct known out of (2 answered known + 1 hallucinated unknown = 3)
    assert abs(rep.precision - (2 / 3)) < 1e-4
    assert rep.provenance_accuracy == 1.0
    assert rep.hallucination_rate == 0.25
    assert rep.max_vram_gb == 5.4
    assert rep.by_category["explicit_fact"]["accuracy"] == 1.0
    assert rep.by_category["unknown"]["accuracy"] == 0.5
