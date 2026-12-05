"""The chapter master: -16 LUFS integrated, true peak under -1 dBFS, sample rate untouched.

Measured before this existed (data/diagnostic/G5_mix_results.json): the shipped chapter assembly landed at -21.7 LUFS,
and across the diagnostic audit mixes ranged -21.7 to -16.1 LUFS with 148/237 audio labels loudness or clip risk.
`chapter_track(master_loudness=...)` defaulted to off and no caller turned it on.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from echotales.pipeline.voice import qa
from echotales.pipeline.voice.runner import chapter_track
from scipy.signal import resample_poly

SR = 24000


def _speechlike(path: Path, *, level_db: float, seconds: float = 6.0, spike: float = 0.0, seed: int = 0) -> Path:
    """Syllable-rate modulated harmonic tone, scaled to roughly `level_db` RMS, plus one sparse spike (a plosive)."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(SR * seconds)) / SR
    carrier = sum(np.sin(2 * np.pi * f * t) / k for k, f in enumerate((140, 280, 420, 560), 1))
    env = np.clip(np.sin(2 * np.pi * 3.5 * t), 0, None) ** 2
    x = carrier * env + 0.01 * rng.standard_normal(len(t))
    x = x / np.sqrt(np.mean(x**2)) * 10 ** (level_db / 20)
    if spike:
        x[int(SR * 2.1)] = spike
    sf.write(str(path), np.clip(x, -1, 1).astype(np.float32), SR, subtype="PCM_16")
    return path


def _true_peak_db(path: Path) -> float:
    x, sr = sf.read(str(path), dtype="float64")
    return float(20 * np.log10(np.abs(resample_poly(x, 4, 1)).max()))


def test_chapter_track_is_mastered_by_default(tmp_path: Path) -> None:
    quiet = _speechlike(tmp_path / "a.wav", level_db=-30)
    out = chapter_track([quiet, quiet], tmp_path / "chapter.wav")
    x, sr = qa.read_mono(out)
    assert sr == SR  # loudnorm resamples to 192 kHz unless told not to
    assert abs(qa.lufs(x, sr) + 16.0) <= 1.0


def test_a_hot_peaky_chapter_is_brought_under_the_true_peak_ceiling(tmp_path: Path) -> None:
    peaky = _speechlike(tmp_path / "p.wav", level_db=-24, spike=0.99)
    out = chapter_track([peaky], tmp_path / "chapter.wav")
    assert _true_peak_db(out) <= -1.0
    x, sr = qa.read_mono(out)
    assert abs(qa.lufs(x, sr) + 16.0) <= 1.5


def test_a_chapter_already_hot_is_turned_down_not_clipped(tmp_path: Path) -> None:
    hot = _speechlike(tmp_path / "h.wav", level_db=-10)
    out = chapter_track([hot], tmp_path / "chapter.wav")
    assert _true_peak_db(out) <= -1.0
    with wave.open(str(out), "rb") as fh:
        assert fh.getsampwidth() == 2 and fh.getnchannels() == 1


def test_mastering_can_be_switched_off(tmp_path: Path) -> None:
    quiet = _speechlike(tmp_path / "a.wav", level_db=-30)
    out = chapter_track([quiet], tmp_path / "chapter.wav", master_loudness=False)
    x, sr = qa.read_mono(out)
    assert qa.lufs(x, sr) < -25.0


def test_master_target_comes_from_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from echotales.pipeline.voice import export

    monkeypatch.setattr(export, "master_targets", lambda: (-18.0, -1.5))
    quiet = _speechlike(tmp_path / "a.wav", level_db=-30)
    out = chapter_track([quiet], tmp_path / "chapter.wav")
    x, sr = qa.read_mono(out)
    assert abs(qa.lufs(x, sr) + 18.0) <= 1.0
