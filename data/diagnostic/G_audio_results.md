# Part G audio results (G2 to G6)

Measured 2026-12-05 on an RTX 4060 8 GB, one GPU job at a time, repo `.venv` untouched, seeds fixed (1234 + line index).
Everything below comes from `G2_results.json`, `G2_G4_analysis.json`, `G3_casting.json`, `G5_mix_results.json`
(all in this folder) and the code in `scripts/diagnostic/part_g*.py`. No audio is committed.

**Answer first:** keep Chatterbox, and switch the default engine to Chatterbox Turbo. It is 2.2 times faster, has lower
WER and never clipped, but it is 10 LU too quiet, so a -16 LUFS master is mandatory. Three other engines and the SER
model could not be run (evidence below). The biggest shipped defects are not the engine: the cast collapses 19 gold
speakers onto 7 voices with 2 of 10 gender mismatches, and there is no loudness master, room tone or ducking.

## G2 engine table (30 frozen lines per row; WER over the 25 lines with a spoken-text reference)

| Run | RTF median | Peak VRAM GB | WER mean (n=25) | Lines WER >= 0.2 | Speaker sim | LUFS median | Lines clipping (n=30) | Peak over -1 dB (n=30) |
|---|---|---|---|---|---|---|---|---|
| Original, flat dials (shipped) | 0.670 | 3.89 | 0.050 | 2 | 0.879 | -19.9 | 3 | 15 |
| Original, tone-driven dials | 0.685 | 3.89 | 0.058 | 2 | 0.865 | -18.6 | 11 | 19 |
| Turbo, flat | 0.303 | 3.47 | 0.032 | 2 | 0.869 | -26.2 | 0 | 1 |
| Turbo, tone tags | 0.301 | 3.47 | 0.040 | 2 | 0.872 | -25.9 | 0 | 1 |
| Turbo, tags removed | 0.301 | 3.47 | 0.035 | 2 | 0.864 | -26.5 | 0 | 1 |

Load time: original 17.6 s, Turbo 12.5 s. Per-line loudness spread (LU, max minus min over 30 lines): original 30.0,
Turbo 11.7. RTF includes the first-call overhead of each line, so it is conservative. Speaker similarity is the cosine
of the Chatterbox VoiceEncoder between the clip and the reference voice, so it measures voice stability, not
naturalness. WER uses `whisper-base.en`, a small proxy: names such as "Spring Autumn Cicada" are mis-heard, which is
why both engines have the same 2 lines above 0.2.

## G2 not run (measured evidence)

| Item | Status | Evidence |
|---|---|---|
| IndexTTS-2.5 | NOT RUN | per-engine venv install stalled over 1 h, killed; 5.5 GB weights never started (0.1 to 0.3 MB/s) |
| CosyVoice3 | NOT RUN | 2.6 GB of about 5.3 GB downloaded, no venv (pinned requirements conflict with repo torch) |
| Orpheus 3B | NOT RUN | no nvcc, vLLM and flash-attn are source builds, fp16 about 6.5 GB does not fit 8 GB with context, no 4-bit build shipped |
| SER (superb/wav2vec2-base-superb-er) | NOT RUN | 378 MB download sat at 0 bytes (stalled) when the budget ran out; every SER field is "NOT RUN", none was estimated |
| Voice design (instruction-driven voices) | NOT RUN | no installed engine supports it |

## Non-verbal tags (Turbo, 8 tagged lines in the set)

| Tag | Valid Turbo token | Spoken aloud by mistake | Lines | Effect |
|---|---|---|---|---|
| [laugh] | yes | no | 3 (L04, L06, L25) | audio 0.4 to 1.8 s longer, ASR transcribes a laugh ("Hahaha") in L06 and "Ha, ha, ha" in L25 (no-tag run gave "Heh heh heh"); L04 unchanged text |
| [chuckle] | yes | no | 1 (L05) | 0.24 s longer, no audible text change |
| [gasp] | yes | no | 1 (L26) | 0.24 s shorter, no evidence of an effect |
| [sigh] | yes | no | 1 (L29) | 0.04 s difference, no evidence of an effect |
| [sob] | NO (not a Turbo token) | yes | 1 (L27) | read aloud as a word |
| [scream] | NO | yes | 1 (L28) | read aloud, 1.24 s longer |

