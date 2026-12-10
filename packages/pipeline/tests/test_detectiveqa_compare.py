"""Synthetic tests for scripts/eval/detectiveqa_compare.py windowing and the no-leakage rule."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_dir = Path(__file__).resolve().parents[3] / "scripts/eval"
sys.path.insert(0, str(_dir))
_spec = importlib.util.spec_from_file_location("detectiveqa_compare", _dir / "detectiveqa_compare.py")
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)


def test_windows_cover_prefix_paragraph_aligned():
    paras = ["x" * 100] * 50
    w = m.windows(paras, 30, size=1000)
    assert w[0][0] == 1 and w[-1][1] == 30 and all(a[1] + 1 == b[0] for a, b in zip(w, w[1:]))


def test_usable_never_includes_straddling_or_later_window():
    paras = ["x" * 100] * 50
    w = m.windows(paras, 50, size=1000)
    at = w[2][1] - 1  # answer paragraph inside window 2
    u = m.usable(w, at)
    assert u == [0, 1] and all(w[k][1] <= at for k in u)


def test_binom_ci_contains_point():
    lo, hi = m.binom_ci(5, 13)
    assert lo < 5 / 13 < hi
