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
import random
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


def load_turbo():
    from chatterbox.tts_turbo import ChatterboxTurboTTS

    orig_norm = ChatterboxTurboTTS.norm_loudness
    # chatterbox 0.1.7 returns float64 here under numpy 2, which the float32 S3 tokenizer rejects (measured crash).
    ChatterboxTurboTTS.norm_loudness = lambda self, w, s, target_lufs=-27: np.asarray(
        orig_norm(self, w, s, target_lufs), dtype=np.float32
    )
    return ChatterboxTurboTTS.from_local(str(TURBO_DIR), "cuda")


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
        model = load_turbo()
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


# ----- G3 casting ---------------------------------------------------------------------------------------------------

#: RI ch1 roles with the gender the gold breakdowns state (unknown stays open). gold_line is the breakdown line_id whose
#: text is synthesised for the identification test.
ROLES = [
    {"role": "narrator", "gender": {"F", "M"}, "gold": ("narr", None)},
    {"role": "fang_yuan", "gender": {"M"}, "gold": ("ri_ch01_s1", 22.0)},
    {"role": "gu_yue_bo", "gender": {"M"}, "gold": ("ri_ch01_s2", 62.0)},
    {"role": "accuser_1", "gender": {"F", "M"}, "gold": ("ri_ch01_s1", 0.0)},
    {"role": "accuser_female_4", "gender": {"F"}, "gold": ("ri_ch01_s1", 3.0)},
    {"role": "elder_a", "gender": {"F", "M"}, "gold": ("ri_ch01_s2", 45.0)},
    {"role": "elder_b", "gender": {"F", "M"}, "gold": ("ri_ch01_s2", 55.0)},
]
HIFITTS_GENDER = {"92": "F", "8051": "F", "9136": "F", "11614": "F", "11697": "F", "12787": "F",
                  "6097": "M", "9017": "M", "6670": "M", "6671": "M"}  # data/voice/hifitts/README.md, paper Table 2


def voice_pool() -> list[dict]:
    pool = []
    lib = ROOT / "data/voice/libritts_r"
    genders = {r.split("\t")[0]: r.split("\t")[1] for r in (lib / "speakers.tsv").read_text().splitlines()[1:]}
    for d in sorted((lib / "dev-clean").iterdir()):
        clips = sorted(d.rglob("*.wav"))
        if clips:
            pool.append({"voice": f"libritts_r{d.name}", "gender": genders[d.name], "clips": clips,
                         "licence": "CC BY 4.0 (OpenSLR 141, LibriVox public domain source)"})
    for d in sorted((ROOT / "data/voice/hifitts/audio").iterdir()):
        spk = d.name.split("_")[0]
        pool.append({"voice": f"hifitts{spk}", "gender": HIFITTS_GENDER[spk], "clips": sorted(d.rglob("*.flac")),
                     "licence": "CC BY 4.0 (OpenSLR 109, LibriVox public domain source)"})
    return pool


def gold_text(role: dict, narr_text: str) -> str:
    src, line_id = role["gold"]
    if src == "narr":
        return narr_text
    gold = json.loads((ROOT / f"data/gold/breakdowns/{src}.json").read_text())
    return next(u["text"] for u in gold["utterances"] if float(u["line_id"]) == line_id)


