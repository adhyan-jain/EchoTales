# Part B: provenance of failures (RI ch1, LotM ch1)

Date 2026-12-05. Built by `python -m scripts.diagnostic.provenance` from `data/diagnostic/B_labels.json` (written by `scripts/diagnostic/build_b_labels.py`).
Every ratio is failing/denominator; FAIL(0/0) means no denominator. single labeller (Claude), sheet-resolution viewing, no VLM, no independent judge (GPU not allowed).

## Method and limits

- Visual: RI primary arm = `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full` (9 panels), second arm = `frozen_sonnet` (9 panels), LotM = newest run with a `lotm_ch01_full` dir = `auto_suite_m16b` (23 panels; m17 has RI only).
- A panel label counts as a failure only when the image contradicts the plan, the breakdown or the source. Panels were viewed on the contact sheets (about 400 px per panel), so small-detail failures (hands, jewellery, text) are under-counted.
- 'First stage' = earliest stage where the wrong information already exists in a stored artifact. RI Opus prompts were rebuilt offline from the stored Opus plans with the repo's compile path (`data/diagnostic/B_prompts_ri_opus.json`, CPU only, stub LLM); RI Sonnet prompts are `data/diagnostic/ri_ch1/05_compiled_prompts.json`. LotM compiled prompts were never stored (`data/diagnostic/lotm_ch1/05_compiled_prompts.md`: NOT PRODUCED), so LotM stages are bounded to 'storyboard or later'.
- Several labels share one root cause (RI scene 3: unscoped world facts reach the boy panels). Label counts are not unique defects; see root-cause list.
- Audio: the newest RI chapter-1 audio is `data/novels/RI/audio_showcase/ch1` (chatterbox, 95 lines + `chapter.wav`). `data/novels/RI/audio/ch1` (97 lines, Sept) is stub output: every file is exactly 150 wpm and -70 LUFS (silence), excluded from counts. LotM audio is `data/novels/LOTM/audio/ch1` (88 real lines, 2026-09-01). Speaker 'ground truth' for RI is the Sonnet audio plan (`data/diagnostic/C_plans/ri/sonnet_audio.json`), not gold, so speaker rows are proxies. Nothing was listened to; no ASR is installed.

## Denominators by group

| group | units | units with >=1 failure |
|---|---|---|
| RI ch1 opus (primary) | 9 | 6/9 (67%) |
| RI ch1 sonnet (second arm) | 9 | 4/9 (44%) |
| LotM ch1 m16b | 23 | 14/23 (61%) |
| RI ch1 audio showcase (chatterbox, 2026-11-22) | 95 | 88/95 (93%) |
| LotM ch1 audio (2026-09-01, p227 stack) | 88 | 85/88 (97%) |
| RI ch1 chapter mix (audio_showcase/ch1/chapter.wav) | 1 | 1/1 (100%) |
| LotM ch1 chapter mix | 1 | 0/1 (0%) |

## Visual: failures by category per group (failing panels labelled / panels checked)

| category | RI ch1 opus (primary) | RI ch1 sonnet (second arm) | LotM ch1 m16b |
|---|---|---|---|
| identity | 1/9 (11%) | 0/9 (0%) | 1/23 (4%) |
| epoch_age | 3/9 (33%) | 0/9 (0%) | 0/23 (0%) |
| attire_leak | 3/9 (33%) | 3/9 (33%) | 0/23 (0%) |
| extra_person | 2/9 (22%) | 2/9 (22%) | 0/23 (0%) |
| missing_person | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| gender | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| expression | 0/9 (0%) | 0/9 (0%) | 1/23 (4%) |
| action_invented | 0/9 (0%) | 0/9 (0%) | 2/23 (9%) |
| prop_misuse | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| must_not_show | 3/9 (33%) | 3/9 (33%) | 0/23 (0%) |
| reveal_spoiled | 1/9 (11%) | 0/9 (0%) | 0/23 (0%) |
| setting_era | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| figurative_literal | 0/9 (0%) | 0/9 (0%) | 1/23 (4%) |
| composition_repetitive | 0/9 (0%) | 0/9 (0%) | 10/23 (43%) |
| lettering | 0/9 (VLM QA baked_text=False on all, measured) | 0/9 (VLM QA baked_text=False on all, measured) | 0/23 (VLM QA baked_text=False on all, measured) |
| caption_invented | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| style_drift | 0/9 (0%) | 0/9 (0%) | 0/23 (0%) |
| anatomy_artifact | 0/9 (0%) | 0/9 (0%) | 2/23 (9%) |

