"""Chatterbox Turbo as the default model, and per-line loudness for its quiet output.

Measured 2026-12-05 on 30 frozen lines (data/diagnostic/G_audio_results.md): Turbo RTF 0.30 vs 0.67, WER 0.032 vs
0.050, 0 clipped lines vs 3, but a median -26.2 LUFS against -19.9. `ChatterboxEngine.model_id` was never read, so the
original model loaded whatever the config said (J_root_causes_and_plan.md section 3).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from echotales.pipeline.config import get_settings
from echotales.pipeline.voice import levels, qa
from echotales.pipeline.voice.engine import ChatterboxEngine, SynthesisRequest, sanitise_turbo_tags
from echotales.pipeline.voice.runner import _line_fingerprint


class _Recorder:
    sr = 24000

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def generate(self, text, **kwargs):
        import torch

        self.calls.append((text, kwargs))
        return torch.zeros(1, 2400, dtype=torch.float32)


def _engine(model_id: str, rec: _Recorder, monkeypatch: pytest.MonkeyPatch) -> ChatterboxEngine:
    monkeypatch.setattr(ChatterboxEngine, "_load_turbo", lambda self: rec)
    monkeypatch.setattr(ChatterboxEngine, "_load_original", lambda self: rec)
    return ChatterboxEngine(model_id=model_id, default_reference=None)


def test_original_is_the_configured_default() -> None:
    assert get_settings().voice_model == "original"
    assert ChatterboxEngine().variant == "original"


def test_the_variant_selects_the_loader(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen: list[str] = []
    monkeypatch.setattr(ChatterboxEngine, "_load_turbo", lambda self: chosen.append("turbo") or _Recorder())
    monkeypatch.setattr(ChatterboxEngine, "_load_original", lambda self: chosen.append("original") or _Recorder())
    ChatterboxEngine(model_id="original")._ensure_model()
    ChatterboxEngine(model_id="turbo")._ensure_model()
    assert chosen == ["original", "turbo"]


def test_an_unknown_variant_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="voice.model"):
        ChatterboxEngine(model_id="turbo2")._ensure_model()


def test_turbo_gets_tags_in_the_text_and_no_ignored_dials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("torchaudio")
    rec = _Recorder()
    eng = _engine("turbo", rec, monkeypatch)
    eng.synthesize(SynthesisRequest(text="Hand it over.", out_path=tmp_path / "a.wav", style_tag="[angry]",
                                    nonverbal_tag="[laugh]"))
    text, kwargs = rec.calls[0]
    assert text == "[angry] [laugh] Hand it over."
    assert "exaggeration" not in kwargs and "cfg_weight" not in kwargs  # Turbo logs a warning and ignores them


def test_original_never_gets_tags_it_would_read_aloud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("torchaudio")
    rec = _Recorder()
    eng = _engine("original", rec, monkeypatch)
    eng.synthesize(SynthesisRequest(text="Hand it over.", out_path=tmp_path / "a.wav", style_tag="[angry]",
                                    nonverbal_tag="[laugh]", exaggeration=0.8, cfg_weight=0.3))
    text, kwargs = rec.calls[0]
    assert text == "Hand it over."
    assert kwargs["exaggeration"] == 0.8 and kwargs["cfg_weight"] == 0.3


def test_tags_the_turbo_tokenizer_lacks_are_dropped() -> None:
    # [sob] and [scream] are plain text to Turbo and were read aloud 2 of 2 (G, non-verbal tag table).
    assert sanitise_turbo_tags("[sob]") == ""
    assert sanitise_turbo_tags("[scream]") == ""
    assert sanitise_turbo_tags("[laugh]") == "[laugh]"
    assert sanitise_turbo_tags("[angry]") == "[angry]"


def test_a_line_synthesised_by_the_other_model_is_not_reused() -> None:
    class S:
        exaggeration, cfg_weight, pitch_semitones, tempo_ratio = 0.5, 0.5, 0.0, 1.0

    a, b = ChatterboxEngine(model_id="turbo"), ChatterboxEngine(model_id="original")
    assert _line_fingerprint(a, "hi", None, S()) != _line_fingerprint(b, "hi", None, S())


def _write(path: Path, level_db: float, spike: float = 0.0, sr: int = 24000) -> Path:
    t = np.arange(sr * 3) / sr
    x = np.sin(2 * np.pi * 180 * t) * (np.sin(2 * np.pi * 3 * t) ** 2)
    x = x / np.sqrt(np.mean(x**2)) * 10 ** (level_db / 20)
    if spike:
        x[sr] = spike
    sf.write(str(path), x.astype(np.float32), sr, subtype="PCM_16")
    return path


def test_a_turbo_level_line_reaches_the_line_target(tmp_path: Path) -> None:
    p = _write(tmp_path / "turbo.wav", level_db=-31.0)  # about -26 LUFS once the speech gating is counted
    before = qa.lufs(*qa.read_mono(p))
    levels.normalise_file(p)
    x, sr = qa.read_mono(p)
    assert before < -24.0
    assert abs(qa.lufs(x, sr) - levels.TARGET_LUFS) <= 0.5


def test_a_line_leaves_a_dB_of_headroom(tmp_path: Path) -> None:
    # 74 of 95 RI lines peaked over -1 dBFS with the old -0.45 dBFS ceiling (J_root_causes_and_plan.md A1).
    p = _write(tmp_path / "peaky.wav", level_db=-24.0, spike=0.9)
    levels.normalise_file(p)
    x, _ = sf.read(str(p), dtype="float32")
    assert 20 * np.log10(np.abs(x).max()) <= -1.0 + 0.01
