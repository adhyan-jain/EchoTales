"""Part G model runs: synthesis (G2/G4) and measurement (G2/G6). Run from the repo root with the repo .venv (read only):

    python -m scripts.diagnostic.part_g synth --engine cb_orig --conds flat,tone --out data/diagnostic/G_runs
    python -m scripts.diagnostic.part_g measure --run data/diagnostic/G_runs --ref <clip> --out data/diagnostic/G2_results.json

Engines that could not be installed (IndexTTS-2.5, CosyVoice 3, Orpheus) are not here; their NOT RUN evidence is in
G2_install_status.json. Only Chatterbox original (the repo's own ChatterboxEngine path, unchanged) and Chatterbox Turbo run.
One process per engine so peak VRAM is that engine's alone. No ollama may be resident.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

import numpy as np

from scripts.diagnostic import part_g_lib as g
from scripts.diagnostic.tts_bakeoff import TestLine, load_lines, word_error_rate

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / "data/scratch/diagnostic/tts_env"
TURBO_DIR = ENV / "weights/chatterbox_turbo"
SER_DIR = ENV / "weights/ser_superb"
SEED = 1234  # frozen: torch.manual_seed(SEED + line index) before every generate, identical across engines and conds


def default_ref() -> Path:
    """Fang Yuan's cast clip in the 2026-11-22 RI showcase (LibriTTS-R reader 174, CC BY 4.0), so the bake-off starts from
    the voice the product already uses and the baseline is comparable with the shipped audio."""
    rows = [json.loads(x) for x in (ROOT / "data/novels/RI/audio_showcase/manifest.jsonl").read_text().splitlines()]
    return ROOT / next(r["reference_clip"] for r in rows if r["voice"] == "libritts_r174")


def line_controls(line: TestLine, cond: str) -> dict:
    """The per-line control values for a condition. `flat` is today's pipeline (no tone); `tone` feeds the breakdown tone
    through tone_to_emotion into each engine's own lever; `notag` is Turbo with the non-verbal tag removed."""
    emotion, level, root = g.tone_to_emotion(line.breakdown_tone) if cond == "tone" else ("neutral", 1, None)
    return {"emotion": emotion, "intensity": level, "tone_root": root}


def _write_pcm16(path: Path, wav, sr: int) -> None:
    import torchaudio

    path.parent.mkdir(parents=True, exist_ok=True)
    torchaudio.save(str(path), wav.cpu(), sr, encoding="PCM_S", bits_per_sample=16)