Categories with 0 failures were checked by eye on the sheets; `lettering` is the one measured by the renderer's own QA field. `gender`, `setting_era`, `style_drift`, `caption_invented`, `prop_misuse` found nothing visible at sheet resolution (LotM VLM QA flagged prop_error FAIL on 11/23 panels and setting_error FAIL on 1/23, `data/scratch/ceiling/auto_suite_m16b/autonomous_suite_report.json`; I could not confirm those by eye, so they are not counted as labels).

## Audio: category status and counts

| category | status | group | failing / denominator |
|---|---|---|---|
| wrong_speaker_voice | MEASURED (vs reference Sonnet plan, not gold) | RI ch1 audio showcase (chatterbox, 2026-11-22) | 16/29 (55%) |
| voice_inconsistent | MEASURED (same speaker, two voices) | RI ch1 audio showcase (chatterbox, 2026-11-22) | 1/29 (3%) |
| emotion_flat | MEASURED proxy (label vs plan; missing field) | RI ch1 audio showcase (chatterbox, 2026-11-22) | 1/29 (3%) |
| emotion_flat | MEASURED proxy (label vs plan; missing field) | LotM ch1 audio (2026-09-01, p227 stack) | 30/30 (100%) |
| emotion_wrong | NOT MEASURED (needs human listening) | all | FAIL(0/0): no measurement |
| nonverbal_missing | MEASURED (planned or text-cued cue vs no field) | RI ch1 audio showcase (chatterbox, 2026-11-22) | 6/6 (100%) |
| nonverbal_missing | MEASURED (planned or text-cued cue vs no field) | LotM ch1 audio (2026-09-01, p227 stack) | 2/2 (100%) |
| pacing_timing | MEASURED proxy (words per second, >220 wpm) | RI ch1 audio showcase (chatterbox, 2026-11-22) | 4/95 (4%) |
| pacing_timing | MEASURED proxy (words per second, >220 wpm) | LotM ch1 audio (2026-09-01, p227 stack) | 29/75 (39%) |
| pronunciation | NOT MEASURED (no local ASR installed; needs human listening) | all | FAIL(0/0): no measurement |
| audio_artifact | MEASURED proxy (sample peak > -1 dBFS); audible artifacts NOT MEASURED | RI ch1 audio showcase (chatterbox, 2026-11-22) | 74/95 (78%) |
| audio_artifact | MEASURED proxy (sample peak > -1 dBFS); audible artifacts NOT MEASURED | LotM ch1 audio (2026-09-01, p227 stack) | 72/88 (82%) |
| audio_artifact | MEASURED proxy (sample peak > -1 dBFS); audible artifacts NOT MEASURED | RI ch1 chapter mix (audio_showcase/ch1/chapter.wav) | 1/1 (100%) |
| mix_balance | MEASURED (chapter LUFS vs -16 target; per-line spread) | RI ch1 chapter mix (audio_showcase/ch1/chapter.wav) | 1/1 (100%) |

## Counts: stage x category (label counts, all groups)

| category | source | KB | breakdown | world | storyboard | prompt | render | audio-script | TTS | mix | total |
|---|---|---|---|---|---|---|---|---|---|---|---|
| action_invented | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 2 |
| anatomy_artifact | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 2 |
| attire_leak | 0 | 0 | 0 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 6 |
| audio_artifact | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 146 | 1 | 147 |
| composition_repetitive | 0 | 0 | 0 | 0 | 10 | 0 | 0 | 0 | 0 | 0 | 10 |
| emotion_flat | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 31 | 0 | 0 | 31 |
| epoch_age | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 0 | 3 |
| expression | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| extra_person | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 4 |
| figurative_literal | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 1 |
| identity | 0 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | 2 |
| mix_balance | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 1 |
| must_not_show | 0 | 0 | 0 | 0 | 0 | 6 | 0 | 0 | 0 | 0 | 6 |
| nonverbal_missing | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 8 | 0 | 0 | 8 |
| pacing_timing | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 33 | 0 | 33 |
| reveal_spoiled | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 |
| voice_inconsistent | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 1 |
| wrong_speaker_voice | 0 | 3 | 0 | 0 | 0 | 0 | 0 | 13 | 0 | 0 | 16 |
| **total** | 0 | 3 | 0 | 0 | 12 | 12 | 14 | 53 | 179 | 2 | 275 |

