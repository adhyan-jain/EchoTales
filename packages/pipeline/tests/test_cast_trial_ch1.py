"""Tests for scripts/maintenance/cast_trial_ch1.py."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "maintenance"))

import cast_trial_ch1 as ct  # noqa: E402


def test_cast_characters_uses_commercial_only_matches_gender_and_no_reuse() -> None:
    speakers = [
        {"character": "A", "gender": "male", "lines": ["hi"]},
        {"character": "B", "gender": "male", "lines": ["yo"]},
        {"character": "C", "gender": "female", "lines": ["hey"]},
    ]
    catalogue = [
        {"id": "nc1", "gender": "male", "commercial_ok": False, "acting_range": 99.0, "source": "ravdess", "accent": "us", "age_band": "adult", "licence": "CC BY-NC-SA 4.0"},
        {"id": "m_low", "gender": "male", "commercial_ok": True, "acting_range": 5.0, "source": "vctk", "accent": "us", "age_band": "young", "licence": "CC BY 4.0"},
        {"id": "m_high", "gender": "male", "commercial_ok": True, "acting_range": 12.0, "source": "cremad", "accent": "us", "age_band": "adult", "licence": "ODbL 1.0"},
        {"id": "f_ok", "gender": "female", "commercial_ok": True, "acting_range": 8.0, "source": "cremad", "accent": "us", "age_band": "young", "licence": "ODbL 1.0"},
    ]
    pairs = ct.cast_characters(speakers, catalogue)
    assert [(s["character"], v["id"]) for s, v in pairs] == [
        ("A", "m_high"),
        ("B", "m_low"),
        ("C", "f_ok"),
    ]


def test_cast_characters_raises_if_no_unused_voice() -> None:
    speakers = [
        {"character": "A", "gender": "female", "lines": ["1"]},
        {"character": "B", "gender": "female", "lines": ["2"]},
    ]
    catalogue = [
        {"id": "f1", "gender": "female", "commercial_ok": True, "acting_range": 8.0},
    ]
    with pytest.raises(RuntimeError):
        ct.cast_characters(speakers, catalogue)