Result: 6 of 8 tags are valid tokens and none of those 6 was spoken aloud; only [laugh] has audible evidence (n=3).
Style tokens (angry, fear, surprised) change F0 range only weakly (see G4). The original model has no tag support.

## G3 voice casting (RI cast, 7 roles)

- Pool: 48 voices (38 LibriTTS-R dev-clean, 10 Hi-Fi TTS), all CC BY 4.0 with public-domain LibriVox sources. No real
  voice actor is cloned. Voice design NOT RUN (see above); the Chatterbox default voice has no gender label, so it was not cast.
- Method: gender from the gold breakdowns, first role takes the most self-consistent speaker (at least 4 clips), each
  later role takes the allowed speaker farthest from all voices already cast (VoiceEncoder cosine).
- Result: 7 of 7 roles identified correctly by nearest-neighbour on a held-back reference clip (own similarity 0.86 to
  0.95, best other 0.61 to 0.70). Pairwise cosine between cast voices: mean 0.638, max 0.697.

| Role | Voice | Gender | Own sim | Best other |
|---|---|---|---|---|
| narrator | hifitts11697 | F | 0.931 | 0.682 |
| fang_yuan | libritts_r5536 | M | 0.862 | 0.608 |
| gu_yue_bo | hifitts6671 | M | 0.946 | 0.638 |
| accuser_1 | libritts_r2277 | F | 0.910 | 0.627 |
| accuser_female_4 | hifitts8051 | F | 0.940 | 0.687 |
| elder_a | libritts_r422 | M | 0.881 | 0.698 |
| elder_b | hifitts6097 | M | 0.950 | 0.691 |

**Shipped cast audit (RI showcase manifest):** 19 distinct gold speaker references are mapped onto 7 voices; 2 of 10
dialogue lines with a known gold gender get a voice of the wrong gender; Fang Yuan is split across two voices (libritts_r174 and libritts_r251, one
labelled "unconfirmed"). Caveat: 10 lines is a small denominator.

## G4 tone-driven emotion

- Tone lexicon (`tone_to_emotion`) covers 102 of 102 distinct gold `tone` strings (81 emotional, 21 neutral, 0 unmapped).
  Caveat: the lexicon was built while looking at the same 102 strings, so this is coverage, not held-out accuracy.
- On the 30 test lines, 19 get a non-neutral emotion. Control mapping per engine:
  - Original: exaggeration and cfg_weight, for example anger 3 gives (1.0, 0.2), fear 2 gives (0.85, 0.3), serenity 1
    gives (0.55, 0.45). It changed the dials on 19 lines.
  - Turbo: style token from the emotion (angry, fear, surprised, laugh and so on) prefixed to the text; 17 lines tagged.
- Measured effect (Cohen's d, 9 high-arousal lines against 11 low-arousal lines, indicative only):

| Run | d F0 range | d RMS range | d speech rate | d LUFS |
|---|---|---|---|---|
| Original flat | -0.49 | 0.18 | -0.02 | 1.02 |
| Original tone | 0.38 | 0.62 | -0.28 | 0.83 |
| Turbo flat | 0.46 | -0.07 | -0.24 | 0.60 |
| Turbo tone | 0.08 | -0.10 | -0.22 | 0.76 |

  The original's tone dials move F0 range and RMS range in the intended direction (F0 range d from -0.49 to +0.38), but
  at the cost of clipping on 11 of 30 lines (3 of 30 flat). Turbo's tags do not move F0 or RMS measurably (n=9 against
  11). Emotion recognition accuracy: NOT RUN (SER model not downloaded), so "fits the emotion" is only answerable by the
  blind sheet.

