"""Tests for the VCTK p360 ex11 default narrator and config defaults (stubbed, no GPU/network)."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from echotales.pipeline.config import get_settings
from echotales.pipeline.voice import levels
from echotales.pipeline.voice.bank import BankVoice, VoiceBank
from echotales.pipeline.voice.engine import (
    ChatterboxEngine,
    SynthesisRequest,
    resolve_p360_reference,
)
from echotales.pipeline.voice.runner import _narrator_voice


class _Recorder:
    sr = 24000

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def generate(self, text: str, **kwargs):
        import torch

        self.calls.append((text, kwargs))
        return torch.zeros(1, 2400, dtype=torch.float32)


def test_default_narrator_settings_match_ex11() -> None:
    s = get_settings()
    assert s.voice_narrator == "p360"
    assert s.voice_model == "original"
    assert s.voice_exaggeration == pytest.approx(1.1)
    assert s.voice_cfg_weight == pytest.approx(0.5)


def test_config_json_example_has_p360_ex11_voice_defaults() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    raw = json.loads((repo_root / "config.json.example").read_text(encoding="utf-8"))
    voice = raw["voice"]
    assert voice["narrator"] == "p360"
    assert voice["model"] == "original"
    assert voice["exaggeration"] == pytest.approx(1.1)
    assert voice["cfg_weight"] == pytest.approx(0.5)


def test_chatterbox_engine_defaults_and_synthesis_uses_p360_ex11(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("torchaudio")
    ref_wav = tmp_path / "p360_cut.wav"
    ref_wav.write_bytes(b"RIFF")
    rec = _Recorder()
    monkeypatch.setattr(ChatterboxEngine, "_load_original", lambda self: rec)
    monkeypatch.setattr("echotales.pipeline.voice.engine.resolve_p360_reference", lambda cache_dir=None: ref_wav)

    eng = ChatterboxEngine()
    assert eng.variant == "original"
    assert eng.default_reference == "p360"
    assert eng.default_exaggeration == pytest.approx(1.1)
    assert eng.default_cfg_weight == pytest.approx(0.5)

    req = SynthesisRequest(text="The rain had stopped by morning.", out_path=tmp_path / "line.wav")
    assert req.exaggeration == pytest.approx(1.1)
    assert req.cfg_weight == pytest.approx(0.5)

    eng.synthesize(req)
    assert len(rec.calls) == 1
    _, kwargs = rec.calls[0]
    assert kwargs["audio_prompt_path"] == str(ref_wav)
    assert kwargs["exaggeration"] == pytest.approx(1.1)
    assert kwargs["cfg_weight"] == pytest.approx(0.5)


def test_resolve_p360_reference_downloads_cuts_to_8s60_and_caches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sr = 32000
    src_wav = tmp_path / "hf_p360_023_enhanced.wav"
    samples = np.zeros(int(11.74 * sr), dtype=np.float32)
    sf.write(str(src_wav), samples, sr, subtype="PCM_16")

    calls: list[tuple[str, str]] = []

    def fake_download(*, repo_id: str, filename: str) -> str:
        calls.append((repo_id, filename))
        return str(src_wav)

    try:
        import huggingface_hub  # noqa: F401
        monkeypatch.setattr("huggingface_hub.hf_hub_download", fake_download)
    except ImportError:
        import sys
        from types import SimpleNamespace

        monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(hf_hub_download=fake_download))

    cache_dir = tmp_path / "cache"
    out1 = resolve_p360_reference(cache_dir=cache_dir)
    assert out1.is_file()
    assert len(calls) == 1
    assert calls[0] == ("kyutai/tts-voices", "vctk/p360_023_enhanced.wav")

    with wave.open(str(out1), "rb") as fh:
        assert fh.getframerate() == sr
        assert fh.getnframes() == int(8.60 * sr)

    out2 = resolve_p360_reference(cache_dir=cache_dir)
    assert out2 == out1
    assert len(calls) == 1


def test_narrator_voice_accepts_p360_without_warning(capsys: pytest.CaptureFixture[str]) -> None:
    bank = VoiceBank([BankVoice("hifitts9136", "male", 35, "english", "narrator")])
    assert _narrator_voice(bank, "p360") == "p360"
    assert capsys.readouterr().out == ""


class _SeededStubEngine:
    name = "stub_seeded"
    sample_rate = 24000

    def __init__(self, values: list[float]) -> None:
        self.values = values
        self.seeds: list[int | None] = []

    def synthesize(self, request: SynthesisRequest) -> Path:
        idx = len(self.seeds)
        self.seeds.append(request.seed)
        val = self.values[idx]
        t = np.arange(self.sample_rate * 2) / self.sample_rate
        wav = (np.sin(2 * np.pi * 220 * t) * val).astype(np.float32)
        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(request.out_path), wav, self.sample_rate, subtype="PCM_16")
        return request.out_path


def test_wer_guard_retries_with_new_seed_and_passes(tmp_path: Path) -> None:
    assert pytest.approx(0.15) == levels.WER_RETRY_THRESHOLD
    eng = _SeededStubEngine([0.1, 0.5])
    transcripts = ["completely wrong words here", "The rain had stopped"]
    calls = 0

    def fake_transcribe(path: Path) -> str:
        nonlocal calls
        out = transcripts[calls]
        calls += 1
        return out

    out_path = tmp_path / "line.wav"
    res = levels.synthesize_checked(
        eng,  # type: ignore[arg-type]
        SynthesisRequest(text="The rain had stopped", out_path=out_path, seed=100),
        transcribe_line=fake_transcribe,
    )
    assert res.retries == 1
    assert res.gave_up is False
    assert res.wer == pytest.approx(0.0)
    assert len(eng.seeds) == 2
    assert eng.seeds[0] != eng.seeds[1]
    x, _ = sf.read(str(out_path), dtype="float32")
    assert np.abs(x).max() == pytest.approx(0.5, abs=0.02)


def test_wer_guard_caps_at_two_retries_keeps_best_take_and_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    eng = _SeededStubEngine([0.1, 0.4, 0.8])
    # Ref has 4 words ("one two three four"):
    # take 0 -> 2/4 = 0.50; take 1 -> 1/4 = 0.25 (best); take 2 -> 3/4 = 0.75
    transcripts = ["one two foo bar", "one two three bar", "foo bar baz qux"]
    calls = 0

    def fake_transcribe(path: Path) -> str:
        nonlocal calls
        out = transcripts[calls]
        calls += 1
        return out

    out_path = tmp_path / "line.wav"
    with caplog.at_level("INFO", logger="echotales.pipeline.voice.levels"):
        res = levels.synthesize_checked(
            eng,  # type: ignore[arg-type]
            SynthesisRequest(text="one two three four", out_path=out_path, seed=7),
            transcribe_line=fake_transcribe,
        )
    assert res.retries == 2
    assert res.gave_up is True
    assert res.wer == pytest.approx(0.25)
    assert len(set(eng.seeds)) == 3
    x, _ = sf.read(str(out_path), dtype="float32")
    assert np.abs(x).max() == pytest.approx(0.4, abs=0.02)
    assert any("WER" in rec.message or "wer" in rec.message.lower() for rec in caplog.records)


def test_vctk_p360_attribution_present_in_credits_files() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    for name in ("THIRD_PARTY_LICENSES.md", "NOTICE"):
        text = (repo_root / name).read_text(encoding="utf-8")
        assert "p360" in text, name
        assert "VCTK" in text, name
        assert "CC BY 4.0" in text, name
