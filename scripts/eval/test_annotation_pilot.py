"""Pilot scoring on a tiny synthetic example (no datasets, no models)."""

from __future__ import annotations

from scripts.eval.annotation_pilot import candidate_spans, review_effort, score_mentions


def test_scores_a_synthetic_document() -> None:
    gold = {"d": [(0, 4, "A"), (10, 14, "A"), (20, 24, "B")]}
    cands = [
        {"doc": "d", "offset": 0, "surface": "Anna", "identity": "x"},       # exact, linked with next
        {"doc": "d", "offset": 10, "surface": "Anna", "identity": "x"},      # exact
        {"doc": "d", "offset": 20, "surface": "Bobb", "identity": "x"},      # exact span but wrongly linked
        {"doc": "d", "offset": 40, "surface": "Zed", "identity": ""},        # spurious
    ]
    s = score_mentions(gold, candidate_spans(cands, "doc"))
    assert s["gold_mentions"] == 3 and s["candidate_mentions"] == 4
    assert s["mention_strict"]["precision"] == 0.75 and s["mention_strict"]["recall"] == 1.0
    # 3 aligned mentions: system links all 3 pairs, gold has 1 pair (A-A), only that one is correct
    assert s["link"]["pairs_candidate"] == 3 and s["link"]["pairs_gold_among_aligned"] == 1
    assert s["link"]["precision"] == 1 / 3 and s["link"]["recall"] == 1.0


def test_review_effort_counts_edits_and_time() -> None:
    recs = [
        {"status": "human_verified", "review": {"seconds_on_item": 2, "edit_diff": {}}},
        {"status": "human_verified", "review": {"seconds_on_item": 10, "edit_diff": {"identity": ["a", "b"], "kind": [1, 2]}}},
        {"status": "rejected_machine", "review": {"seconds_on_item": 3, "edit_diff": {}}},
        {"status": "machine_candidate"},
    ]
    e = review_effort(recs)
    assert (e["reviewed"], e["approved_unchanged"], e["corrected"], e["rejected"]) == (3, 1, 1, 1)
    assert e["seconds_total"] == 15 and e["edits_per_100_records"] == round(100 * 2 / 3, 1)
    assert review_effort([])["reviewed"] == 0
