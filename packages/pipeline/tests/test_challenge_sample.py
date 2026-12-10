"""Challenge sheet sampler: strata, determinism, no passage text (synthetic catalogue)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path


def _mod():
    spec = importlib.util.spec_from_file_location("cs", Path(__file__).parents[3] / "scripts/eval/challenge_sample.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_build_strata_and_determinism(tmp_path: Path, monkeypatch) -> None:
    m = _mod()
    cats = list(m.LAYER)
    entries = [{"novel": "n", "chapter": float(ch), "category": c, "cue_count": 1 + ch % 3,
                "offsets": [[1, 2, "r"]]} for c in cats for ch in range(1, 40) if (ch + len(c)) % 3]
    cat = tmp_path / "c.json"
    cat.write_text(json.dumps({"categories": cats, "entries": entries,
                               "novels": {"n": {"first_chapter": 1, "last_chapter": 60}}}))
    monkeypatch.setattr(m, "CAT", cat)
    a, b = m.build(300, 3), m.build(300, 3)
    assert a == b
    assert 250 <= len(a) <= 300
    assert {r["stratum"] for r in a} == {"hard", "easy", "negative"}
    assert {r["category"] for r in a} == set(cats)
    assert all(r["cue_count"] == 0 for r in a if r["stratum"] == "negative")
    assert all(set(r) >= {"novel", "chapter", "category", "layer"} and "text" not in r for r in a)
