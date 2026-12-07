"""Filter and tag voice banks into data/voice/catalogue.json.

Runs after datasets are downloaded:
1. Scores pocket_trial audio with DNSMOS (OVRL/BAK) to derive a noise floor threshold.
2. Loads CREMA-D, VCTK, LibriTTS-R, Hi-Fi TTS, and (optional, non-commercial) RAVDESS via voice/bank.py.
3. Filters clips by DNSMOS OVRL/BAK, computes per-speaker acting_range (F0 range + energy variance),
   tags accent (SpeechBrain CommonAccent ECAPA, keeping US/Canadian and capping other accents at 10%),
   tags age_band (young/adult/old via audeering/wav2vec2-large-robust-6-ft-age-gender),
   and builds a clean 6-10 s cloning reference WAV per speaker.
4. Writes data/voice/catalogue.json (gitignored).
"""

from __future__ import annotations

import argparse
import json
import math
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from echotales.pipeline.voice.bank import BANK_LICENCES, BankVoice, is_commercial_ok, load_bank

DNSMOS_URL = "https://github.com/microsoft/DNS-Challenge/raw/master/DNSMOS/DNSMOS/sig_bak_ovr.onnx"
DNSMOS_SR = 16000
DNSMOS_LEN = 144160  # 9.01 s at 16 kHz

# Official Microsoft DNS-Challenge polynomial calibration for sig_bak_ovr.onnx
_POLY_OVR = np.poly1d([-0.06766283, 1.11546468, 0.04602535])
_POLY_SIG = np.poly1d([-0.08397278, 1.22083953, 0.0052439])
_POLY_BAK = np.poly1d([-0.13166888, 1.60915514, -0.39604546])

ACCENT_MODEL_ID = "Jzuluaga/accent-id-commonaccent_ecapa"
AGE_MODEL_ID = "audeering/wav2vec2-large-robust-6-ft-age-gender"
US_CANADIAN_ACCENTS = frozenset({"us", "canada", "american", "canadian", "north american"})


def age_to_band(age: float) -> str:
    if age < 28.0:
        return "young"
    if age < 55.0:
        return "adult"
    return "old"