def synth(engine: str, conds: list[str], out: Path, ref: Path) -> dict:
    import torch

    out, ref = out.resolve(), ref.resolve()
    lines = load_lines()
    meta: dict = {"engine": engine, "ref": str(ref.relative_to(ROOT)), "seed": SEED, "conds": {}}
    torch.cuda.reset_peak_memory_stats()
    t0 = time.perf_counter()
    if engine == "cb_orig":
        from echotales.pipeline.voice.delivery import settings_for
        from echotales.pipeline.voice.engine import ChatterboxEngine, SynthesisRequest

        eng = ChatterboxEngine()
        eng._ensure_model()
        sr = eng.sample_rate
    else:
        from chatterbox.tts_turbo import ChatterboxTurboTTS

        orig_norm = ChatterboxTurboTTS.norm_loudness
        # chatterbox 0.1.7 returns float64 here under numpy 2, which the float32 S3 tokenizer rejects (measured crash).
        ChatterboxTurboTTS.norm_loudness = lambda self, w, s, target_lufs=-27: np.asarray(
            orig_norm(self, w, s, target_lufs), dtype=np.float32
        )
        model = ChatterboxTurboTTS.from_local(str(TURBO_DIR), "cuda")
        sr = model.sr
    meta["load_seconds"] = round(time.perf_counter() - t0, 2)
    for cond in conds:
        rows = []
        for i, line in enumerate(lines):
            ctl = line_controls(line, cond)
            wav_path = out / f"{engine}_{cond}" / f"{line.id}.wav"
            torch.manual_seed(SEED + i)
            torch.cuda.synchronize()
            t1 = time.perf_counter()
            if engine == "cb_orig":
                st = settings_for(span_type=_dialogue(), text=line.text, emotion=ctl["emotion"] if cond == "tone" else None,
                                  intensity=ctl["intensity"])
                eng.synthesize(SynthesisRequest(text=line.text, out_path=wav_path, reference_clip=ref,
                                                exaggeration=st.exaggeration, cfg_weight=st.cfg_weight))
                ctl.update(exaggeration=st.exaggeration, cfg_weight=st.cfg_weight, rationale=st.rationale)
                prompt = line.text
            else:
                if cond == "notag":
                    tags = ""
                else:
                    style = g.turbo_tag_for(ctl["emotion"], ctl["intensity"]) if cond == "tone" else ""
                    tags = f"{style} {line.nonverbal_tag}".strip()
                prompt = f"{tags} {line.text}".strip()
                _write_pcm16(wav_path, model.generate(prompt, audio_prompt_path=str(ref)), sr)
                ctl["prompt"] = prompt
            torch.cuda.synchronize()
            rows.append({"id": line.id, "wav": str(wav_path.relative_to(ROOT)),
                         "synth_seconds": round(time.perf_counter() - t1, 3), "prompt": prompt, **ctl})
        meta["conds"][cond] = rows
    meta["peak_vram_gb_allocated"] = round(torch.cuda.max_memory_allocated() / 1e9, 3)
    meta["peak_vram_gb_reserved"] = round(torch.cuda.max_memory_reserved() / 1e9, 3)
    (out / f"synth_{engine}.json").write_text(json.dumps(meta, indent=1))
    return meta


def _dialogue():
    from echotales.core.enums import SpanType

    return SpanType.DIALOGUE


# ----- measurement -------------------------------------------------------------------------------------------------


class Measurer:
    """ASR, speaker encoder, speech-emotion model and acoustic stats, each loaded once. A missing model leaves its fields
    None with a reason in `unavailable`, never a made-up number."""

    def __init__(self, ref: Path):
        import librosa
        import torch
        from chatterbox.models.voice_encoder import VoiceEncoder
        from safetensors.torch import load_file
        from transformers import pipeline

        self.librosa, self.torch = librosa, torch
        self.unavailable: dict[str, str] = {}
        self.ve = VoiceEncoder().eval()
        self.ve.load_state_dict(load_file(str(TURBO_DIR / "ve.safetensors")))
        self.asr = pipeline("automatic-speech-recognition", model="openai/whisper-base.en", device=0, dtype=torch.float16)
        self.ser = self._load_ser()
        self.ref_embed = self.embed(ref)

    def _load_ser(self):
        if not (SER_DIR / "pytorch_model.bin").exists():
            self.unavailable["ser"] = "superb/wav2vec2-base-superb-er not downloaded (link about 0.2 MB/s)"
            return None
        from transformers import AutoFeatureExtractor, AutoModelForAudioClassification

        fe = AutoFeatureExtractor.from_pretrained(str(SER_DIR))
        model = AutoModelForAudioClassification.from_pretrained(str(SER_DIR)).eval().to("cuda")
        return fe, model

    def embed(self, wav: Path) -> np.ndarray:
        y, _ = self.librosa.load(str(wav), sr=16000)
        return self.ve.embeds_from_wavs([y], sample_rate=16000, as_spk=True)

    def asr_text(self, y16: np.ndarray) -> str:
        return self.asr({"raw": y16, "sampling_rate": 16000})["text"].strip()

    def emotion(self, y16: np.ndarray) -> str | None:
        if self.ser is None:
            return None
        fe, model = self.ser
        inp = fe(y16, sampling_rate=16000, return_tensors="pt").to("cuda")
        with self.torch.no_grad():
            logits = model(**inp).logits
        return model.config.id2label[int(logits.argmax(-1))]

    def measure(self, wav: Path, line: TestLine) -> dict:
        import pyloudnorm as pyln

        y16, _ = self.librosa.load(str(wav), sr=16000)
        y24, sr = self.librosa.load(str(wav), sr=None)
        dur = len(y24) / sr
        text = self.asr_text(y16)
        f0, _, _ = self.librosa.pyin(y16, fmin=65, fmax=500, sr=16000, frame_length=1024)
        trimmed = self.librosa.effects.trim(y16, top_db=35)[0]
        words = len(line.text.split())
        out = {
            "seconds": round(dur, 3), "asr": text,
            "wer": None if line.is_nonverbal_only else word_error_rate(line.text, text),
            "lufs": round(pyln.Meter(sr).integrated_loudness(y24), 2) if dur >= 0.4 else None,
            "peak_db": round(g.true_peak_db(y24), 2), "clip_frac": g.clip_fraction(y24),
            "f0_median_hz": float(np.nanmedian(f0)) if np.isfinite(f0).any() else None,
            "f0_range_st": g.semitone_range(f0), "rms_range_db": g.rms_db_range(y16, 16000),
            "wps_speech": round(words / (len(trimmed) / 16000), 2) if len(trimmed) else None,
            "speaker_sim": round(g.cosine(self.embed(wav), self.ref_embed), 4),
            "ser": self.emotion(y16),
        }
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}