def cast(out: Path) -> dict:
    import librosa
    import torch
    from chatterbox.models.voice_encoder import VoiceEncoder
    from safetensors.torch import load_file

    out = out.resolve()
    ve = VoiceEncoder().eval()
    ve.load_state_dict(load_file(str(TURBO_DIR / "ve.safetensors")))

    def emb(path: Path) -> np.ndarray:
        y, _ = librosa.load(str(path), sr=16000)
        return ve.embeds_from_wavs([y], sample_rate=16000, as_spk=True)

    pool = voice_pool()
    for v in pool:
        e = np.stack([emb(c) for c in v["clips"]])
        v["mean"] = e.mean(0) / np.linalg.norm(e.mean(0))
        v["consistency"] = float(np.mean([g.cosine(x, v["mean"]) for x in e]))
        v["ref"] = v["clips"][int(np.argmax([g.cosine(x, v["mean"]) for x in e]))]  # medoid clip is the cleanest reference
    chosen: list[dict] = []
    for role in ROLES:
        cands = [v for v in pool if v["gender"] in role["gender"] and v not in chosen]
        if not chosen:
            # a speaker with one or two clips scores 1.0 against itself; ask for four so the score means something
            pick = max((v for v in cands if len(v["clips"]) >= 4), key=lambda v: v["consistency"])
        else:
            pick = max(cands, key=lambda v: min(1 - g.cosine(v["mean"], c["mean"]) for c in chosen))
        chosen.append(pick)
    rows = [json.loads(x) for x in (ROOT / "data/novels/RI/audio_showcase/manifest.jsonl").read_text().splitlines()]
    narr = next(r["text"] for r in rows if r["speaker_label"] == "narrator")
    shipped = shipped_audit(rows, {v["voice"]: v for v in pool})

    model = load_turbo()
    texts, wavs = {}, {}
    torch.cuda.reset_peak_memory_stats()
    for i, (role, v) in enumerate(zip(ROLES, chosen, strict=True)):
        texts[role["role"]] = gold_text(role, narr)
        torch.manual_seed(SEED + i)
        path = out / f"cast_{role['role']}.wav"
        _write_pcm16(path, model.generate(texts[role["role"]], audio_prompt_path=str(v["ref"])), model.sr)
        wavs[role["role"]] = path
    ident = []
    for role, v in zip(ROLES, chosen, strict=True):
        e = emb(wavs[role["role"]])
        sims = {c["voice"]: g.cosine(e, c["mean"]) for c in chosen}
        ident.append({"role": role["role"], "voice": v["voice"], "gender": v["gender"], "nearest": max(sims, key=sims.get),
                      "sim_own": round(sims[v["voice"]], 4), "sim_best_other": round(max(x for k, x in sims.items() if k != v["voice"]), 4)})
    pair = [g.cosine(a["mean"], b["mean"]) for i, a in enumerate(chosen) for b in chosen[i + 1 :]]
    doc = {
        "method": ("pool = 38 LibriTTS-R dev-clean + 10 Hi-Fi TTS speakers, both CC BY 4.0 with public-domain LibriVox sources. "
                   "Role gender from the gold breakdowns (unknown left open). First role takes the speaker with the most "
                   "self-consistent clips; every later role takes the allowed speaker farthest (min cosine distance, "
                   "Chatterbox VoiceEncoder) from all voices already cast. Reference clip = the speaker's medoid clip. "
                   "Voice design: NOT RUN (no engine with voice-design instructions was installable). Built-in voice: "
                   "the Chatterbox default conds.pt is in the weights but has no gender label, so it was not cast."),
        "chosen": [{"role": r["role"], "voice": v["voice"], "gender": v["gender"], "ref": str(v["ref"].relative_to(ROOT)),
                    "consistency": round(v["consistency"], 4), "licence": v["licence"]} for r, v in zip(ROLES, chosen, strict=True)],
        "identification": ident,
        "identified": sum(i["nearest"] == i["voice"] for i in ident), "n_roles": len(ident),
        "pairwise_cosine_max": round(max(pair), 4), "pairwise_cosine_mean": round(float(np.mean(pair)), 4),
        "shipped_audit": shipped, "pool_size": len(pool),
        "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 1e9, 3),
    }
    (ROOT / "data/diagnostic/G3_casting.json").write_text(json.dumps(doc, indent=1))
    return doc


