"""TTS bake-off harness (Part G2). Importable, unit-testable, no model download, no GPU use at import.

Design: an `EngineAdapter` renders one test line to a wav; `run_bakeoff` loops engines x lines and measures each
output with optional metrics. Metrics whose dependency is missing report `None` plus a one-line reason, never a
fake number (diagnostic rule: 0/0 is a FAIL, not a pass). Real adapters are stubs that raise `NotInstalled` until
the owner approves downloads; see G2_tts_candidates.md for the order.

    python scripts/diagnostic/tts_bakeoff.py --engines fake --out data/scratch/bakeoff_fake
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import time
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LINES = ROOT / "data/diagnostic/G2_test_lines.json"
LUFS_RE = re.compile(r"I:\s+(-?[\d.]+)\s+LUFS")


class NotInstalled(RuntimeError):
    """Raised by an adapter whose package or weights are absent; the harness records it and moves on."""


@dataclass
class TestLine:
    __test__ = False  # not a pytest class
    id: str
    category: str
    text: str
    source: str = ""
    breakdown_tone: str | None = None
    nonverbal_tag: str = ""
    is_nonverbal_only: bool = False
    note: str = ""


def load_lines(path: Path = DEFAULT_LINES) -> list[TestLine]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [TestLine(**row) for row in data["lines"]]


class EngineAdapter(Protocol):
    name: str
    supports_tags: bool

    def synthesize(self, line: TestLine, ref_audio: Path | None, out_path: Path) -> Path: ...


def prompt_for(line: TestLine, supports_tags: bool) -> str:
    """Tag-capable engines get the cue prefixed; others get plain text so a tag is never spoken aloud."""
    if line.nonverbal_tag and supports_tags:
        return f"{line.nonverbal_tag} {line.text}"
    return line.text


class _StubAdapter:
    """Placeholder for a real engine. Raises NotInstalled so a run lists what is missing instead of crashing."""

    supports_tags = False
    install_hint = ""

    def __init__(self, name: str, supports_tags: bool, install_hint: str) -> None:
        self.name, self.supports_tags, self.install_hint = name, supports_tags, install_hint

    def synthesize(self, line: TestLine, ref_audio: Path | None, out_path: Path) -> Path:
        raise NotInstalled(f"{self.name}: adapter not implemented or weights absent. {self.install_hint}")


def make_adapters() -> dict[str, EngineAdapter]:
    return {
        "chatterbox": _StubAdapter("chatterbox", False, "installed, wire echotales ChatterboxEngine"),  # type: ignore[dict-item]
        "chatterbox_turbo": _StubAdapter("chatterbox_turbo", True, "hf download ResembleAI/chatterbox-turbo"),  # type: ignore[dict-item]
        "indextts2": _StubAdapter("indextts2", False, "git clone index-tts/index-tts; hf download IndexTeam/IndexTTS-2.5"),  # type: ignore[dict-item]
        "cosyvoice3": _StubAdapter("cosyvoice3", False, "FunAudioLLM/CosyVoice; Fun-CosyVoice3-0.5B-2512"),  # type: ignore[dict-item]
        "orpheus": _StubAdapter("orpheus", True, "canopyai/orpheus-3b-0.1-ft (quantised)"),  # type: ignore[dict-item]
    }


# ----- metrics -------------------------------------------------------------------------------------------------


def wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as fh:
            return fh.getnframes() / float(fh.getframerate())
    except wave.Error:
        import soundfile as sf

        return float(sf.info(str(path)).duration)


def lufs(path: Path) -> float | None:
    """Integrated loudness via ffmpeg ebur128; None when ffmpeg is missing or the file is silent."""
    if shutil.which("ffmpeg") is None:
        return None
    res = subprocess.run(
        ["ffmpeg", "-nostats", "-i", str(path), "-af", "ebur128", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    found = LUFS_RE.findall(res.stderr)
    if not found:
        return None
    value = float(found[-1])
    return None if math.isinf(value) or value < -69.0 else value


def _try_import(name: str):
    try:
        return __import__(name)
    except Exception:
        return None


def speaker_similarity(ref_wav: Path | None, out_wav: Path) -> tuple[float | None, str]:
    """Cosine similarity of speaker embeddings (resemblyzer, else speechbrain); (None, reason) when neither exists."""
    if ref_wav is None:
        return None, "no reference audio for this run"
    rs = _try_import("resemblyzer")
    if rs is not None:
        enc = rs.VoiceEncoder()
        a = enc.embed_utterance(rs.preprocess_wav(str(ref_wav)))
        b = enc.embed_utterance(rs.preprocess_wav(str(out_wav)))
        return float(a @ b / ((a @ a) ** 0.5 * (b @ b) ** 0.5)), "resemblyzer"
    if _try_import("speechbrain") is not None:
        return None, "speechbrain present but no embedding adapter wired"
    return None, "SKIPPED: neither resemblyzer nor speechbrain installed"


def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", re.sub(r"\[[a-z]+\]", " ", text.lower()))


def word_error_rate(reference: str, hypothesis: str) -> float | None:
    """Plain word-level Levenshtein WER. None for an empty reference (0/0 is not a pass)."""
    ref, hyp = _norm_words(reference), _norm_words(hypothesis)
    if not ref:
        return None
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i]
        for j, h in enumerate(hyp, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h)))
        prev = cur
    return prev[-1] / len(ref)


def asr_wer(line: TestLine, out_wav: Path) -> tuple[float | None, str]:
    """WER against the spoken text, only if faster-whisper is installed. Non-verbal-only lines are skipped:
    there is no reference transcript for 'Aaaaah!'."""
    if line.is_nonverbal_only:
        return None, "SKIPPED: non-verbal line"
    fw = _try_import("faster_whisper")
    if fw is None:
        return None, "SKIPPED: faster-whisper not installed"
    model = fw.WhisperModel("base.en", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(out_wav))
    return word_error_rate(line.text, " ".join(s.text for s in segs)), "faster-whisper base.en"


@dataclass
class Result:
    engine: str
    line_id: str
    category: str
    status: str  # ok | not_installed | error
    wav: str = ""
    seconds: float | None = None
    synth_seconds: float | None = None
    words_per_second: float | None = None
    lufs: float | None = None
    speaker_sim: float | None = None
    wer: float | None = None
    notes: list[str] = field(default_factory=list)


def run_bakeoff(
    adapters: dict[str, EngineAdapter],
    lines: list[TestLine],
    out_dir: Path,
    ref_audio: Path | None = None,
    measure: bool = True,
) -> list[Result]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[Result] = []
    for name, adapter in adapters.items():
        for line in lines:
            res = Result(engine=name, line_id=line.id, category=line.category, status="ok")
            if line.nonverbal_tag and not adapter.supports_tags:
                res.notes.append("engine has no tags: tag dropped, text only")
            out = out_dir / name / f"{line.id}.wav"
            out.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.perf_counter()
            try:
                adapter.synthesize(line, ref_audio, out)
            except NotInstalled as exc:
                res.status, res.notes = "not_installed", [*res.notes, str(exc)]
                results.append(res)
                continue
            except Exception as exc:
                res.status, res.notes = "error", [*res.notes, f"{type(exc).__name__}: {exc}"]
                results.append(res)
                continue
            res.synth_seconds = time.perf_counter() - t0
            res.wav = str(out)
            if measure:
                res.seconds = wav_duration(out)
                words = len(_norm_words(line.text))
                res.words_per_second = words / res.seconds if res.seconds else None
                res.lufs = lufs(out)
                sim, why = speaker_similarity(ref_audio, out)
                res.speaker_sim = sim
                if sim is None:
                    res.notes.append(f"speaker_sim {why}")
                res.wer, why = asr_wer(line, out)
                if res.wer is None:
                    res.notes.append(f"wer {why}")
            results.append(res)
    return results


def summarize(results: list[Result]) -> dict[str, dict[str, object]]:
    """Per-engine counts with explicit denominators; a missing metric is reported as n=0, not as 0."""
    out: dict[str, dict[str, object]] = {}
    for r in results:
        e = out.setdefault(r.engine, {"lines": 0, "ok": 0, "lufs_n": 0, "wer_n": 0, "sim_n": 0})
        e["lines"] += 1  # type: ignore[operator]
        e["ok"] += r.status == "ok"  # type: ignore[operator]
        e["lufs_n"] += r.lufs is not None  # type: ignore[operator]
        e["wer_n"] += r.wer is not None  # type: ignore[operator]
        e["sim_n"] += r.speaker_sim is not None  # type: ignore[operator]
    return out


class FakeEngine:
    """Deterministic test engine: writes a silent-ish sine wav whose length follows the word count."""

    supports_tags = True

    def __init__(self, name: str = "fake", fail_ids: frozenset[str] = frozenset()) -> None:
        self.name, self.fail_ids = name, fail_ids

    def synthesize(self, line: TestLine, ref_audio: Path | None, out_path: Path) -> Path:
        if line.id in self.fail_ids:
            raise RuntimeError("boom")
        rate, words = 16000, max(1, len(_norm_words(prompt_for(line, True))))
        n = int(rate * 0.4 * words)
        frames = b"".join(
            int(3000 * math.sin(2 * math.pi * 220 * i / rate)).to_bytes(2, "little", signed=True) for i in range(n)
        )
        with wave.open(str(out_path), "wb") as fh:
            fh.setnchannels(1)
            fh.setsampwidth(2)
            fh.setframerate(rate)
            fh.writeframes(frames)
        return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engines", default="fake", help="comma list of: fake," + ",".join(make_adapters()))
    ap.add_argument("--lines", type=Path, default=DEFAULT_LINES)
    ap.add_argument("--ref-audio", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=ROOT / "data/scratch/tts_bakeoff")
    args = ap.parse_args(argv)
    pool = {**make_adapters(), "fake": FakeEngine()}
    adapters = {n: pool[n] for n in args.engines.split(",")}
    results = run_bakeoff(adapters, load_lines(args.lines), args.out, args.ref_audio)
    (args.out / "results.json").write_text(
        json.dumps({"summary": summarize(results), "results": [asdict(r) for r in results]}, indent=1)
    )
    print(json.dumps(summarize(results), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
