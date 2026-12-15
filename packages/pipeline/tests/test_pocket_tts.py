"""Tests for the Kyutai Pocket TTS engine (`pocket`), stubbed without model downloads."""

from __future__ import annotations

import sys
import types
import wave
from pathlib import Path

import pytest
from echotales.pipeline import compute
from echotales.pipeline.engines import registry
from echotales.pipeline.voice.engine import SynthesisRequest, get_engine


def _install_fake_pocket_tts(monkeypatch, *, has_voice_cloning: bool = False):
    torch = pytest.importorskip("torch", reason="Pocket TTS engine requires the optional torch runtime")
    calls: list[tuple[str, object]] = []

    class FakeModel:
        def __init__(self) -> None:
            self.sample_rate = 24000
            self.has_voice_cloning = has_voice_cloning

        def get_state_for_audio_prompt(self, prompt: object) -> dict[str, object]:
            calls.append(("prompt", prompt))
            return {"prompt": prompt}

        def generate_audio(self, state: dict[str, object], text: str) -> torch.Tensor:
            calls.append(("generate", (state["prompt"], text)))
            return torch.zeros(2400, dtype=torch.float32)

    class FakeTTSModel:
        @classmethod
        def load_model(cls, *args, **kwargs):
            calls.append(("load", kwargs))
            return FakeModel()

    mod = types.ModuleType("pocket_tts")
    mod.TTSModel = FakeTTSModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pocket_tts", mod)
    return calls


def test_pocket_engine_is_registered_on_cpu() -> None:
    assert "pocket" in registry.names("tts")
    spec = registry.get("tts", "pocket")
    assert spec.where == "cpu"
    assert "CC-BY-4.0" in spec.licence
    assert compute.voice_refusal("pocket") is None


def test_get_engine_returns_pocket_engine() -> None:
    engine = get_engine("pocket", voice="alba")
    assert engine.name == "pocket"
    assert engine.device == "cpu"


def test_pocket_preset_voice_synthesizes_pcm16_wav_without_network(tmp_path: Path, monkeypatch) -> None:
    calls = _install_fake_pocket_tts(monkeypatch, has_voice_cloning=False)
    engine = get_engine("pocket", voice="marius")
    out = tmp_path / "line.wav"
    got = engine.synthesize(SynthesisRequest(text="Hello world.", out_path=out))
    assert got == out
    assert out.is_file()
    with wave.open(str(out), "rb") as fh:
        assert fh.getnchannels() == 1
        assert fh.getsampwidth() == 2
        assert fh.getframerate() == 24000
        assert fh.getnframes() > 0
    assert ("prompt", "marius") in calls


def test_pocket_cloning_requires_consent_self(tmp_path: Path, monkeypatch) -> None:
    calls = _install_fake_pocket_tts(monkeypatch, has_voice_cloning=True)
    sample = tmp_path / "me.wav"
    sample.write_bytes(b"RIFF")

    engine = get_engine("pocket", voice_sample=sample, consent_self=False)
    with pytest.raises(ValueError, match="--consent-self"):
        engine.synthesize(SynthesisRequest(text="Test.", out_path=tmp_path / "out.wav"))

    engine2 = get_engine("pocket", consent_self=False)
    with pytest.raises(ValueError, match="--consent-self"):
        engine2.synthesize(SynthesisRequest(text="Test.", out_path=tmp_path / "out2.wav", reference_clip=sample))

    assert calls == []


def test_pocket_cloning_fails_clearly_when_gated_weights_unavailable(tmp_path: Path, monkeypatch) -> None:
    _install_fake_pocket_tts(monkeypatch, has_voice_cloning=False)
    sample = tmp_path / "me.wav"
    sample.write_bytes(b"RIFF")

    engine = get_engine("pocket", voice_sample=sample, consent_self=True)
    with pytest.raises(RuntimeError) as exc:
        engine.synthesize(SynthesisRequest(text="Test.", out_path=tmp_path / "out.wav"))
    msg = str(exc.value)
    assert "huggingface.co/kyutai/pocket-tts" in msg
    assert "hf auth login" in msg


def test_pocket_cloning_succeeds_when_consent_and_weights_present(tmp_path: Path, monkeypatch) -> None:
    calls = _install_fake_pocket_tts(monkeypatch, has_voice_cloning=True)
    sample = tmp_path / "me.wav"
    sample.write_bytes(b"RIFF")

    engine = get_engine("pocket", voice_sample=sample, consent_self=True)
    out = tmp_path / "cloned.wav"
    engine.synthesize(SynthesisRequest(text="Hello.", out_path=out))
    assert out.is_file()
    assert ("prompt", sample) in calls


def test_cli_voice_accepts_pocket_and_consent_flags() -> None:
    from echotales.pipeline.cli import build_parser

    parser = build_parser()
    args = parser.parse_args([
        "voice", "--novel", "RI", "--engine", "pocket",
        "--voice", "marius", "--voice-sample", "me.wav", "--consent-self",
    ])
    assert args.engine == "pocket"
    assert args.voice == "marius"
    assert args.voice_sample == Path("me.wav")
    assert args.consent_self is True
