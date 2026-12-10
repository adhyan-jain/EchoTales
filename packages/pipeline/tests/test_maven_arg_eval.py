"""Synthetic tests for scripts/eval/maven_arg_eval.py scoring: no dataset."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

_p = Path(__file__).resolve().parents[3] / "scripts/eval/maven_arg_eval.py"
_spec = importlib.util.spec_from_file_location("maven_arg_eval", _p)
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

ROLES = {"Agent": {"agent"}, "Patient": {"patient"}}
SPANS = {"m1": (0, 4), "m2": (10, 15), "m3": (30, 35)}


def _cand(*args):
    return SimpleNamespace(args=[SimpleNamespace(role=r, mention_id=i) for r, i in args])


def test_correct_wrong_role_and_unscorable():
    gold = [{"role": "Agent", "start": 0, "end": 4}, {"role": "Patient", "start": 10, "end": 15}]
    c = _cand(("agent", "m1"), ("agent", "m2"), ("goal", "m3"))  # m2 right span, wrong role; goal has no mapping
    s = m.score_event([(c, SPANS)], gold, ROLES)
    assert (s["tp"], s["fp"], s["agnostic_tp"], s["unscorable"]) == (1, 1, 2, 1)
    assert s["gold_scoped"] == 2 and s["gold_hit"] == 1


def test_overlap_is_containment_not_partial():
    assert m.overlaps((2, 4), (0, 6)) and m.overlaps((0, 6), (2, 4)) and not m.overlaps((0, 4), (3, 8))