def _resample(x: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    if orig_sr == target_sr:
        return x.astype(np.float32)
    import librosa

    return librosa.resample(x.astype(np.float32), orig_sr=orig_sr, target_sr=target_sr).astype(np.float32)


def read_mono_16k(path: Path) -> np.ndarray:
    x, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = x.mean(axis=1)
    return _resample(mono, sr, DNSMOS_SR)


class DnsmosScorer:
    """CPU/ONNX DNSMOS (SIG, BAK, OVRL) scorer."""

    def __init__(self, model_path: Path | None = None) -> None:
        import onnxruntime as ort

        if model_path is None:
            model_path = Path.home() / ".cache" / "echotales" / "sig_bak_ovr.onnx"
        model_path.parent.mkdir(parents=True, exist_ok=True)
        if not model_path.exists():
            urllib.request.urlretrieve(DNSMOS_URL, model_path)
        self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name

    def score_array(self, audio_16k: np.ndarray) -> dict[str, float]:
        if len(audio_16k) == 0:
            return {"sig": 1.0, "bak": 1.0, "ovrl": 1.0}
        if len(audio_16k) < DNSMOS_LEN:
            reps = math.ceil(DNSMOS_LEN / len(audio_16k))
            padded = np.tile(audio_16k, reps)[:DNSMOS_LEN]
            windows = [padded]
        else:
            hop = DNSMOS_LEN // 2
            windows = [audio_16k[i : i + DNSMOS_LEN] for i in range(0, len(audio_16k) - DNSMOS_LEN + 1, hop)]
            if not windows:
                windows = [audio_16k[:DNSMOS_LEN]]

        sigs, baks, ovrls = [], [], []
        for win in windows:
            raw = self.session.run(None, {self.input_name: win[None, :].astype(np.float32)})[0][0]
            sigs.append(float(_POLY_SIG(raw[0])))
            baks.append(float(_POLY_BAK(raw[1])))
            ovrls.append(float(_POLY_OVR(raw[2])))
        return {
            "sig": round(float(np.mean(sigs)), 3),
            "bak": round(float(np.mean(baks)), 3),
            "ovrl": round(float(np.mean(ovrls)), 3),
        }

    def score_file(self, path: Path) -> dict[str, float]:
        return self.score_array(read_mono_16k(path))


def derive_dnsmos_thresholds(pocket_trial_dir: Path, scorer: DnsmosScorer) -> tuple[float, float]:
    """Score pocket_trial WAVs and return (min_ovrl, min_bak) thresholds."""
    wavs = sorted(pocket_trial_dir.rglob("*.wav"))
    if not wavs:
        return 2.6, 3.2
    scores = [scorer.score_file(w) for w in wavs[:60]]
    ovrl_vals = [s["ovrl"] for s in scores]
    bak_vals = [s["bak"] for s in scores]
    min_ovrl = max(2.4, round(float(np.percentile(ovrl_vals, 10)) - 0.15, 3))
    min_bak = max(3.0, round(float(np.percentile(bak_vals, 10)) - 0.15, 3))
    print(
        f"pocket_trial DNSMOS ({len(scores)} clips): "
        f"OVRL p10={np.percentile(ovrl_vals, 10):.3f} med={np.median(ovrl_vals):.3f}, "
        f"BAK p10={np.percentile(bak_vals, 10):.3f} med={np.median(bak_vals):.3f} "
        f"-> thresholds OVRL>={min_ovrl}, BAK>={min_bak}"
    )
    return min_ovrl, min_bak


class AccentClassifier:
    """SpeechBrain CommonAccent ECAPA accent-ID wrapper."""

    def __init__(self, device: str = "cpu") -> None:
        from speechbrain.inference.classifiers import EncoderClassifier

        savedir = Path.home() / ".cache" / "echotales" / "commonaccent_ecapa"
        self.model = EncoderClassifier.from_hparams(
            source=ACCENT_MODEL_ID,
            savedir=str(savedir),
            run_opts={"device": device},
        )

    def predict(self, path: Path) -> str:
        import torch

        wav = torch.from_numpy(read_mono_16k(path)).unsqueeze(0)
        _out_prob, _score, _index, text_lab = self.model.classify_batch(wav)
        return str(text_lab[0]).strip().casefold()


class AgeClassifier:
    """Small wav2vec2 age predictor (internal tag only, CC BY-NC-SA 4.0)."""

    def __init__(self, device: str = "cpu") -> None:
        import torch
        from transformers import AutoConfig, Wav2Vec2FeatureExtractor, Wav2Vec2Model

        self.device = device
        self.extractor = Wav2Vec2FeatureExtractor.from_pretrained(AGE_MODEL_ID)
        config = AutoConfig.from_pretrained(AGE_MODEL_ID)
        self.backbone = Wav2Vec2Model.from_pretrained(AGE_MODEL_ID).to(device).eval()
        # audeering's model has a custom linear head; use HuggingFace AutoModel or custom head if needed
        from huggingface_hub import hf_hub_download
        import safetensors.torch

        # Load full state dict via transformers AutoModelForAudioClassification or direct safetensors/bin
        self._head = torch.nn.Linear(config.hidden_size, 3)  # fallback unused if custom model loads
        self._use_pipeline = False
        try:
            weights_path = hf_hub_download(AGE_MODEL_ID, "model.safetensors")
            sd = safetensors.torch.load_file(weights_path)
            self._load_audeering_head(sd, config.hidden_size, device)
        except Exception:
            weights_path = hf_hub_download(AGE_MODEL_ID, "pytorch_model.bin")
            sd = torch.load(weights_path, map_location="cpu", weights_only=True)
            self._load_audeering_head(sd, config.hidden_size, device)

    def _load_audeering_head(self, sd: dict[str, Any], hidden: int, device: str) -> None:
        import torch

        self.dense = torch.nn.Linear(hidden, hidden).to(device).eval()
        self.out_proj = torch.nn.Linear(hidden, 3).to(device).eval()
        self.dense.weight.data.copy_(sd["classifier.dense.weight"])
        self.dense.bias.data.copy_(sd["classifier.dense.bias"])
        self.out_proj.weight.data.copy_(sd["classifier.out_proj.weight"])
        self.out_proj.bias.data.copy_(sd["classifier.out_proj.bias"])

    def predict_band(self, path: Path) -> str:
        import torch

        audio = read_mono_16k(path)[: DNSMOS_SR * 10]
        inputs = self.extractor(audio, sampling_rate=DNSMOS_SR, return_tensors="pt", padding=True)
        with torch.no_grad():
            hidden = self.backbone(inputs.input_values.to(self.device)).last_hidden_state.mean(dim=1)
            logits = self.out_proj(torch.tanh(self.dense(hidden)))
            age = float(logits[0, 0].item()) * 100.0
        return age_to_band(age)


def compute_acting_range(clips: list[Path]) -> float:
    """Per-speaker F0 semitone range + RMS energy variance across clips."""
    import librosa

    f0_vals: list[np.ndarray] = []
    clip_rms_db: list[float] = []
    for clip in clips[:12]:
        try:
            y = read_mono_16k(clip)
        except Exception:
            continue
        if len(y) < DNSMOS_SR * 0.5:
            continue
        rms = float(np.sqrt(np.mean(y**2)) + 1e-8)
        clip_rms_db.append(20.0 * math.log10(rms))
        f0 = librosa.yin(y, fmin=65.0, fmax=480.0, sr=DNSMOS_SR, frame_length=1024, hop_length=256)
        frame_rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=256)[0]
        voiced = f0[(frame_rms > 0.01) & (f0 > 70.0) & (f0 < 470.0)]
        if len(voiced) >= 5:
            f0_vals.append(voiced)

    if not f0_vals:
        return 0.0
    all_f0 = np.concatenate(f0_vals)
    p10, p95 = np.percentile(all_f0, [10, 95])
    f0_range_st = 12.0 * math.log2(max(p95, 1.0) / max(p10, 1.0))
    rms_var = float(np.std(clip_rms_db)) if len(clip_rms_db) > 1 else 0.0
    return round(float(f0_range_st + 0.5 * rms_var), 3)