## Share of failures by first stage

| stage | labels | share of all labels |
|---|---|---|
| source | 0 | 0/275 (0%) |
| KB | 3 | 3/275 (1%) |
| breakdown | 0 | 0/275 (0%) |
| world | 0 | 0/275 (0%) |
| storyboard | 12 | 12/275 (4%) |
| prompt | 12 | 12/275 (4%) |
| render | 14 | 14/275 (5%) |
| audio-script | 53 | 53/275 (19%) |
| TTS | 179 | 179/275 (65%) |
| mix | 2 | 2/275 (1%) |

Per-line clip-risk labels (audio_artifact at TTS) dominate the raw counts; shares excluding them are in `B_provenance.json` key `stage_totals_excl_clip`.

## Top 10 visual failures (severity, then confidence)

| # | unit | category | first stage | image | evidence |
|---|---|---|---|---|---|
| 1 | RI ch1 opus (primary) ri_ch01_s3_p1 | attire_leak | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p1.png` | data/diagnostic/B_prompts_ri_opus.json: compiled prompt for ri_ch01_s3_p1 contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text |
| 2 | RI ch1 opus (primary) ri_ch01_s3_p1 | must_not_show | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p1.png` | plan ri_ch01_s3_p1 forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt (data/diagnostic/B_prompts_ri_opus.json) contains that attire |
| 3 | RI ch1 sonnet (second arm) ri_ch01_s3_p1 | attire_leak | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_sonnet/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p1.png` | data/diagnostic/ri_ch1/05_compiled_prompts.json: compiled prompt for ri_ch01_s3_p1 contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text |
| 4 | RI ch1 sonnet (second arm) ri_ch01_s3_p1 | must_not_show | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_sonnet/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p1.png` | plan ri_ch01_s3_p1 forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt (data/diagnostic/ri_ch1/05_compiled_prompts.json) contains that attire |
| 5 | RI ch1 opus (primary) ri_ch01_s3_p2 | attire_leak | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p2.png` | data/diagnostic/B_prompts_ri_opus.json: compiled prompt for ri_ch01_s3_p2 contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text |
| 6 | RI ch1 opus (primary) ri_ch01_s3_p2 | must_not_show | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p2.png` | plan ri_ch01_s3_p2 forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt (data/diagnostic/B_prompts_ri_opus.json) contains that attire |
| 7 | RI ch1 sonnet (second arm) ri_ch01_s3_p2 | attire_leak | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_sonnet/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p2.png` | data/diagnostic/ri_ch1/05_compiled_prompts.json: compiled prompt for ri_ch01_s3_p2 contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text |
| 8 | RI ch1 sonnet (second arm) ri_ch01_s3_p2 | must_not_show | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_sonnet/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p2.png` | plan ri_ch01_s3_p2 forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt (data/diagnostic/ri_ch1/05_compiled_prompts.json) contains that attire |
| 9 | RI ch1 opus (primary) ri_ch01_s3_p3 | attire_leak | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p3.png` | data/diagnostic/B_prompts_ri_opus.json: compiled prompt for ri_ch01_s3_p3 contains 'deep green robes torn to shreds; disheveled hair; body covered in blood' (adult death-scene cues from unscoped world facts via merge_fact_cues) while the plan choreography says 'plain intact robe'; correct plan text, wrong prompt text |
| 10 | RI ch1 opus (primary) ri_ch01_s3_p3 | must_not_show | prompt (high) | `data/scratch/ceiling/exp_directors/frozen_opus/ri_ch01_full/ri_ch01_s3/detailed/ri_ch01_s3_p3.png` | plan ri_ch01_s3_p3 forbidden_qa_props lists 'torn bloody deep-green adult robes' yet the same compiled prompt (data/diagnostic/B_prompts_ri_opus.json) contains that attire |

## Top 10 audio failures (excluding clip-risk)

| # | unit | category | first stage | audio | evidence |
|---|---|---|---|---|---|
| 1 | reverend-insanity:1:3:0 | wrong_speaker_voice | KB (medium) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_3_0.wav` | data/diagnostic/B_audio_ri_showcase.json span reverend-insanity:1:3:0 voice libritts_r174 wav data/novels/RI/audio_showcase/ch1/reverend-insanity_1_3_0.wav: manifest speaker 'Fang Yuan' but the reference plan (data/diagnostic/C_plans/ri/sonnet_audio.json) line 3.0 speaker_ref is 'accuser_female_4'; speaker_id from KB attribution |
| 2 | reverend-insanity:1:61:0 | wrong_speaker_voice | KB (medium) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_61_0.wav` | data/diagnostic/B_audio_ri_showcase.json span reverend-insanity:1:61:0 voice libritts_r174 wav data/novels/RI/audio_showcase/ch1/reverend-insanity_1_61_0.wav: manifest speaker 'Fang Yuan' but the reference plan (data/diagnostic/C_plans/ri/sonnet_audio.json) line 61.0 speaker_ref is 'gu_yue_bo'; speaker_id from KB attribution |
| 3 | reverend-insanity:1:71:0 | wrong_speaker_voice | KB (medium) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_71_0.wav` | data/diagnostic/B_audio_ri_showcase.json span reverend-insanity:1:71:0 voice libritts_r251 wav data/novels/RI/audio_showcase/ch1/reverend-insanity_1_71_0.wav: manifest speaker 'Fang Yuan (unconfirmed)' but the reference plan (data/diagnostic/C_plans/ri/sonnet_audio.json) line 71.0 speaker_ref is 'slot_71_elder'; speaker_id from KB attribution |
| 4 | chapter.wav | mix_balance | mix (high) | `data/novels/RI/audio_showcase/ch1/chapter.wav` | ffmpeg ebur128: integrated -21.5 LUFS vs the plan's -16 LUFS target (docs/design/diagnostic_plan.md G5); per-line spread 5.8 LU |
| 5 | reverend-insanity:1:25:0 | emotion_flat | audio-script (medium) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_25_0.wav` | data/diagnostic/B_audio_ri_showcase.json span reverend-insanity:1:25:0 voice libritts_r174 wav data/novels/RI/audio_showcase/ch1/reverend-insanity_1_25_0.wav: manifest emotion 'neutral' vs reference plan 'defiance' (data/diagnostic/C_plans/ri/sonnet_audio.json line 25.0) |
| 6 | reverend-insanity:1:37:0 | voice_inconsistent | audio-script (medium) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_37_0.wav` | data/diagnostic/B_audio_ri_showcase.json: Clan Head lines 37 voice hifitts11697 vs lines 68/78 voice hifitts6670 (same plan speaker gu_yue_bo) |
| 7 | reverend-insanity:1:18:0 | nonverbal_missing | audio-script (high) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_18_0.wav` | data/diagnostic/C_plans/ri/sonnet_audio.json line 18.0 plans nonverbal 'light laugh'; data/diagnostic/B_audio_ri_showcase.json has no nonverbal field, span reverend-insanity:1:18:0 text carries none |
| 8 | reverend-insanity:1:22:0 | nonverbal_missing | audio-script (high) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_22_0.wav` | data/diagnostic/C_plans/ri/sonnet_audio.json line 22.0 plans nonverbal 'sigh'; data/diagnostic/B_audio_ri_showcase.json has no nonverbal field, span reverend-insanity:1:22:0 text carries none |
| 9 | reverend-insanity:1:45:0 | nonverbal_missing | audio-script (high) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_45_0.wav` | data/diagnostic/C_plans/ri/sonnet_audio.json line 45.0 plans nonverbal 'sigh'; data/diagnostic/B_audio_ri_showcase.json has no nonverbal field, span reverend-insanity:1:45:0 text carries none |
| 10 | reverend-insanity:1:48:0 | nonverbal_missing | audio-script (high) | `data/novels/RI/audio_showcase/ch1/reverend-insanity_1_48_0.wav` | data/diagnostic/C_plans/ri/sonnet_audio.json line 48.0 plans nonverbal 'sigh'; data/diagnostic/B_audio_ri_showcase.json has no nonverbal field, span reverend-insanity:1:48:0 text carries none |
