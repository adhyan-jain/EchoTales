"""TTS backends behind one interface.

Same shape as `llm/` (`base` protocol, `stub`, then real backends), and for
the same reason: the pipeline should name a *capability*, never a vendor, so
swapping engines is a config change rather than a rewrite.

**Engine choice, and why.** Chatterbox (Resemble AI) is the default:

- **MIT licensed.** XTTS-v2 is the better-known cloner and `4b` originally
  proposed it, but it ships under Coqui's CPML -- non-commercial only, from a
  company that has since shut down. Chatterbox closes most of the cloning gap
  without putting a licence ceiling on the project, so a later commercial
  decision is not a re-architecture.
- **It has an explicit emotion dial** (`exaggeration`), which XTTS does not.
  Emotion is a stated requirement here, and a model that exposes it beats one
  where it must be faked through reference-clip selection.
- **~5-second cloning** from a reference clip, which is exactly what the VCTK
  voice bank provides (`voice/bank.py`).

The `turbo` variant is the default model because of the hardware constraint
in HANDOFF Section 3: 8 GB of VRAM, and no stage may share the GPU with another
resident model. Turbo is ~350M parameters against the base model's 0.5B.
**`ollama serve` must not be resident when synthesis runs** -- that is the
same non-negotiable that governs the LLM stages, applied to this one.

`StubEngine` is not a toy: it is what makes the whole voice path testable
without a GPU, and it writes real (silent) WAV files so downstream code that
opens, measures or concatenates them is exercised for real.
"""

from __future__ import annotations

import contextlib
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

DEFAULT_NARRATOR_REF = "p360"
DEFAULT_EXAGGERATION = 1.1
DEFAULT_CFG_WEIGHT = 0.5
P360_HF_REPO = "kyutai/tts-voices"
P360_HF_FILENAME = "vctk/p360_023_enhanced.wav"
P360_CUT_SECONDS = 8.60


def resolve_p360_reference(cache_dir: Path | None = None) -> Path:
    """Return the 8.60s VCTK p360 narrator reference WAV in a gitignored cache, downloading if absent."""
    import soundfile as sf
    from echotales.pipeline import paths
    from huggingface_hub import hf_hub_download

    target_dir = cache_dir if cache_dir is not None else paths.CACHE_DIR / "voices"
    cached = target_dir / "p360_023_enhanced_8s60.wav"
    if cached.is_file():
        return cached
    src = Path(hf_hub_download(repo_id=P360_HF_REPO, filename=P360_HF_FILENAME))
    x, sr = sf.read(str(src), dtype="float32", always_2d=False)
    cut_frames = int(P360_CUT_SECONDS * sr)
    trimmed = x[:cut_frames]
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = cached.with_suffix(".tmp.wav")
    sf.write(str(tmp), trimmed, sr, subtype="PCM_16")
    tmp.replace(cached)
    return cached


@dataclass(slots=True)
class SynthesisRequest:
    """One line to render."""

    text: str
    out_path: Path
    reference_clip: Path | None = None
    exaggeration: float = DEFAULT_EXAGGERATION
    cfg_weight: float = DEFAULT_CFG_WEIGHT
    #: Turbo-only delivery tokens, written into the text. A style token ("[angry]") goes on every chunk, a
    #: non-verbal one ("[laugh]") on the first. The original model has no tags and would read them aloud.
    style_tag: str = ""
    nonverbal_tag: str = ""
    seed: int | None = None


#: The Turbo tokenizer's added tokens (`added_tokens.json` of the weights, 19 entries) minus the two the audit found
#: unusable. A bracketed tag outside this set is plain text to the model: [sob] and [scream] were read aloud 2 of 2
#: (data/diagnostic/G_audio_results.md, non-verbal tag table); of the 6 valid tags tested none was spoken.
TURBO_TAGS = frozenset({
    "[angry]", "[fear]", "[happy]", "[sarcastic]", "[surprised]", "[whispering]", "[crying]", "[dramatic]",
    "[narration]", "[laugh]", "[chuckle]", "[sigh]", "[gasp]", "[cough]", "[groan]", "[sniff]", "[shush]",
    "[clear throat]",
})


