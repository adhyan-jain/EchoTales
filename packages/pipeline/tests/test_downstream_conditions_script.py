"""Phase P: the four-condition harness orders leaks as designed (skipped when the scratch P&P dev DB is absent)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not (ROOT / "data/scratch/final/dev.db").exists(), reason="scratch dev.db not present")


def test_evidence_aware_condition_has_no_frame_or_spoiler_leaks(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location("downstream_conditions", ROOT / "scripts/eval/downstream_conditions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    monkeypatch.setattr(mod, "SCRATCH", tmp_path)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    (tmp_path / "data/eval/replan").mkdir(parents=True)
    mod.main()
    import json

    agg = json.loads((tmp_path / "data/eval/replan/downstream_conditions.json").read_text())["aggregate"]
    ev, cur, flat = agg["evidence_aware_state_of"], agg["current_state_of"], agg["flat_dossier"]
    assert ev["frame_leaks"].startswith("0/") and cur["frame_leaks"] != ev["frame_leaks"]
    assert ev["spoiler_leaks_real_alias"] == 0 and flat["spoiler_leaks_real_alias"] > 0
    assert ev["forbidden_additions"] == 0 and flat["forbidden_additions"] > 0
