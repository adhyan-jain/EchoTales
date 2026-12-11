"""H-pred mechanism and the prefix-leakage guard (RND2 gate R2). Pure CPU, synthetic books."""

import pytest
from echotales.research import hpred as h
from echotales.research.hpred import Book, FutureAccessError
from echotales.research.hpred import NameMention as N


def book(extra_future=()):
    names = [
        N(1, 10, 20, "A", "Mr. Alpha"), N(1, 60, 70, "B", "Miss Beta"),
        N(2, 10, 20, "A", "Mr. Alpha"), N(2, 40, 50, "B", "Miss Beta"),
        N(3, 10, 20, "A", "Alpha"), N(3, 30, 40, "C", "Gamma"),
        N(4, 10, 20, "A", "Alpha"), N(4, 30, 40, "C", "Gamma"),
        *extra_future,
    ]
    return Book(names)


def test_prefix_view_refuses_future_chapters():
    pv = book().prefix(2)
    assert pv.chapter(2)
    with pytest.raises(FutureAccessError):
        pv.chapter(3)


def test_prediction_for_c_plus_1_uses_only_chapters_up_to_c():
    """The R2 leakage test: poison every chapter after c and the prediction must not move."""
    clean = book()
    poison = book([N(t, 5 * k, 5 * k + 3, s, "Mrs. Zed") for t in (3, 4, 9) for k, s in enumerate("ABCA")])
    for c in (1, 2):
        for sid in "ABC":
            a = h.predict(clean.prefix(c), c, 15, "he", sid)
            b = h.predict(poison.prefix(c), c, 15, "he", sid)
            assert a == b


def test_truncated_book_gives_the_same_errors_as_the_full_book():
    full, trunc = book(), Book([n for n in book()._names if n.chapter <= 3])
    for sid in "ABC":
        e1 = h.errors(h.predict(full.prefix(2), 2, 15, "he", sid), full.observed(3))
        e2 = h.errors(h.predict(trunc.prefix(2), 2, 15, "he", sid), trunc.observed(3))
        assert e1 == e2


def test_predictor_cannot_see_the_observation_chapter():
    pred_input = book().prefix(2)
    with pytest.raises(FutureAccessError):
        pred_input.chapter(3)


def test_presence_error_is_zero_when_a_likely_self_shows_up_and_large_when_it_vanishes():
    b = book()
    pred = h.predict(b.prefix(2), 2, 15, "he", "A")
    assert h.errors(pred, b.observed(3))["pres"] == pytest.approx(1 - pred.q_present)
    assert h.errors(pred, [])["pres"] == pytest.approx(pred.q_present)


def test_knowledge_error_counts_strangers_not_confirmed_later():
    b = book()
    # C has never met B before ch3; a mention of C next to B is a stranger claim until ch4 re-confirms it
    pred = h.predict(b.prefix(2), 2, 45, "she", "C")
    assert pred.near == {"A", "B"} and not pred.known_before
    assert h.errors(pred, [])["know"] == 1.0
    assert h.errors(pred, [N(3, 0, 5, "C", "Gamma"), N(3, 10, 15, "B", "Beta")])["know"] == 0.5
    both = [N(3, 0, 5, "C", "Gamma"), N(3, 10, 15, "B", "Beta"), N(3, 20, 25, "A", "Alpha")]
    assert h.errors(pred, both)["know"] == 0.0


def test_designation_conflict_between_mention_gender_and_title_gender():
    b = book()
    pred = h.predict(b.prefix(2), 2, 15, "she", "A")  # A is 'Mr. Alpha' in the prefix
    assert pred.prefix_gender == "M" and pred.mention_gender == "F"
    assert h.errors(pred, [])["des"] == 0.5  # prefix conflict, next chapter silent
    assert h.errors(h.predict(b.prefix(2), 2, 15, "he", "A"), [])["des"] == 0.0


def test_relative_error_needs_a_better_rival_or_beats_neutral():
    top = {"pres": 0.9, "know": 0.9, "des": 0.9}
    good = {"pres": 0.1, "know": 0.1, "des": 0.1}
    assert h.relative_error(top, [good]) == pytest.approx(0.9 - 0.1)
    assert h.relative_error(top, []) == pytest.approx(0.9 - 0.5)
    assert h.relative_error(good, [top]) == pytest.approx(0.1 - 0.5)


def test_auc_matches_hand_value_and_ties():
    assert h.auc([1, 1, 0, 0], [0.9, 0.8, 0.2, 0.1]) == 1.0
    assert h.auc([1, 0, 1, 0], [0.5, 0.5, 0.5, 0.5]) == 0.5
    assert h.auc([1, 1], [0.1, 0.2]) is None


def test_recorded_r2_run_passed_its_own_leakage_check():
    import json
    from pathlib import Path

    f = Path(__file__).resolve().parents[3] / "data/eval/rnd2/r2_hpred.json"
    if not f.exists():
        pytest.skip("r2_hpred.json not produced yet")
    d = json.loads(f.read_text())
    assert d["leakage_test"]["pass"] and d["holdout_touched"] is False and d["dev_only"] is True