## G5 mix chain (RI ch1 blocks 17 to 22, 8 lines, 70.2 s)

| Metric | Before (shipped assembly) | After (chain) |
|---|---|---|
| Integrated LUFS | -21.7 | -16.1 |
| Loudness range (LU) | 5.8 | 5.5 |
| Sample peak (dBFS) | -0.45 | -1.0 |
| Clip fraction | 0.0 | 0.0 |
| Digital-silence fraction | 4.5 % | 0.0 % |
| Noise floor in gaps (dB) | -240 (digital zero) | -36 |
| Per-line LUFS spread (LU, n=8) | 3.8 | 3.5 |

Chain: room tone at -58 dB, procedural wind bed 25 dB under speech and ducked a further 8 dB while a voice is active
(attack 50 ms, release 350 ms), robe_flap at the start and a gong at the end of "I failed in the end", lookahead
limiter at -1 dBFS, gain to -16 LUFS. Sample peak, not true peak, is reported.

SFX sources: all procedural (generated by `part_g_lib.py`), no licence needed, no third-party audio used. The CC0
fetch was attempted and failed: kenney.nl returned HTTP 403, a Wikimedia Commons search returned no CC0 ambience or
SFX. So whether a recorded CC0 bed sounds better than a synthetic one is untested. Whether the chain sounds better is
only answerable by the blind sheet (trial Q27, the 70 s passage).

## G6 blind listening

`G6_blind_listening.md`: 27 pairs, A and B randomised, both clips level-matched to -23 LUFS (RMS for clips under 0.4 s).
Sets: S1 original against Turbo (8), S2 Turbo flat against tone tags (6), S3 original flat against tone dials (6), S4
Turbo with tags against no tags (6), S5 mix before against after (1). The key is `G6_blind_key.json`; audio is
regenerated locally in `data/scratch/diagnostic/G6_blind/`. With at most 8 trials per comparison nothing here can be
called significant; the sheet exists to decide the open questions, not to prove them.

## Verdicts

| Engine | Verdict | Why |
|---|---|---|
| Chatterbox original (shipped) | REPLACE as default, keep as fallback | 2.2 times slower, more clipping when emotion dials are on (11 of 30), 30 LU loudness spread |
| Chatterbox Turbo | KEEP, make default | RTF 0.30, WER 0.032, VRAM 3.47 GB, 0 clipped lines; must be loudness-mastered (-26 LUFS) and must not be given [sob] or [scream] |
| IndexTTS-2.5, CosyVoice3, Orpheus | NOT RUN | cannot be judged; no verdict |

## Smallest audio fix set (in order of value)

1. Add the -16 LUFS master with a -1 dBFS limiter to chapter assembly (measured: -21.7 to -16.1 LUFS, no clipping).
2. Gender-constrain casting from the gold breakdowns and give each gold speaker with at least N lines its own voice (fixes 2 of 10 gender mismatches and 19 speakers on 7 voices; the G3 method does this in 7 of 7 roles).
3. Switch the default engine to Turbo, with loudness normalisation per line before assembly.
4. Remove [sob] and [scream] from the tag set (spoken aloud, 2 of 2); keep [laugh] and the style tokens.
5. Wire the breakdown `tone` field into the voice stage (102 of 102 covered); with the original engine a limiter or exaggeration cap is needed because 11 of 30 lines clipped (the cap value is untested).
6. Replace digital silence between lines with room tone and duck a bed under speech (digital silence 4.5 % to 0 %).

## Caveats

- Arousal effect sizes use 9 and 11 lines; treat as indicative.
- The tone lexicon was written looking at the same 102 tones.
- WER is whisper-base.en, a weak proxy; speaker similarity measures stability, not quality.
- Sample peak is not true peak; RTF includes the first-call overhead.
- SER, voice design, and three engines are NOT RUN; no number in this file was estimated for them.
- Nothing here replaces the owner's listening: the G6 sheet is the only measure of "sounds better".