def sanitise_turbo_tags(tag: str) -> str:
    """`tag` if Turbo has a token for it, else empty, so an unknown tag is dropped instead of spoken."""
    return tag if tag in TURBO_TAGS else ""


class TTSEngine(Protocol):
    """What the pipeline needs from a TTS backend."""

    name: str
    sample_rate: int

    def synthesize(self, request: SynthesisRequest) -> Path:
        """Render one line to `request.out_path` and return it."""
        ...


@dataclass(slots=True)
class StubEngine:
    """Writes real, silent WAV files of a plausible duration.

    Deliberately not a no-op. Downstream code opens these files, reads their
    duration and concatenates them; a stub that wrote nothing would leave all
    of that untested and would let a broken path pass CI. Duration is derived
    from the text so a manifest built against the stub has realistic
    timings.
    """

    name: str = "stub"
    sample_rate: int = 24000
    #: Average speaking rate. 150 wpm is a normal audiobook narration pace.
    words_per_minute: float = 150.0

    def synthesize(self, request: SynthesisRequest) -> Path:
        words = max(1, len(request.text.split()))
        seconds = max(0.3, words / self.words_per_minute * 60.0)
        frames = int(seconds * self.sample_rate)

        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(request.out_path), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(self.sample_rate)
            fh.writeframes(struct.pack("<h", 0) * frames)
        return request.out_path


