"""Synthetic tests for scripts/eval/state_qa_compare.py: no ollama, no OpenToM data."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from echotales.core.store import Store

_p = Path(__file__).resolve().parents[3] / "scripts/eval/state_qa_compare.py"
_spec = importlib.util.spec_from_file_location("state_qa_compare", _p)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

EX = {
    "people": ["Diego", "Amir", "Ruth"],
    "initial": [{"object": "scarf", "place": "basket"}],
    "moves": [{"actor": "Diego", "object": "scarf", "from": "basket", "to": "donation bin", "witnesses": ["Amir"]}],
}


def _store():
    s = Store(":memory:")
    s.add_novel("s1", "t", "x", "generic")
    ex = m.clean_extraction(EX)
    m.write_ledger(s, "s1", ex)
    return s, m.derive_epistemics(s, "s1")


def test_witness_updates_and_absentee_does_not():
    s, people = _store()
    q = "From {}'s perspective, is the scarf in its initial location by the end of the story?"
    assert m.state_answer(s, "s1", people, q.format("Diego")) == "No"
    assert m.state_answer(s, "s1", people, q.format("Amir")) == "No"
    assert m.state_answer(s, "s1", people, q.format("Ruth")) == "Yes"


def test_second_order_and_fullness():
    s, people = _store()
    so = "From Ruth's perspective, does Amir think that the scarf is in its initial location by the end of the story?"
    assert m.state_answer(s, "s1", people, so) == "Yes"  # Ruth did not see the move, assumes nobody updated
    so2 = "From Diego's perspective, does Amir think that the scarf is in its initial location by the end of the story?"
    assert m.state_answer(s, "s1", people, so2) == "No"
    assert m.state_answer(s, "s1", people, "From Diego's perspective, how does basket's fullness change by the end of the story?") == "less full"
    assert m.state_answer(s, "s1", people, "From Diego's perspective, how does donation bin's fullness change by the end of the story?") == "more full"
    assert m.state_answer(s, "s1", people, "From Ruth's perspective, how does basket's fullness change by the end of the story?") == "equally full"
    assert m.state_answer(s, "s1", people, "From Ruth's perspective, how does Amir think basket's fullness would change by the end of the story?") == "equally full"


def test_unmapped_question_returns_none():
    s, people = _store()
    assert m.state_answer(s, "s1", people, "From Diego's perspective, how would scarf's accessibility change by the end of the story?") is None
    assert m.state_answer(s, "s1", people, "From Zed's perspective, is the scarf in its initial location by the end of the story?") is None


def test_ledger_rows_are_mention_bound():
    s, _ = _store()
    mv = [o for o in s.list_ledger_observations("s1") if o.predicate == "move"][0]
    assert {a.role for a in mv.arguments if a.mention_id} == {"actor", "witness"}


def test_clean_extraction_rejects_empty():
    assert m.clean_extraction({"initial": [], "moves": []}) is None
    assert m.clean_extraction(None) is None


def test_parse_option_and_cap():
    assert m.parse_option("The answer is less full.", m.OPTIONS["fullness"]) == "less full"
    assert m.parse_option("maybe", m.OPTIONS["location"]) is None
    assert len(m.cap("word " * 1000)) <= m.EVIDENCE_CHARS


def test_holm_and_permutation():
    assert m.holm([0.01, 0.04]) == [0.02, 0.04]
    units = list(range(30))
    assert m.sign_flip_p(units, [1.0] * 30, n=2000) < 0.01
    assert m.sign_flip_p(units, [1.0, -1.0] * 15, n=2000) > 0.9


def test_kg_evidence_respects_budget():
    t = [("a", "likes", "b" * 50)] * 100
    assert len(m.kg_evidence(t, "likes b")) <= m.EVIDENCE_CHARS + 80
