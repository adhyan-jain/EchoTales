"""Per-line fixes applied while a chapter is voiced: one loudness target, and re-synthesis of a take that is
plainly the wrong length for its text.

Both exist because the first measurement of a real chapter (Lord of the Mysteries ch7, EVOLUTION audio-QA section)
found them: per-voice mean loudness spread over 18 LU (a quiet reference clip gave a character -37 LUFS beside a
-21 LUFS narrator), and a few lines that a speech recogniser heard as "No problem. No problem." or as a one-word line
plus an invented tail. The earlier note in `export.py` that per-line normalisation flattens emotion is true of lines
from *one* voice; the 18 LU was between voices, from reference-clip level, not from delivery.
"""

from __future__ import annotations

import logging
import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
from echotales.pipeline.voice import qa
from echotales.pipeline.voice.engine import SynthesisRequest, TTSEngine

logger = logging.getLogger(__name__)

#: Where each line lands. The M4B step later takes the whole book to -18 LUFS, so this is relative headroom.
TARGET_LUFS = -20.0
MAX_GAIN_DB = 18.0
#: Peak ceiling after gain (-1 dBFS); a line that would exceed it is given less gain, not clipped. It was 0.95
#: (-0.45 dBFS) and 74 of 95 RI lines still peaked over -1 dBFS (data/diagnostic/J_root_causes_and_plan.md A1).
PEAK_CEILING = 10 ** (-1.0 / 20)
#: Typical Chatterbox speech rate (characters per second of speech) in the first measurement; a retry is judged by
#: distance from it.
EXPECTED_CPS = 16.0
MAX_RETRIES = 2
#: Per-line ASR misread guard threshold, chosen from the 2026-12-08 emotion trial (`SCORES.md`: ex11 mean WER
#: 0.061 across 8 lines of 10-15 words). Catches >=2-word misreads (~0.15+) while ignoring 1-word Whisper quirks.
WER_RETRY_THRESHOLD = 0.15


def normalise_file(path: Path, target_lufs: float = TARGET_LUFS) -> float | None:
    """Rewrite `path` (PCM16) so its integrated loudness is `target_lufs`; return the gain applied in dB.

    A silent file (the stub engine's output) is left alone and returns None.
    """
    import soundfile as sf

    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = x.mean(axis=1)
    current = qa.lufs(mono, sr)
    if current is None:
        return None
    gain_db = max(-MAX_GAIN_DB, min(MAX_GAIN_DB, target_lufs - current))
    peak = float(np.abs(x).max())
    if peak > 0:
        gain_db = min(gain_db, 20 * math.log10(PEAK_CEILING / peak))
    sf.write(str(path), np.clip(x * 10 ** (gain_db / 20), -1.0, 1.0), sr, subtype="PCM_16")
    return gain_db


@dataclass(slots=True)
class TakeResult:
    retries: int = 0
    #: True when the last allowed take was still outside the pace band or above `WER_RETRY_THRESHOLD`.
    gave_up: bool = False
    wer: float | None = None


def whisper_line_transcriber(model_id: str = "openai/whisper-base.en", device: str | None = None) -> Callable[[Path], str]:
    """Lazily loaded single-line Whisper ASR wrapper for the per-line misread guard."""
    asr_holder: list[object] = []

    def _run(path: Path) -> str:
        import librosa
        import torch
        from echotales.pipeline.hwaccel import pick_device
        from transformers import pipeline

        if not asr_holder:
            from echotales.pipeline.runtime.model_lock import require_model_lock

            artifact = require_model_lock("asr_guard")
            if model_id != artifact.get("repo"):
                raise ValueError("ASR model differs from frozen model inventory")
            dev = pick_device(device)
            asr_holder.append(
                pipeline(
                    "automatic-speech-recognition",
                    model=artifact["root"], model_kwargs={"local_files_only": True},
                    device=dev,
                    dtype=torch.float16 if dev.startswith("cuda") else torch.float32,
                )
            )
        asr = asr_holder[0]
        x, sr = qa.read_mono(path)
        y = librosa.resample(x, orig_sr=sr, target_sr=16000) if sr != 16000 else x
        return asr({"raw": y, "sampling_rate": 16000}, chunk_length_s=30)["text"].strip()  # type: ignore[operator]

    def _close() -> None:
        if asr_holder:
            from echotales.pipeline.hwaccel import free_cuda_cache

            asr_holder.clear()
            free_cuda_cache()

    _run.close = _close  # type: ignore[attr-defined]
    return _run