@dataclass(slots=True)
class ChatterboxEngine:
    """Resemble AI Chatterbox, loaded lazily.

    Import and model load happen on first use, never at construction, so that
    merely selecting this backend in config does not pull ~2 GB of weights
    onto the GPU during an unrelated pipeline stage.
    """

    name: str = "chatterbox"
    sample_rate: int = 24000
    #: "turbo" or "original"; empty follows `voice.model` in config.json. It was declared but never read, so the
    #: original model loaded whatever was configured (J_root_causes_and_plan.md section 3).
    model_id: str = ""
    device: str = "cuda"
    default_reference: str | Path | None = DEFAULT_NARRATOR_REF
    default_exaggeration: float = DEFAULT_EXAGGERATION
    default_cfg_weight: float = DEFAULT_CFG_WEIGHT
    _model: object | None = None

    @property
    def variant(self) -> str:
        if self.model_id:
            return self.model_id
        from echotales.pipeline.config import get_settings

        return get_settings().voice_model

    def _load_original(self) -> object:
        from chatterbox.tts import ChatterboxTTS
        from echotales.pipeline.runtime.model_lock import require_model_lock

        artifact = require_model_lock("narrator_default")
        return ChatterboxTTS.from_local(Path(artifact["root"]), self.device)

    def _load_turbo(self) -> object:
        import numpy as np
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        from echotales.pipeline.config import get_settings

        # chatterbox 0.1.7 returns float64 from `norm_loudness` under numpy 2, which the float32 S3 tokenizer rejects
        # (measured crash, scripts/diagnostic/part_g.py).
        if hasattr(ChatterboxTurboTTS, "norm_loudness") and not getattr(ChatterboxTurboTTS, "_echotales_f32", False):
            orig = ChatterboxTurboTTS.norm_loudness
            ChatterboxTurboTTS.norm_loudness = lambda self, w, s, target_lufs=-27: np.asarray(  # type: ignore[method-assign]
                orig(self, w, s, target_lufs), dtype=np.float32
            )
            ChatterboxTurboTTS._echotales_f32 = True  # type: ignore[attr-defined]
        from echotales.pipeline.runtime.model_lock import require_model_lock

        artifact = require_model_lock("narrator_turbo")
        local = get_settings().voice_turbo_dir or artifact["root"]
        if Path(local).resolve() != Path(artifact["root"]).resolve():
            raise ValueError("voice_turbo_dir differs from frozen model inventory")
        if local:
            return ChatterboxTurboTTS.from_local(local, self.device)
        return ChatterboxTurboTTS.from_pretrained(device=self.device)

    def _ensure_model(self) -> object:
        if self._model is None:
            from echotales.pipeline.hwaccel import pick_device

            variant = self.variant
            if variant not in ("turbo", "original"):
                raise ValueError(f"voice.model {variant!r} is not one of turbo, original")
            # cuda stays cuda; only a machine with no CUDA at all drops to cpu, instead of dying in the loader.
            self.device = pick_device(self.device)
            self._model = self._load_turbo() if variant == "turbo" else self._load_original()
            self.sample_rate = getattr(self._model, "sr", self.sample_rate)
        return self._model

    def close(self) -> None:
        """Drop the model and return its VRAM. Without it the Studio server kept ~4.9 GB after a voice job and the
        next render job was refused with GPU_BUSY until the process restarted (P&P e2e 2026-11-22)."""
        from echotales.pipeline.hwaccel import free_cuda_cache

        self._model = None
        free_cuda_cache()

    def synthesize(self, request: SynthesisRequest) -> Path:
        import torch
        import torchaudio
        from echotales.pipeline.voice.delivery import split_for_tts, strip_enclosing_quotes

        model = self._ensure_model()
        if request.seed is not None:
            torch.manual_seed(request.seed)
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(request.seed)
        # A literal quote mark makes the model shift register, and inputs past ~300 characters drop trailing
        # words; so the line is unquoted and spoken in sentence-sized pieces joined with a short breath.
        chunks = split_for_tts(strip_enclosing_quotes(request.text)) or [request.text]
        gap = torch.zeros(1, int(self.sample_rate * 0.25))
        parts = []
        turbo = self.variant == "turbo"
        style = sanitise_turbo_tags(request.style_tag) if turbo else ""
        nonverbal = sanitise_turbo_tags(request.nonverbal_tag) if turbo else ""
        if request.reference_clip is not None:
            prompt: str | None = str(request.reference_clip)
        elif self.default_reference == "p360":
            prompt = str(resolve_p360_reference())
        elif self.default_reference is not None:
            prompt = str(self.default_reference)
        else:
            prompt = None
        for i, chunk in enumerate(chunks):
            if turbo:
                # Turbo logs a warning and ignores exaggeration and cfg_weight; its levers are the tag tokens.
                lead = " ".join(t for t in (style, nonverbal if i == 0 else "") if t)
                piece = model.generate(  # type: ignore[attr-defined]
                    f"{lead} {chunk}".strip(), audio_prompt_path=prompt,
                )
            else:
                piece = model.generate(  # type: ignore[attr-defined]
                    chunk,
                    audio_prompt_path=prompt,
                    exaggeration=request.exaggeration,
                    cfg_weight=request.cfg_weight,
                )
            if i:
                parts.append(gap.to(piece.device, piece.dtype))
            parts.append(piece)
        wav = torch.cat(parts, dim=-1)
        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        # **Explicit PCM16, not torchaudio's default.** `model.generate`
        # returns a float32 tensor, and `torchaudio.save` given one with no
        # further hint writes IEEE-float WAV (format tag 3) -- a real,
        # playable file, but not one the stdlib `wave` module can open.
        # Every duration read and every concatenation in this pipeline
        # (`render/timeline.py::read_wav_duration`,
        # `render/compose.py::concatenate_audio`) goes through `wave`, so a
        # float-format file is not a quality difference, it is a hard
        # failure the first time anything downstream touches the file --
        # measured: `wave.Error: unknown format: 3` composing a real
        # chapter, after all 104 lines had already been paid for. Fixed at
        # the write, where it can never recur, rather than teaching every
        # reader about a second WAV format.
        torchaudio.save(
            str(request.out_path), wav, self.sample_rate,
            encoding="PCM_S", bits_per_sample=16,
        )
        return request.out_path


