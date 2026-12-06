"""Step 8 bible validation gate: synthetic text only, so no copyrighted passage is needed to test it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ceiling import bible_gate as bg

CH = {
    "ch1": "The boy wore a plain  grey robe\nand carried a “bronze lantern” through the rain.",
    "ch2": "At dawn the harbour was silent, and a red banner hung over the gate.",
}


def fact(**kw):
    base = {"id": "f1", "kind": "costume", "value": "grey robe", "provenance": "text",
            "evidence": ["plain grey robe and carried"], "chapter": "ch1"}
    base.update(kw)
    return base


def test_quote_found_after_whitespace_case_and_quote_normalisation() -> None:
    r = bg.validate_fact(fact(evidence=['A "bronze lantern" through']), CH)
    assert r.validated and r.reasons == []


def test_quote_absent_from_text_is_vetoed() -> None:
    r = bg.validate_fact(fact(evidence=["a golden crown on his head"]), CH)
    assert not r.validated and "quote_not_in_text" in r.reasons


def test_quote_must_be_in_the_named_chapter() -> None:
    r = bg.validate_fact(fact(evidence=["a red banner hung over"], chapter="ch1"), CH)
    assert not r.validated and "quote_not_in_text" in r.reasons


def test_no_chapter_means_any_supplied_chapter_may_contain_it() -> None:
    r = bg.validate_fact(fact(evidence=["a red banner hung over"], chapter=None), CH)
    assert r.validated


def test_unknown_chapter_is_vetoed_not_silently_widened() -> None:
    r = bg.validate_fact(fact(chapter="ch9"), CH)
    assert not r.validated and "chapter_not_supplied" in r.reasons


def test_missing_or_unknown_provenance_is_vetoed() -> None:
    assert "provenance_missing" in bg.validate_fact(fact(provenance=""), CH).reasons
    assert "provenance_unknown" in bg.validate_fact(fact(provenance="vibes"), CH).reasons


def test_default_provenance_is_never_auto_validated() -> None:
    # A renderer or model prior is not a statement of the text, however well it fits.
    r = bg.validate_fact(fact(provenance="default"), CH)
    assert not r.validated and "provenance_not_verifiable" in r.reasons


def test_owner_provenance_validates_without_a_quote_but_is_labelled() -> None:
    r = bg.validate_fact(fact(provenance="owner", evidence=[]), CH)
    assert r.validated and r.basis == "owner"


def test_text_provenance_needs_a_quote() -> None:
    r = bg.validate_fact(fact(evidence=[]), CH)
    assert not r.validated and "no_evidence_quote" in r.reasons


def test_one_word_quote_is_too_short_to_count() -> None:
    r = bg.validate_fact(fact(evidence=["robe"]), CH)
    assert not r.validated and "quote_too_short" in r.reasons


def test_every_quote_must_be_found_not_just_one() -> None:
    r = bg.validate_fact(fact(evidence=["plain grey robe and carried", "a golden crown on his head"]), CH)
    assert not r.validated


def test_report_counts_with_denominators_and_per_kind() -> None:
    facts = [fact(id="a"), fact(id="b", evidence=["nothing of the sort here"]),
             fact(id="c", kind="location", evidence=["a red banner hung over"], chapter="ch2")]
    rep = bg.validate_bible({"facts": facts}, CH)
    assert (rep.validated, rep.total) == (2, 3)
    assert rep.by_kind == {"costume": (1, 2), "location": (1, 1)}
    assert rep.verdict == "FAIL"
    assert bg.ratio(2, 3) == "2/3 (67%)"


def test_all_validated_passes() -> None:
    rep = bg.validate_bible({"facts": [fact()]}, CH)
    assert rep.verdict == "PASS" and rep.validated == rep.total == 1


def test_zero_over_zero_prints_fail() -> None:
    rep = bg.validate_bible({"facts": []}, CH)
    assert rep.verdict == "FAIL" and bg.ratio(0, 0) == "FAIL(0/0)"
    assert "FAIL(0/0)" in bg.render_summary(rep)


def test_duplicate_fact_ids_are_vetoed() -> None:
    rep = bg.validate_bible({"facts": [fact(id="a"), fact(id="a")]}, CH)
    assert rep.validated == 0 and all("duplicate_id" in r.reasons for r in rep.results)


def test_veto_sheet_lists_only_unverifiable_facts_with_reasons() -> None:
    rep = bg.validate_bible({"facts": [fact(id="ok"), fact(id="bad", evidence=["nothing of the sort here"])]}, CH)
    md = bg.render_veto_sheet(rep)
    assert "bad" in md and "quote_not_in_text" in md
    assert "`ok`" not in md
    assert "1/2" in md


def test_veto_sheet_with_nothing_to_veto_says_so() -> None:
    md = bg.render_veto_sheet(bg.validate_bible({"facts": [fact()]}, CH))
    assert "No facts" in md


def test_malformed_fact_is_vetoed_not_crash() -> None:
    rep = bg.validate_bible({"facts": [{"id": "x"}, "junk"]}, CH)
    assert rep.validated == 0 and rep.total == 2


def test_cli_refuses_output_outside_scratch_and_writes_inside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "scratch").mkdir(parents=True)
    (tmp_path / "bible.json").write_text(json.dumps({"facts": [fact()]}))
    (tmp_path / "ch1.txt").write_text(CH["ch1"])
    base = ["--bible", "bible.json", "--chapter", "ch1.txt"]
    with pytest.raises(SystemExit):
        bg.main([*base, "--out", "docs/results"])
    code = bg.main([*base, "--out", "data/scratch/bible_gate"])
    assert code == 0
    assert (tmp_path / "data/scratch/bible_gate/veto_sheet.md").exists()
    assert json.loads((tmp_path / "data/scratch/bible_gate/report.json").read_text())["verdict"] == "PASS"


def test_cli_exit_code_is_nonzero_on_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "bible.json").write_text(json.dumps({"facts": []}))
    (tmp_path / "ch1.txt").write_text(CH["ch1"])
    assert bg.main(["--bible", "bible.json", "--chapter", "ch1.txt", "--out", "data/scratch/g"]) == 1
