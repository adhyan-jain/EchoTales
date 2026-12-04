"""Smoke checks for the Part A glass box (no GPU, no ollama; skips if the local data is absent)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.diagnostic import data_audit
from scripts.diagnostic.common import NOVELS, ROOT


def test_help_runs() -> None:
    r = subprocess.run([sys.executable, "-m", "scripts.diagnostic.dump_stages", "--help"], cwd=ROOT, capture_output=True, text=True, check=False)
    assert r.returncode == 0 and "--novel" in r.stdout


def test_zero_denominator_is_fail() -> None:
    assert data_audit.frac(0, 0) == "FAIL (0/0)"
    assert data_audit.frac(1, 2).startswith("1/2")


def test_hit_needs_overlap() -> None:
    assert data_audit.hit("His hair was disheveled and bloody", "disheveled hair")
    assert not data_audit.hit("The sun set", "disheveled hair")


@pytest.mark.parametrize("key", ["ri", "lotm"])
def test_dump_files_exist(key: str) -> None:
    if not Path(NOVELS[key]["db"]).exists():
        pytest.skip("database not present")
    d = ROOT / "data/diagnostic" / f"{key}_ch1"
    if not d.exists():
        pytest.skip("dump not generated")
    for f in ("01_kb_entities.md", "02_scene_breakdowns.md", "03_world_bible.md", "04_storyboard.md", "05_compiled_prompts.md", "06_render_args.json", "07_audio_script.md"):
        assert (d / f).stat().st_size > 0