def measure_run(run: Path, ref: Path, out: Path) -> dict:
    run, ref, out = run.resolve(), ref.resolve(), out.resolve()
    lines = {line.id: line for line in load_lines()}
    m = Measurer(ref)
    result: dict = {"ref": str(ref.relative_to(ROOT)), "unavailable": m.unavailable, "runs": {}}
    for meta_path in sorted(run.glob("synth_*.json")):
        meta = json.loads(meta_path.read_text())
        for cond, rows in meta["conds"].items():
            key = f"{meta['engine']}_{cond}"
            measured = []
            for r in rows:
                line = lines[r["id"]]
                mm = m.measure(ROOT / r["wav"], line)
                mm.update(id=r["id"], category=line.category, synth_seconds=r["synth_seconds"],
                          rtf=round(r["synth_seconds"] / mm["seconds"], 3), prompt=r["prompt"])
                measured.append(mm)
            result["runs"][key] = {"peak_vram_gb_allocated": meta["peak_vram_gb_allocated"],
                                   "load_seconds": meta["load_seconds"], "lines": measured}
    out.write_text(json.dumps(result, indent=1))
    return result


def summarise(run: dict) -> dict:
    """Per engine-condition aggregates with explicit denominators."""
    lines = run["lines"]
    spoken = [r for r in lines if r["wer"] is not None]
    wers = [r["wer"] for r in spoken]
    return {
        "n": len(lines), "wer_n": len(spoken), "wer_mean": statistics.mean(wers) if wers else None,
        "wer_ge_0.2": sum(w >= 0.2 for w in wers),
        "rtf_median": statistics.median(r["rtf"] for r in lines),
        "lufs_median": statistics.median(r["lufs"] for r in lines if r["lufs"] is not None),
        "lufs_spread_lu": (lambda v: max(v) - min(v))([r["lufs"] for r in lines if r["lufs"] is not None]),
        "clip_lines": sum(r["clip_frac"] > 0 for r in lines), "peak_over_-1db": sum(r["peak_db"] > -1.0 for r in lines),
        "speaker_sim_mean": statistics.mean(r["speaker_sim"] for r in lines),
        "f0_range_st_mean": statistics.mean(r["f0_range_st"] for r in lines if r["f0_range_st"] is not None),
        "rms_range_db_mean": statistics.mean(r["rms_range_db"] for r in lines if r["rms_range_db"] is not None),
        "peak_vram_gb": run["peak_vram_gb_allocated"],
    }


HIGH_AROUSAL = ("rage", "shout", "fear")
LOW_AROUSAL = ("calm", "grief", "whisper", "prayer")


