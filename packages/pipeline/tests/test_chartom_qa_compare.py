"""Synthetic tests for scripts/eval/chartom_qa_compare.py: no ollama, no dataset."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from echotales.core.store import Store

_dir = Path(__file__).resolve().parents[3] / "scripts/eval"
sys.path.insert(0, str(_dir))
_spec = importlib.util.spec_from_file_location("chartom_qa_compare", _dir / "chartom_qa_compare.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

EX = {
    "events": [{"actor": "Anna", "action": "greets her son", "witnesses": ["Karenin"]}],
    "mental_states": [
        {"agent": "Anna", "attitude": "believes", "content": "her son is better than reality"},
        {"agent": "Anna", "attitude": "feels", "content": "disappointment"},
        {"agent": "Levin", "attitude": "intends", "content": "to speak to Kitty"},
    ],
}


def _store():
    s = Store(":memory:")
    s.add_novel("p", "t", "x", "generic")
    ex = m.clean(EX)
    m.write_state(s, "p", ex)
    return s, ex


def test_state_text_binds_named_character_only():
    s, ex = _store()
    txt, n = m.state_text(s, "p", "What does Anna feel?", 1000, m.agent_names(ex))
    assert "disappointment" in txt and "her son is better" in txt and "Levin" not in txt and n >= 3


def test_no_named_agent_gives_zero_rows():
    s, ex = _store()
    _, n = m.state_text(s, "p", "What happens?", 1000, m.agent_names(ex))
    assert n == 0


def test_options_gold_letter_follows_permutation():
    row = {"answer": "right", "misleading_choices": ["x", "y", "z"]}
    opts, gold = m.options_for(row, [2, 0, 3, 1])
    assert opts[m.LETTERS.index(gold)] == "right"


def test_parse_letter():
    assert m.parse_letter("B.") == "B" and m.parse_letter("The answer is C") == "C" and m.parse_letter("") is None


def test_clean_rejects_empty():
    assert m.clean({"events": [], "mental_states": []}) is None