def shipped_audit(rows: list[dict], pool: dict) -> dict:
    """The 2026-11-22 RI ch1 showcase cast checked against the gold gender of each line's speaker."""
    gold: dict[int, str] = {}
    refs: dict[int, str] = {}
    for s in ("ri_ch01_s1", "ri_ch01_s2", "ri_ch01_s3"):
        for u in json.loads((ROOT / f"data/gold/breakdowns/{s}.json").read_text())["utterances"]:
            gold[int(u["block_index"])] = u["gender"]
            refs[int(u["block_index"])] = u["speaker_ref"]
    known = bad = 0
    voices: dict[str, set] = {}
    for r in rows:
        if r["span_type"] != "DIALOGUE" or r["block_index"] not in gold:
            continue
        want = gold[r["block_index"]]
        voices.setdefault(r["voice"], set()).add(r["speaker_label"])
        if want in ("male", "female"):
            known += 1
            bad += pool[r["voice"]]["gender"] != ("M" if want == "male" else "F")
    used = {r["block_index"]: r["voice"] for r in rows if r["span_type"] == "DIALOGUE" and r["block_index"] in refs}
    return {"gold_distinct_speaker_refs": len(set(refs.values())), "distinct_voices_used": len(set(used.values())),
            "dialogue_lines_with_known_gold_gender": known, "gender_mismatch": bad,
            "voice_gender": {v: pool[v]["gender"] for v in voices}, "labels_per_voice": {v: sorted(s) for v, s in voices.items()}}


# ----- G6 blind listening sheet ------------------------------------------------------------------------------------

GROUPS = {
    "S1": ("engine", "cb_orig_flat", "cb_turbo_flat", ["L01", "L07", "L09", "L11", "L13", "L15", "L17", "L19"]),
    "S2": ("tone_turbo", "cb_turbo_flat", "cb_turbo_tone", None),
    "S3": ("tone_orig", "cb_orig_flat", "cb_orig_tone", None),
    "S4": ("tag", "cb_turbo_notag", "cb_turbo_flat", ["L04", "L05", "L06", "L25", "L26", "L29"]),
}
BLIND_LEVEL_LUFS = -23.0  # both clips of a pair are set to the same loudness so level cannot decide the vote