def analyse(results: Path, out: Path) -> dict:
    """G2 and G4 tables from G2_results.json with explicit denominators. Pure reading of the measured file."""
    res = json.loads(results.read_text())
    lines = {line.id: line for line in load_lines()}
    runs = res["runs"]
    summary = {k: summarise(v) for k, v in runs.items()}

    tagged = [i for i, line in lines.items() if line.nonverbal_tag]
    tag_rows = []
    for engine in ("cb_turbo",):
        flat, bare = runs[f"{engine}_flat"]["lines"], runs[f"{engine}_notag"]["lines"]
        by_flat, by_bare = {r["id"]: r for r in flat}, {r["id"]: r for r in bare}
        for i in tagged:
            tag = lines[i].nonverbal_tag
            a, b = by_flat[i], by_bare[i]
            tag_rows.append({"id": i, "tag": tag, "valid_turbo_tag": tag in g.TURBO_VALID_TAGS,
                             "spoken_aloud": g.tag_spoken(a["asr"], tag),
                             "seconds_tag": a["seconds"], "seconds_notag": b["seconds"],
                             "delta_s": round(a["seconds"] - b["seconds"], 2), "asr_tag": a["asr"], "asr_notag": b["asr"]})

    arousal = {}
    for key, run in runs.items():
        hi = [r for r in run["lines"] if r["category"] in HIGH_AROUSAL]
        lo = [r for r in run["lines"] if r["category"] in LOW_AROUSAL]
        arousal[key] = {"n_high": len(hi), "n_low": len(lo)}
        for metric in ("f0_median_hz", "f0_range_st", "rms_range_db", "wps_speech", "lufs", "peak_db"):
            arousal[key][f"d_{metric}"] = g.cohens_d([r[metric] for r in hi], [r[metric] for r in lo])

    ser = {}
    for key, run in runs.items():
        rows = [{"category": r["category"], "predicted": r["ser"]} for r in run["lines"]]
        ser[key] = g.ser_accuracy(rows) if any(r["predicted"] for r in rows) else "NOT RUN"

    tones = sorted({u["tone"] for f in sorted((ROOT / "data/gold/breakdowns").glob("*.json"))
                    for u in json.loads(f.read_text()).get("utterances", []) if u.get("tone")})
    cov = g.tone_coverage(tones)
    mapping = [{"tone": t, **dict(zip(("emotion", "intensity", "root"), g.tone_to_emotion(t), strict=True))} for t in tones]
    doc = {"summary": summary, "tag_support": tag_rows, "arousal_effect_sizes": arousal, "ser": ser,
           "tone_coverage": cov, "tone_mapping": mapping, "unavailable": res["unavailable"]}
    out.write_text(json.dumps(doc, indent=1))
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synth")
    s.add_argument("--engine", choices=["cb_orig", "cb_turbo"], required=True)
    s.add_argument("--conds", default="flat,tone")
    s.add_argument("--out", type=Path, default=ROOT / "data/diagnostic/G_runs")
    s.add_argument("--ref", type=Path, default=None)
    m = sub.add_parser("measure")
    m.add_argument("--run", type=Path, default=ROOT / "data/diagnostic/G_runs")
    m.add_argument("--ref", type=Path, default=None)
    m.add_argument("--out", type=Path, default=ROOT / "data/diagnostic/G2_results.json")
    an = sub.add_parser("analyse")
    an.add_argument("--results", type=Path, default=ROOT / "data/diagnostic/G2_results.json")
    an.add_argument("--out", type=Path, default=ROOT / "data/diagnostic/G2_G4_analysis.json")
    a = ap.parse_args(argv)
    if a.cmd == "analyse":
        print(json.dumps(analyse(a.results, a.out)["tone_coverage"]))
        return 0
    ref = a.ref or default_ref()
    if a.cmd == "synth":
        meta = synth(a.engine, a.conds.split(","), a.out, ref)
        print(a.engine, "peak VRAM GB", meta["peak_vram_gb_allocated"])
    else:
        res = measure_run(a.run, ref, a.out)
        for k, v in res["runs"].items():
            print(k, json.dumps(summarise(v)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
