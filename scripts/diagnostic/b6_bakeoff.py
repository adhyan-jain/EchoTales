"""Part B6 local TTS bake-off on the 30 frozen lines (data/diagnostic/G2_test_lines.json).

Runs Chatterbox Turbo, CosyVoice3-0.5B, Orpheus 3B Q4_K_M (and records IndexTTS-2.5 as NOT RUN unless
already installed) via isolated subprocess adapters in data/scratch/diagnostic/tts_env/.
Outputs wavs + results.json to data/scratch/diagnostic/b6/ and summary to data/diagnostic/B6_bakeoff.md.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from scripts.diagnostic import part_g_lib as g
from scripts.diagnostic.tts_adapters import chatterbox_turbo, cosyvoice3, indextts2, orpheus
from scripts.diagnostic.tts_bakeoff import (
    DEFAULT_LINES,
    NotInstalled,
    TestLine,
    load_lines,
    lufs,
    wav_duration,
    word_error_rate,
)

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / "data/scratch/diagnostic/tts_env"
DEFAULT_OUT = ROOT / "data/scratch/diagnostic/b6"
DEFAULT_MD = ROOT / "data/diagnostic/B6_bakeoff.md"

MODEL_SPECS: dict[str, dict[str, str]] = {
    "chatterbox_turbo": {
        "model": "Chatterbox Turbo",
        "params": "350M",
        "licence": "MIT",
        "local": "yes",
    },
    "cosyvoice3": {
        "model": "Fun-CosyVoice3-0.5B-2512",
        "params": "0.5B",
        "licence": "Apache-2.0",
        "local": "yes",
    },
    "orpheus": {
        "model": "Orpheus 3B 0.1 ft (Q4_K_M GGUF)",
        "params": "3B (Q4_K_M)",
        "licence": "Apache-2.0 + Llama-3.2 terms",
        "local": "yes",
    },
    "indextts2": {
        "model": "IndexTTS-2.5 (optional)",
        "params": "0.8B",
        "licence": "bilibili Model Use License",
        "local": "yes (not downloaded)",
    },
}


def make_b6_adapters() -> dict[str, object]:
    return {
        "chatterbox_turbo": chatterbox_turbo.make_adapter(),
        "cosyvoice3": cosyvoice3.make_adapter(),
        "orpheus": orpheus.make_adapter(),
        "indextts2": indextts2.make_adapter(),
    }


def default_ref_audio() -> Path | None:
    manifest = ROOT / "data/novels/RI/audio_showcase/manifest.jsonl"
    if not manifest.is_file():
        return None
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        row = json.loads(raw)
        if row.get("voice") == "libritts_r174":
            p = ROOT / row["reference_clip"]
            if p.is_file():
                return p
    return None


def gpu_memory_used_mib() -> int | None:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True,
        )
        return int(res.stdout.strip().splitlines()[0])
    except Exception:
        return None


def wait_for_gpu_free(max_wait_s: int = 1200, threshold_mib: int = 500, settle_s: int = 60, poll_s: int = 30) -> bool:
    """Require nvidia-smi memory.used < threshold_mib on two checks `settle_s` apart."""
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() <= deadline:
        m1 = gpu_memory_used_mib()
        if m1 is not None and m1 < threshold_mib:
            if time.monotonic() + settle_s > deadline:
                return False
            time.sleep(settle_s)
            m2 = gpu_memory_used_mib()
            if m2 is not None and m2 < threshold_mib:
                return True
        time.sleep(min(poll_s, max(0.0, deadline - time.monotonic())))
    return False


def make_asr_fn() -> tuple[Callable[[Path, TestLine], tuple[float | None, str]], str]:
    """Load local small ASR on CPU (faster-whisper small if installed, else local whisper-base.en, else NOT RUN)."""
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel("small", device="cpu", compute_type="int8")

        def _fw(wav: Path, line: TestLine) -> tuple[float | None, str]:
            if line.is_nonverbal_only:
                return None, "non-verbal line"
            segs, _ = model.transcribe(str(wav))
            return word_error_rate(line.text, " ".join(s.text for s in segs)), "faster-whisper small"

        return _fw, "faster-whisper small (CPU)"
    except Exception:
        pass

    try:
        import librosa
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor, pipeline

        asr_model = AutoModelForSpeechSeq2Seq.from_pretrained("openai/whisper-base.en", local_files_only=True)
        asr_proc = AutoProcessor.from_pretrained("openai/whisper-base.en", local_files_only=True)
        pipe = pipeline(
            "automatic-speech-recognition",
            model=asr_model,
            tokenizer=asr_proc.tokenizer,
            feature_extractor=asr_proc.feature_extractor,
            device="cpu",
        )

        def _hf(wav: Path, line: TestLine) -> tuple[float | None, str]:
            if line.is_nonverbal_only:
                return None, "non-verbal line"
            y16, _ = librosa.load(str(wav), sr=16000)
            hyp = pipe({"raw": y16, "sampling_rate": 16000})["text"].strip()
            return word_error_rate(line.text, hyp), "openai/whisper-base.en (local)"

        return _hf, "openai/whisper-base.en (local CPU)"
    except Exception as exc:
        err_name = type(exc).__name__

        def _none(wav: Path, line: TestLine) -> tuple[float | None, str]:
            return None, f"NOT RUN ({err_name})"

        return _none, "NOT RUN (no local ASR installed)"


def make_embed_fn() -> Callable[[Path], list[float] | None]:
    ve_path = ENV / "weights/chatterbox_turbo/ve.safetensors"
    if not ve_path.is_file():
        return lambda wav: None
    try:
        import librosa
        from chatterbox.models.voice_encoder import VoiceEncoder
        from safetensors.torch import load_file

        ve = VoiceEncoder().eval()
        ve.load_state_dict(load_file(str(ve_path)))

        def _emb(wav: Path) -> list[float]:
            y, _ = librosa.load(str(wav), sr=16000)
            return ve.embeds_from_wavs([y], sample_rate=16000, as_spk=True).tolist()

        return _emb
    except Exception:
        return lambda wav: None


def _cosine(a: list[float], b: list[float]) -> float:
    import numpy as np

    return float(g.cosine(np.asarray(a, dtype=float), np.asarray(b, dtype=float)))


def measure_peaks(wav: Path) -> tuple[float, float]:
    import soundfile as sf

    y, _ = sf.read(str(wav), dtype="float32", always_2d=False)
    return float(g.true_peak_db(y)), float(g.clip_fraction(y))


def run_b6(
    adapters: dict[str, object],
    lines: list[TestLine],
    out_dir: Path,
    ref_audio: Path | None = None,
    asr_fn: Callable[[Path, TestLine], tuple[float | None, str]] | None = None,
    embed_fn: Callable[[Path], list[float] | None] | None = None,
) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    asr_backend = "custom"
    if asr_fn is None:
        asr_fn, asr_backend = make_asr_fn()
    if embed_fn is None:
        embed_fn = make_embed_fn()
    ref_emb = embed_fn(ref_audio) if ref_audio is not None else None

    summary: dict = {
        "ref_audio": str(ref_audio.relative_to(ROOT)) if (ref_audio and ref_audio.is_relative_to(ROOT)) else (str(ref_audio) if ref_audio else "none"),
        "asr_backend": asr_backend,
        "lines_total": len(lines),
        "engines": {},
        "rows": [],
    }

    for name, adapter in adapters.items():
        eng_dir = out_dir / name
        eng_dir.mkdir(parents=True, exist_ok=True)
        eng_rows: list[dict] = []
        embs: list[list[float]] = []
        peak_vram_mib = 0
        not_installed_msg = None

        for line in lines:
            out_wav = eng_dir / f"{line.id}.wav"
            row: dict = {"engine": name, "line_id": line.id, "category": line.category, "status": "ok"}
            t0 = time.perf_counter()
            try:
                adapter.synthesize(line, ref_audio, out_wav)
            except NotInstalled as exc:
                not_installed_msg = str(exc)
                row["status"] = "not_installed"
                row["error"] = not_installed_msg
                eng_rows.append(row)
                break
            except Exception as exc:
                row["status"] = "error"
                row["error"] = f"{type(exc).__name__}: {exc}"
                eng_rows.append(row)
                continue

            row["synth_seconds"] = round(time.perf_counter() - t0, 3)
            m_mib = gpu_memory_used_mib()
            if m_mib is not None:
                peak_vram_mib = max(peak_vram_mib, m_mib)
            dur = wav_duration(out_wav)
            row["seconds"] = round(dur, 3)
            row["rtf"] = round(row["synth_seconds"] / dur, 3) if dur > 0 else None
            row["lufs"] = lufs(out_wav)
            tp, cf = measure_peaks(out_wav)
            row["peak_db"] = round(tp, 2)
            row["clip_frac"] = round(cf, 6)
            wer, _ = asr_fn(out_wav, line)
            row["wer"] = round(wer, 4) if wer is not None else None
            emb = embed_fn(out_wav)
            if emb is not None:
                embs.append(emb)
                if ref_emb is not None and name != "orpheus":
                    row["ref_sim"] = round(_cosine(emb, ref_emb), 4)
            eng_rows.append(row)

        if hasattr(adapter, "close"):
            adapter.close()  # type: ignore[attr-defined]

        if not_installed_msg is not None:
            summary["engines"][name] = {
                "status": "NOT RUN",
                "reason": not_installed_msg,
                "lines": len(lines),
                "ok": 0,
            }
            summary["rows"].extend(eng_rows)
            continue

        # Intra-engine speaker consistency (cosine to engine centroid)
        if embs:
            import numpy as np

            mean_emb = np.mean(np.asarray(embs, dtype=float), axis=0)
            norm = float(np.linalg.norm(mean_emb))
            centroid = (mean_emb / norm).tolist() if norm > 0 else embs[0]
            cons = [_cosine(e, centroid) for e in embs]
        else:
            cons = []

        ok_rows = [r for r in eng_rows if r["status"] == "ok"]
        lufs_vals = [r["lufs"] for r in ok_rows if r.get("lufs") is not None]
        wer_vals = [r["wer"] for r in ok_rows if r.get("wer") is not None]
        ref_sims = [r["ref_sim"] for r in ok_rows if r.get("ref_sim") is not None]
        rtfs = [r["rtf"] for r in ok_rows if r.get("rtf") is not None]

        summary["engines"][name] = {
            "status": "RAN" if ok_rows else "ERROR",
            "lines": len(lines),
            "ok": len(ok_rows),
            "rtf_median": round(statistics.median(rtfs), 3) if rtfs else None,
            "lufs_n": len(lufs_vals),
            "lufs_median": round(statistics.median(lufs_vals), 2) if lufs_vals else None,
            "lufs_spread": round(max(lufs_vals) - min(lufs_vals), 2) if len(lufs_vals) >= 2 else None,
            "peak_over_minus1db": sum(1 for r in ok_rows if r["peak_db"] > -1.0),
            "clip_lines": sum(1 for r in ok_rows if r["clip_frac"] > 0.0),
            "wer_n": len(wer_vals),
            "wer_mean": round(statistics.mean(wer_vals), 4) if wer_vals else None,
            "wer_ge_02": sum(1 for w in wer_vals if w >= 0.2),
            "speaker_sim_n": len(cons),
            "speaker_consistency_mean": round(statistics.mean(cons), 4) if cons else None,
            "ref_sim_n": len(ref_sims),
            "ref_sim_mean": round(statistics.mean(ref_sims), 4) if ref_sims else None,
            "peak_vram_gb": round(peak_vram_mib / 1024.0, 2) if peak_vram_mib > 0 else None,
        }
        summary["rows"].extend(eng_rows)

    (out_dir / "results.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def render_markdown(summary: dict) -> str:
    lines = [
        "# Part B6 Local TTS Bake-off (30 frozen lines)",
        "",
        f"- **Reference audio:** `{summary.get('ref_audio', 'none')}`",
        f"- **ASR backend:** {summary.get('asr_backend', 'NOT RUN')}",
        "",
        "## Results (with explicit num/den)",
        "",
        "| engine | status | ok | RTF median | LUFS median (n) | peak > -1 dB | clipping | WER mean (n) | speaker consistency (n) | ref sim (n) |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, s in summary["engines"].items():
        n_lines = s.get("lines", 30)
        if s["status"] == "NOT RUN":
            lines.append(f"| {name} | NOT RUN | 0/{n_lines} | - | - | - | - | - | - | - |")
            continue
        ok = s["ok"]
        rtf = f"{s['rtf_median']:.3f}" if s.get("rtf_median") is not None else "n/a"
        lufs_str = f"{s['lufs_median']:.2f} ({s.get('lufs_n', ok)}/{ok})" if s.get("lufs_median") is not None else f"n/a (0/{ok})"
        pk = f"{s.get('peak_over_minus1db', 0)}/{ok}"
        cl = f"{s.get('clip_lines', 0)}/{ok}"
        wer_str = f"{s['wer_mean']:.4f} ({s.get('wer_n', ok)}/{ok})" if s.get("wer_mean") is not None else f"NOT RUN (0/{ok})"
        cons_str = f"{s['speaker_consistency_mean']:.4f} ({s.get('speaker_sim_n', ok)}/{ok})" if s.get("speaker_consistency_mean") is not None else f"n/a (0/{ok})"
        rsim_str = f"{s['ref_sim_mean']:.4f} ({s.get('ref_sim_n', ok)}/{ok})" if s.get("ref_sim_mean") is not None else "n/a"
        lines.append(f"| {name} | {s['status']} | {ok}/{n_lines} | {rtf} | {lufs_str} | {pk} | {cl} | {wer_str} | {cons_str} | {rsim_str} |")

    lines.extend([
        "",
        "## Models",
        "",
        "| model | params | VRAM | licence | local |",
        "|---|---|---|---|---|",
    ])
    for name, spec in MODEL_SPECS.items():
        eng = summary["engines"].get(name, {})
        vram = f"{eng['peak_vram_gb']:.2f} GiB" if eng.get("peak_vram_gb") else "NOT RUN"
        lines.append(f"| {spec['model']} | {spec['params']} | {vram} | {spec['licence']} | {spec['local']} |")

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--engines", default="chatterbox_turbo,cosyvoice3,orpheus,indextts2")
    ap.add_argument("--lines", type=Path, default=DEFAULT_LINES)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--md", type=Path, default=DEFAULT_MD)
    ap.add_argument("--wait-gpu", action="store_true", help="Wait up to 20 min for nvidia-smi < 500 MiB twice 60s apart")
    ap.add_argument("--max-wait-s", type=int, default=1200)
    args = ap.parse_args(argv)

    if args.wait_gpu and not wait_for_gpu_free(max_wait_s=args.max_wait_s):
        raise SystemExit("GPU busy (> 500 MiB) after waiting; aborting B6 bakeoff.")

    pool = make_b6_adapters()
    adapters = {n: pool[n] for n in args.engines.split(",") if n}
    summary = run_b6(adapters, load_lines(args.lines), args.out, default_ref_audio())
    args.md.parent.mkdir(parents=True, exist_ok=True)
    args.md.write_text(render_markdown(summary), encoding="utf-8")
    print(json.dumps(summary["engines"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