def build_reference_clip(clips: list[Path], out_path: Path, *, target_min_s: float = 6.0, target_max_s: float = 10.0) -> Path:
    """Concatenate clean clips (with 0.25 s silence) into a 6-10 s 24 kHz WAV reference."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    target_sr = 24000
    gap = np.zeros(int(0.25 * target_sr), dtype=np.float32)
    parts: list[np.ndarray] = []
    total_s = 0.0

    for clip in clips:
        x, sr = sf.read(str(clip), dtype="float32", always_2d=True)
        mono = _resample(x.mean(axis=1), sr, target_sr)
        dur = len(mono) / target_sr
        if total_s == 0.0 and dur >= target_min_s:
            if dur > target_max_s:
                mono = mono[: int(target_max_s * target_sr)]
            parts.append(mono)
            total_s = len(mono) / target_sr
            break
        if parts:
            parts.append(gap)
            total_s += 0.25
        parts.append(mono)
        total_s += dur
        if total_s >= target_min_s:
            break

    combined = np.concatenate(parts) if parts else np.zeros(target_sr * 6, dtype=np.float32)
    if len(combined) > int(target_max_s * target_sr):
        combined = combined[: int(target_max_s * target_sr)]
    peak = float(np.abs(combined).max())
    if peak > 0:
        combined = combined * (0.9 / peak)
    sf.write(str(out_path), combined, target_sr, subtype="PCM_16")
    return out_path


def _collect_speaker_clips(voice: BankVoice, source: str, voice_root: Path) -> list[Path]:
    clips: list[Path] = []
    if voice.emotion_clips:
        # Prefer neutral + strong emotions for diverse acting range & clean ref
        for key in ("neutral", "calm", "happy", "angry", "sad", "fear"):
            if key in voice.emotion_clips:
                clips.append(voice.emotion_clips[key])
        for p in voice.emotion_clips.values():
            if p not in clips:
                clips.append(p)
    if voice.reference_clip is not None and voice.reference_clip not in clips:
        clips.insert(0, voice.reference_clip)

    # For VCTK / LibriTTS-R / Hi-Fi TTS, gather sibling clips in the speaker directory
    if len(clips) < 4 and voice.reference_clip is not None:
        spk_dir = voice.reference_clip.parent
        if source == "libritts_r":
            spk_dir = voice.reference_clip.parent.parent
        elif source == "hifitts":
            spk_dir = voice.reference_clip.parent.parent
        for ext in ("*.wav", "*.flac"):
            for p in sorted(spk_dir.rglob(ext)):
                if "_mic2" in p.name:
                    continue
                if p not in clips:
                    clips.append(p)
                if len(clips) >= 12:
                    break
    return clips[:12]


def cap_accents(entries: list[dict[str, Any]], max_other_ratio: float = 0.10) -> list[dict[str, Any]]:
    """Keep all US/Canadian speakers; cap non-US/Canadian speakers at <=10% of the kept bank."""
    us_ca = [e for e in entries if e["accent"].casefold() in US_CANADIAN_ACCENTS]
    other = [e for e in entries if e["accent"].casefold() not in US_CANADIAN_ACCENTS]
    other.sort(key=lambda e: e["acting_range"], reverse=True)
    if not us_ca:
        return entries
    max_other = int(math.floor((max_other_ratio / (1.0 - max_other_ratio)) * len(us_ca)))
    return us_ca + other[:max_other]


def build_catalogue(
    voice_root: Path,
    pocket_trial_dir: Path,
    out_json: Path,
    refs_dir: Path,
    *,
    sources: tuple[str, ...] = ("cremad", "vctk", "libritts_r", "hifitts", "ravdess"),
    device: str = "cpu",
) -> list[dict[str, Any]]:
    scorer = DnsmosScorer()
    min_ovrl, min_bak = derive_dnsmos_thresholds(pocket_trial_dir, scorer)
    accent_clf = AccentClassifier(device=device)
    age_clf = AgeClassifier(device=device)

    stats: dict[str, int] = {"fetched": 0, "kept_noise": 0, "kept_final": 0}
    candidates: list[dict[str, Any]] = []

    for source in sources:
        sub = voice_root / source
        if not sub.is_dir():
            continue
        bank = load_bank(source, voice_root)
        licence = BANK_LICENCES[source]
        comm_ok = is_commercial_ok(source)

        for voice in bank.voices:
            stats["fetched"] += 1
            clips = _collect_speaker_clips(voice, source, voice_root)
            if not clips:
                continue

            clean_clips: list[tuple[dict[str, float], Path]] = []
            for clip in clips:
                sc = scorer.score_file(clip)
                if sc["ovrl"] >= min_ovrl and sc["bak"] >= min_bak:
                    clean_clips.append((sc, clip))
            if not clean_clips:
                continue

            stats["kept_noise"] += 1
            clean_clips.sort(key=lambda item: item[0]["ovrl"], reverse=True)
            best_dnsmos = clean_clips[0][0]
            kept_paths = [p for _, p in clean_clips]

            if source in ("vctk", "cremad", "ravdess") and voice.accent:
                accent = voice.accent.casefold()
                if accent == "american":
                    accent = "us"
                elif accent == "canadian":
                    accent = "canada"
                elif accent == "north american":
                    accent = "us"
            else:
                accent = accent_clf.predict(kept_paths[0])

            age_band = age_clf.predict_band(kept_paths[0])
            acting_range = compute_acting_range(kept_paths)
            ref_path = build_reference_clip(kept_paths, refs_dir / f"{voice.speaker_id}.wav")

            candidates.append(
                {
                    "id": voice.speaker_id,
                    "source": source,
                    "licence": licence,
                    "commercial_ok": comm_ok,
                    "gender": voice.gender,
                    "accent": accent,
                    "age_band": age_band,
                    "dnsmos": best_dnsmos,
                    "acting_range": acting_range,
                    "ref_path": str(ref_path),
                }
            )

    final_entries = cap_accents(candidates, max_other_ratio=0.10)
    final_entries.sort(key=lambda e: e["acting_range"], reverse=True)
    stats["kept_final"] = len(final_entries)

    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(final_entries, indent=2), encoding="utf-8")

    print(f"Catalogue summary: fetched={stats['fetched']}, after_noise={stats['kept_noise']}, final={stats['kept_final']}")
    return final_entries


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--voice-root", type=Path, default=Path("data/voice"))
    parser.add_argument("--pocket-trial", type=Path, default=Path("data/novels/RI/audio/pocket_trial"))
    parser.add_argument("--out", type=Path, default=Path("data/voice/catalogue.json"))
    parser.add_argument("--refs-dir", type=Path, default=Path("data/voice/refs"))
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    build_catalogue(args.voice_root, args.pocket_trial, args.out, args.refs_dir, device=args.device)


if __name__ == "__main__":
    main()
