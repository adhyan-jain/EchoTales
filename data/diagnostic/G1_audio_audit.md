# G1 audio audit (Run 2, Part G)

CPU and code reading only. Nothing was synthesised or listened to. Counts come from `data/diagnostic/B_provenance.md` (audio section). Code is under `packages/pipeline/src/echotales/pipeline/voice/` (abbreviated `voice/`).

## 1. Current stack

| item | value | where |
|---|---|---|
| engine | `chatterbox` (default), `stub`, `elevenlabs` | `voice/engine.py::get_engine` |
| model actually loaded | `ChatterboxTTS.from_pretrained` = the ORIGINAL 0.5B Chatterbox. `model_id="turbo"` is a dataclass field that is never read, so the docstring claim "turbo default" is false. | `voice/engine.py::ChatterboxEngine._ensure_model` |
| installed package | `chatterbox-tts 0.1.7` (has `tts_turbo.py` and `mtl_tts.py`, unused); HF cache holds only `ResembleAI/chatterbox` (original) | `.venv`, `~/.cache/huggingface/hub` |
| narrator | `hifitts9136` (`config.json` `voice.narrator`, read into `Settings.voice_narrator`) | `config.json`, `pipeline/config.py:68` |
| voice bank | `audiobook` = Hi-Fi TTS + LibriTTS-R (CC BY 4.0), all voices stamped `ASSUMED_READER_AGE=35`, read speech, no emotion recordings | `voice/bank.py`, `data/novels/RI/audio_showcase/run.json` |
| RI ch1 showcase (2026-11-22) | 95 lines, `hifitts9136` 66 (narrator), `hifitts8051` 13, `libritts_r174` 8, others 1-2 each | `data/novels/RI/audio_showcase/manifest.jsonl` |
| LotM ch1 audio (2026-09-01) | 88 lines, VCTK `p227` voices 85/88 (narrator AND the protagonist's inner monologue), 3 other VCTK voices; the `emotion` field is absent on all 88 | `data/novels/LOTM/audio/manifest.jsonl` |
| compute | 8 GB GPU; ollama must not be resident; `ChatterboxEngine.close()` frees VRAM | `engine.py` |

Reference clips: `BankVoice.clip_for(emotion)` returns the speaker's emotion clip when the bank has one; Hi-Fi TTS and LibriTTS-R have none, so every line of a voice is cloned from the same neutral read-speech clip (manifest `reference_clip` is one flac per voice). The ~5 s clone prompt therefore fixes timbre AND baseline prosody.

## 2. How emotion is passed

1. The reader labels each span `(emotion, intensity 1-3)` in EARS-22 names (`reader/delivery_pass.py`, read by `store.span_emotions` in `voice/runner.py`, default `("neutral", 1)`).
2. `voice/delivery.py::settings_for` maps that to ONE pair of Chatterbox dials: `exaggeration` and `cfg_weight` (tables `_BY_INTENSITY`, `_BY_INTENSITY_LOW`, `_NARRATION_MOOD`), plus a post-hoc `pitch_semitones` and `tempo_ratio`. Precedence: delivery marker (non-negotiable 10) > reader emotion > terminal punctuation (`!` -> 0.75/0.40, `?` -> 0.55) > extraversion offset (+-0.10).
3. `EMOTION_FOR_POLARITY` would pick an emotion reference clip (angry, whisper, fear) but only for banks with performances (CREMA-D, EARS). The shipped audiobook bank has none, so this lever is dead on the showcase stack.
4. The scene-breakdown `tone` field (e.g. `furious`, `solemn_prayer`, `dread_ominous`; 29 distinct values across RI ch1 s1-s3 and LotM s1 in `data/gold/breakdowns/`) is NOT consumed by the voice stage at all. Voice reads only the reader's emotion labels from the store. Gap: the richest per-line tone data never reaches TTS.
5. Showcase result: 48/95 lines `neutral`; (exaggeration, cfg) pairs collapse to a handful of values (0.46/0.52 for 47 lines = narration; 0.52/0.50, 0.4/0.6, 0.65/0.4, 1.0/0.2, 0.85/0.3).
6. Non-verbals: none. No field, no tag, no code path (grep for laugh/sigh/gasp in `voice/` and `reader/` finds only a comment in `bank.py`). Text with "laughing" is read as words.

## 3. Timing

- Per-line: no duration target is given to the engine. Pace is policed after the fact: `voice/levels.py::synthesize_checked` retries up to 2 times when chars-per-second leaves `qa.PACE_BAND` (expected 16 cps) and keeps the closest take.
- `tempo_ratio` is computed in `delivery.py` but `modulate_prosody(..., allow_timestretch=False)` default means tempo is IGNORED unless a caller opts in; the runner call passes no flag, so only `pitch_semitones` (rubberband, needs ffmpeg built with librubberband; silently a no-op otherwise, one printed note) is applied. `tempo` rationale strings ("pace 1.12") therefore describe settings that never touch audio.
- Long text: `split_for_tts` cuts at 300 chars (sentence, clause, space) and joins pieces with 0.25 s of silence inside `ChatterboxEngine.synthesize`.
- Between lines (`voice/export.py::gaps_for`): 0.25 same speaker, 0.45 speaker change, 0.6 paragraph, 1.4 scene (block gap > 1). Gaps are keyed on block index, not on breakdown scene boundaries or time jumps.
- `voice/timing.py::build_timing` derives per-line start/end from the wav durations for the video compositor.

## 4. Mixing chain

synth (24 kHz PCM16, `torchaudio.save` with explicit PCM_S) -> `modulate_prosody` pitch only -> `levels.normalise_file` per line to -20 LUFS (gain cap 18 dB, peak ceiling 0.95) -> `chapter_track` concatenates with silence gaps (no crossfade, no room tone) -> optional `normalise_chapter_track` two-pass loudnorm to the export target (`master_loudness` flag; default off in `chapter_track`) -> `export_m4b`. No ambience, SFX, music, ducking, reverb or per-scene EQ exist.

## 5. Failures by Part B category, with code path

Figures: B_provenance.md, RI = `audio_showcase` (95 lines, 29 dialogue-with-plan lines), LotM = Sept stack.

| category | measured | cause and code path |
|---|---|---|
| wrong_speaker_voice | RI 16/29 (55%), vs Sonnet plan, not gold | 3 at KB (e.g. `1:3:0` labelled Fang Yuan, plan says `accuser_female_4`), 13 at audio-script. `voice/attribution.py` + `speaker_index` + `cast_voices`: anonymous accusers become `Unknown Speaker N` slots from `anon_voices`/`_slot_voice` in `runner.py`; unknown-gender characters drawn from both genders (casting.txt: "2 characters have no known gender"). |
| voice_inconsistent | RI 1/29 | Clan Head `hifitts11697` at line 37 vs `hifitts6670` at 68/78: anonymous/epithet slot assigned per slot id in `runner.py::anon_voices`, not per character identity. |
| emotion_flat | RI 1/29; LotM 30/30 (100%) | RI: neutral where the plan says `defiance` (line 25) via `span_emotions` default `("neutral",1)`. LotM: stack predates the reader emotion field (emotion None on 88/88). Root: tone from breakdowns unused (section 2.4); read-speech reference clip pins baseline prosody (section 1). |
| emotion_wrong | NOT MEASURED | needs listening. Likely path: `exaggeration` is an intensity scaler around the clone clip, not an emotion selector, so `anger`, `fear`, `joy` at high exaggeration can all sound like "louder neutral". |
| nonverbal_missing | RI 6/6, LotM 2/2 (100%) | no nonverbal channel in the audio script, `AudioLine`, `SynthesisRequest` or `ChatterboxEngine` (section 2.6). Original Chatterbox has no tag vocabulary; the Turbo variant does, but is not loaded. |
| pacing_timing | RI 4/95 (4%), LotM 29/75 (39%) >220 wpm | no duration conditioning; `synthesize_checked` only retries 2x on 16 cps band; tempo ignored (section 3); exaggeration up speeds speech (documented in `delivery.py`), so `exclamation` lines (0.75 or higher) are the fast ones. |
| pronunciation | NOT MEASURED | no ASR installed (faster-whisper/whisper absent; only `openai/whisper-base.en` weights in HF cache, loadable via `transformers 5.15`). Names like `Fang Yuan` go to the model as plain English text; no lexicon/G2P override anywhere in `voice/`. |
| audio_artifact | RI 74/95 (78%), LotM 72/88 (82%) peak > -1 dBFS (proxy) | `normalise_file` PEAK_CEILING 0.95 = -0.45 dBFS is above the -1 dBFS test, so the proxy is nearly always tripped by design; audible artifacts unmeasured. Genuine risk: rubberband pitch shifts and chunk joins (`engine.py` 0.25 s gap, hard cuts). |
| mix_balance | RI chapter.wav -21.5 LUFS vs -16 target, per-line spread 5.8 LU | per-line -20 LUFS target (`levels.TARGET_LUFS`), chapter mastering off by default in `chapter_track(master_loudness=False)`, no ducking. LotM chapter mix passes. |

## 6. Bottom line

- 65% of all labelled failures sit at the TTS stage (`B_provenance.md`), but most are clip-risk proxies; the high-confidence, high-severity audio failures are (a) speaker mis-casting upstream of TTS, (b) zero non-verbal support, (c) emotion unreachable through a read-speech clone prompt plus one dial, (d) mastering not run.
- Cheap truths to fix before any model swap: `model_id` field is dead, `tempo_ratio` is dead, breakdown `tone` is unconsumed, `master_loudness` default off.
