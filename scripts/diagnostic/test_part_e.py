"""Pure-function tests for Part E (no GPU, no models)."""

from scripts.diagnostic import part_e as e


def test_ref_summary_counts_and_rates():
    shots = [(0, "CU", 1), (2, "ECU", 1), (4, "INSERT", 0), (6, "MS", 2)]
    s = e.ref_summary(shots, span_s=10.0)
    assert s["shots"] == 4 and s["cuts_per_10s"] == 4.0
    assert s["people"] == {"0": 1, "1": 2, "2+": 1}
    assert s["person_shots"] == 3 and s["person_shots_close"] == 2
    assert s["single_subject_share_of_person_shots"] == 0.67


def test_ref_summary_empty_has_no_division_error():
    assert e.ref_summary([], span_s=10.0)["single_subject_share_of_person_shots"] == 0.0


def test_ref_shot_list_is_consistent_with_report_claims():
    s = e.ref_summary()
    assert s["shots"] == 33 and s["people"]["2+"] == 0
    assert sum(s["types"].values()) == s["shots"]


def test_grammar_arm_meets_its_own_rules_and_control_does_not():
    g, c = e.grammar_stats(e.GRAMMAR), e.grammar_stats(e.CONTROL)
    assert g["n"] == c["n"] == 12
    assert g["single_cu_ms_share"] >= 0.70
    assert g["multi_or_empty_share"] == 0.0  # no two-shot, no crowd group, no empty establishing
    assert c["single_cu_ms_share"] == 0.0


def test_arms_have_matching_beats_and_unique_ids():
    assert [s["beat"] for s in e.GRAMMAR] == [s["beat"] for s in e.CONTROL]
    ids = [s["id"] for s in e.GRAMMAR + e.CONTROL]
    assert len(ids) == len(set(ids))


def test_prompts_have_no_negation_words_and_no_unfilled_braces():
    for s in e.GRAMMAR + e.CONTROL:
        p = e.shot_prompt(s)
        assert "{" not in p
        assert " not " not in p.lower().replace("nobody", "")


def test_pass_counts_unjudged_is_failure_and_na_identity_not_counted():
    sc = [{"id": "a", "kind": "CU", "ident": "PASS", "faces_ok": True}, {"id": "b", "kind": "INSERT", "ident": "N/A", "faces_ok": True},
          {"id": "c", "kind": "CU", "ident": "FAIL", "faces_ok": True}]
    r = e.pass_counts(sc, {"a": [], "b": ["extra_person"]})
    assert r["identity_applicable"] == 2 and r["identity_ok"] == 1
    assert r["pass_all"] == 1  # a only: b has a code, c is unjudged and identity FAIL
    assert r["must_not_show_ok"] == 2