def _pace_error(text: str, path: Path) -> float | None:
    """0 for a line at the expected rate, growing with how far the take is from it; None when it cannot be judged."""
    try:
        x, sr = qa.read_mono(path)
    except Exception:
        return None
    lead, trail = qa.edge_silence(x, sr)
    cps = qa.speech_rate(text, len(x) / sr - lead - trail)
    return None if cps is None else abs(math.log(cps / EXPECTED_CPS))


def _in_band(text: str, path: Path) -> bool | None:
    x, sr = qa.read_mono(path)
    lead, trail = qa.edge_silence(x, sr)
    cps = qa.speech_rate(text, len(x) / sr - lead - trail)
    return None if cps is None else qa.PACE_BAND[0] <= cps <= qa.PACE_BAND[1]


def _score_take(
    text: str,
    path: Path,
    transcribe_line: Callable[[Path], str] | None,
    wer_threshold: float,
) -> tuple[bool, tuple[float, float], float | None]:
    pace_err = _pace_error(text, path)
    pace_ok = pace_err is None or bool(_in_band(text, path))
    wer: float | None = None
    wer_ok = True
    if transcribe_line is not None:
        heard = transcribe_line(path)
        wer = float(qa.compare_text(text, heard)["wer"])
        wer_ok = wer <= wer_threshold
    score = (wer if wer is not None else 0.0, pace_err if pace_err is not None else 0.0)
    return bool(pace_ok and wer_ok), score, wer


def synthesize_checked(
    engine: TTSEngine,
    request: SynthesisRequest,
    *,
    max_retries: int = MAX_RETRIES,
    transcribe_line: Callable[[Path], str] | None = None,
    wer_threshold: float = WER_RETRY_THRESHOLD,
) -> TakeResult:
    """Synthesise, and re-synthesise up to `max_retries` times with a new seed when pace is out of band or ASR WER
    exceeds `wer_threshold`, keeping the best take."""
    engine.synthesize(request)
    path = request.out_path
    ok, best_score, best_wer = _score_take(request.text, path, transcribe_line, wer_threshold)
    result = TakeResult(wer=best_wer)
    if ok:
        return result
    best = path.with_suffix(".best.wav")
    shutil.copyfile(path, best)
    base_seed = request.seed if request.seed is not None else 0
    try:
        for attempt in range(1, max_retries + 1):
            result.retries += 1
            retry_req = replace(request, seed=base_seed + attempt)
            engine.synthesize(retry_req)
            ok, score, wer = _score_take(request.text, path, transcribe_line, wer_threshold)
            if score < best_score:
                best_score = score
                best_wer = wer
                shutil.copyfile(path, best)
            if ok:
                break
        else:
            result.gave_up = True
    finally:
        # Also on an exception from `engine.synthesize`: otherwise the output path kept the failed, possibly
        # half-written retry while the better earlier take was deleted with the temp copy.
        shutil.copyfile(best, path)
        best.unlink(missing_ok=True)
    result.wer = best_wer
    if result.retries:
        log = logger.warning if result.gave_up else logger.info
        log(
            "voice take %s: kept best after %d retries (wer=%s, gave_up=%s)",
            path.name,
            result.retries,
            f"{best_wer:.3f}" if best_wer is not None else "n/a",
            result.gave_up,
        )
    return result