def _level_match(a: np.ndarray, b: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    import pyloudnorm as pyln

    m = pyln.Meter(sr)

    def level(x: np.ndarray) -> float:
        # BS.1770 needs 0.4 s of audio; a shorter clip (a 0.3 s "Ah!") falls back to RMS dB so it can still be level-matched
        return m.integrated_loudness(x) if x.shape[0] >= int(0.4 * sr) else 20 * np.log10(np.sqrt((x**2).mean()) + 1e-9)

    a, b = (x * g.db_to_lin(BLIND_LEVEL_LUFS - level(x)) for x in (a, b))
    peak = max(np.abs(a).max(), np.abs(b).max())
    scale = min(1.0, 0.97 / peak) if peak else 1.0
    return a * scale, b * scale


def build_sheet(results: Path, audio_dir: Path, sheet_md: Path, key_json: Path) -> dict:
    import soundfile as sf

    res = json.loads(results.read_text())
    lines = {line.id: line for line in load_lines()}
    by = {k: {r["id"]: r for r in v["lines"]} for k, v in res["runs"].items()}
    synth_orig = json.loads((ROOT / "data/scratch/diagnostic/G_runs/synth_cb_orig.json").read_text())["conds"]
    dials = {f"cb_orig_{c}": {r["id"]: (r["exaggeration"], r["cfg_weight"]) for r in rows_} for c, rows_ in synth_orig.items()}
    dials.update({k: {} for k in by if k not in dials})
    audio_dir = audio_dir.resolve()
    audio_dir.mkdir(parents=True, exist_ok=True)
    trials, key = [], {}
    n = 0
    for gid, (name, ca, cb, ids) in GROUPS.items():
        if ids is None:  # only lines where the tone mapping changed a control
            ids = [i for i in by[ca] if by[ca][i]["prompt"] != by[cb][i]["prompt"] or dials[ca].get(i) != dials[cb].get(i)][:6]
        _, k = g.blind_trials({c: [f"data/scratch/diagnostic/G_runs/{c}/{i}.wav" for i in ids] for c in (ca, cb)},
                              seed=20261205 + len(trials))
        for kk in k.values():
            n += 1
            new = f"Q{n:02d}"
            ya, sr = sf.read(ROOT / kk["A_src"])
            yb, _ = sf.read(ROOT / kk["B_src"])
            ya, yb = _level_match(ya, yb, sr)
            sf.write(audio_dir / f"{new}_A.wav", ya, sr, subtype="PCM_16")
            sf.write(audio_dir / f"{new}_B.wav", yb, sr, subtype="PCM_16")
            lid = ids[kk["line_index"]]
            trials.append({"trial": new, "set": gid, "text": lines[lid].text, "A": f"{new}_A.wav", "B": f"{new}_B.wav"})
            key[new] = {"set": gid, "comparison": name, "line": lid, "A": kk["A"], "B": kk["B"]}
    mix_dir = ROOT / "data/scratch/diagnostic/G_runs/mix"
    ya, sr = sf.read(mix_dir / "before.wav")
    yb, _ = sf.read(mix_dir / "after.wav")
    flip = random.Random(20261205).random() < 0.5
    first, second = (("after", yb), ("before", ya)) if flip else (("before", ya), ("after", yb))
    ma, mb = _level_match(first[1], second[1], sr)
    n += 1
    new = f"Q{n:02d}"
    sf.write(audio_dir / f"{new}_A.wav", ma, sr, subtype="PCM_16")
    sf.write(audio_dir / f"{new}_B.wav", mb, sr, subtype="PCM_16")
    trials.append({"trial": new, "set": "S5", "text": "RI ch1 passage, about 70 s", "A": f"{new}_A.wav", "B": f"{new}_B.wav"})
    key[new] = {"set": "S5", "comparison": "mix", "line": "passage", "A": first[0], "B": second[0]}
    key_json.write_text(json.dumps({"note": "Do not open until the sheet is filled in.", "level_match_lufs": BLIND_LEVEL_LUFS,
                                    "key": key}, indent=1))
    rows = "\n".join(f"| {t['trial']} | {t['set']} | {t['text'][:70]} | {t['A']} | {t['B']} |  |  |  |" for t in trials)
    sheet_md.write_text(SHEET_HEAD.format(n=len(trials), audio=audio_dir.relative_to(ROOT), rows=rows))
    return {"trials": len(trials)}


SHEET_HEAD = """# G6 blind listening sheet

Do not open `G6_blind_key.json` until this sheet is filled in. It says which clip is which engine, setting or mix.

- **Trials:** {n}. Each is one pair, A and B, in random order. Both clips of a pair are set to the same loudness, so
  louder does not mean better.
- **Where the audio is:** `{audio}/` (local only, never committed). Open `<trial>_A.wav` then `<trial>_B.wav`.
- **How to answer:** write A or B in each column. Write `=` if you cannot tell. Add a few words if something sounds wrong
  (robotic, too loud, wrong emotion, cut off, spoken tag).
- **Sets:** S1 to S4 are single lines of 2 to 8 seconds, S5 is one 70 second passage. Time needed: about 15 minutes.

| Trial | Set | Line (start) | A | B | Natural (A/B/=) | Fits the emotion (A/B/=) | Notes |
|---|---|---|---|---|---|---|---|
{rows}

After filling in, send the sheet back; the key is then used to count wins per comparison with the number of trials as
the denominator (no claim of significance is made for fewer than 20 trials per comparison).
"""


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
    c = sub.add_parser("cast")
    c.add_argument("--out", type=Path, default=ROOT / "data/scratch/diagnostic/G_runs/cast")
    sh = sub.add_parser("sheet")
    sh.add_argument("--audio", type=Path, default=ROOT / "data/scratch/diagnostic/G6_blind")
    an = sub.add_parser("analyse")
    an.add_argument("--results", type=Path, default=ROOT / "data/diagnostic/G2_results.json")
    an.add_argument("--out", type=Path, default=ROOT / "data/diagnostic/G2_G4_analysis.json")
    a = ap.parse_args(argv)
    if a.cmd == "cast":
        d = cast(a.out)
        print(d["identified"], "/", d["n_roles"], d["shipped_audit"])
        return 0
    if a.cmd == "sheet":
        print(build_sheet(ROOT / "data/diagnostic/G2_results.json", a.audio, ROOT / "data/diagnostic/G6_blind_listening.md",
                          ROOT / "data/diagnostic/G6_blind_key.json"))
        return 0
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
