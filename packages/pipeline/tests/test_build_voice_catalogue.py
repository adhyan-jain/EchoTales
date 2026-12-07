"""Tests for scripts/maintenance/build_voice_catalogue.py."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "maintenance"))

import build_voice_catalogue as bvc  # noqa: E402


def _write_tone(path: Path, seconds: float, freq: float = 180.0, amp: float = 0.2, sr: int = 16000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(sr * seconds)) / sr
    sf.write(str(path), (amp * np.sin(2 * np.pi * freq * t)).astype("float32"), sr)
    return path


def test_age_to_band() -> None:
    assert bvc.age_to_band(20.0) == "young"
    assert bvc.age_to_band(35.0) == "adult"
    assert bvc.age_to_band(65.0) == "old"


def test_cap_accents_limits_non_us_to_ten_percent() -> None:
    entries = [{"id": f"us{i}", "accent": "us", "acting_range": 5.0} for i in range(9)]
    entries += [{"id": f"uk{i}", "accent": "england", "acting_range": float(i)} for i in range(5)]
    kept = bvc.cap_accents(entries, max_other_ratio=0.10)
    assert len(kept) == 10
    other = [e for e in kept if e["accent"] == "england"]
    assert len(other) == 1
    assert other[0]["id"] == "uk4"


def test_build_reference_clip_concatenates_short_clips_to_6_to_10s(tmp_path: Path) -> None:
    clips = [
        _write_tone(tmp_path / f"c{i}.wav", 2.5, freq=160.0 + i * 20)
        for i in range(4)
    ]
    out = bvc.build_reference_clip(clips, tmp_path / "ref.wav")
    info = sf.info(str(out))
    assert 6.0 <= info.duration <= 10.0
    assert info.samplerate == 24000


def test_compute_acting_range_higher_for_varied_pitch_and_energy(tmp_path: Path) -> None:
    flat = [
        _write_tone(tmp_path / f"flat{i}.wav", 1.5, freq=150.0, amp=0.15)
        for i in range(3)
    ]
    expressive = [
        _write_tone(tmp_path / "exp0.wav", 1.5, freq=120.0, amp=0.05),
        _write_tone(tmp_path / "exp1.wav", 1.5, freq=260.0, amp=0.35),
        _write_tone(tmp_path / "exp2.wav", 1.5, freq=180.0, amp=0.15),
    ]
    assert bvc.compute_acting_range(expressive) > bvc.compute_acting_range(flat)