@dataclass(slots=True)
class PocketEngine:
    """Kyutai Pocket TTS (~100M params), CPU-only, loaded lazily.

    Preset voices use the ungated `kyutai/pocket-tts-without-voice-cloning`
    weights. Voice cloning from a `--voice-sample` WAV requires explicit
    `--consent-self` confirmation and the gated `kyutai/pocket-tts` weights.
    """

    name: str = "pocket"
    sample_rate: int = 24000
    voice: str = "alba"
    voice_sample: Path | None = None
    consent_self: bool = False
    device: str = "cpu"
    _model: object | None = None
    _voice_states: dict[str, object] = field(default_factory=dict)

    def _ensure_model(self) -> object:
        if self._model is None:
            from pocket_tts import TTSModel

            self._model = TTSModel.load_model()
            self.sample_rate = getattr(self._model, "sample_rate", self.sample_rate)
        return self._model

    def close(self) -> None:
        self._model = None
        self._voice_states.clear()

    def _voice_state(self, model: object, sample: Path | None) -> object:
        key = f"sample:{sample}" if sample is not None else f"preset:{self.voice}"
        if key not in self._voice_states:
            prompt: object = sample if sample is not None else self.voice
            self._voice_states[key] = model.get_state_for_audio_prompt(prompt)  # type: ignore[attr-defined]
        return self._voice_states[key]

    def synthesize(self, request: SynthesisRequest) -> Path:
        import torch
        from echotales.pipeline.voice.delivery import split_for_tts, strip_enclosing_quotes

        sample = self.voice_sample if self.voice_sample is not None else request.reference_clip
        if sample is not None and not self.consent_self:
            raise ValueError(
                "voice cloning requires explicit --consent-self confirmation "
                "(Kyutai's terms forbid cloning without consent, and EchoTales forbids cloning real voice actors)"
            )

        model = self._ensure_model()
        if sample is not None and not getattr(model, "has_voice_cloning", False):
            raise RuntimeError(
                "Pocket TTS voice-cloning weights (kyutai/pocket-tts) are unavailable; "
                "accept the terms at https://huggingface.co/kyutai/pocket-tts and run `hf auth login`"
            )

        state = self._voice_state(model, sample)
        chunks = split_for_tts(strip_enclosing_quotes(request.text)) or [request.text]
        gap = torch.zeros(int(self.sample_rate * 0.25), dtype=torch.float32)
        parts: list[torch.Tensor] = []
        for i, chunk in enumerate(chunks):
            piece = model.generate_audio(state, chunk)  # type: ignore[attr-defined]
            if piece.ndim > 1:
                piece = piece.squeeze(0)
            if i:
                parts.append(gap)
            parts.append(piece.detach().cpu().to(torch.float32))
        wav = torch.cat(parts, dim=-1) if len(parts) > 1 else parts[0]
        pcm16 = (wav.clamp(-1.0, 1.0) * 32767.0).to(torch.int16).numpy().tobytes()

        request.out_path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(request.out_path), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(self.sample_rate)
            fh.writeframes(pcm16)
        return request.out_path


def release_engine(engine: object) -> None:
    """Free an engine's model if it has something to free; an engine without `close` (stub, hosted) needs nothing."""
    close = getattr(engine, "close", None)
    if callable(close):
        # Best effort: releasing must not hide the job's own result.
        with contextlib.suppress(Exception):
            close()


def get_engine(name: str = "stub", **kwargs: object) -> TTSEngine:
    """Construct a backend by name.

    Unknown names raise rather than silently falling back to the stub: a run
    that quietly produced silent audio because of a typo would look like a
    successful render until someone listened to it.
    """
    from echotales.pipeline import runtime_policy

    runtime_policy.require_provider_allowed("audio", name, block_unknown=False)
    if name == "stub":
        return StubEngine(**kwargs)  # type: ignore[arg-type]
    if name == "chatterbox":
        return ChatterboxEngine(**kwargs)  # type: ignore[arg-type]
    if name == "pocket":
        return PocketEngine(**kwargs)  # type: ignore[arg-type]
    from echotales.pipeline.engines import registry

    raise ValueError(f"unknown TTS engine {name!r}; expected {registry.expected(registry.names('tts'))}")
