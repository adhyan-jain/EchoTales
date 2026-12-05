# J root causes and smallest fix plan (diagnostic only, 2026-12-05)

**Answer first.** The text stages are not the main problem. Visual failures start late (prompt, storyboard, render) and audio failures start at casting and at the missing master. Five fixes (three visual, two audio groups) are enough on paper, but only under a stated assumption (section 4). No pipeline code was changed in this run: the `merge_fact_cues` bug (`scripts/ceiling/auto_panel_engine.py:212`) is still unfixed.

Limits that apply to every number: one labeller (Claude, used before the 2026-12-05 local-only rule D71, so those labels cannot be reproduced under it), no VLM, sheet-resolution viewing, mostly one sample per cell, GPU runs one job at a time on an RTX 4060 8 GB. 0/0 is FAIL. Denominators are label counts, not unique defects (several labels share one cause).

## 1. Ranked root causes

Visual denominator: 38 labels (storyboard 12, prompt 12, render 14). Audio denominator: 237 labels (KB 3, audio-script 53, TTS 179, mix 2). Source: `B_provenance.md`, `B_labels.json`.

| # | Cause | Labels | Share | Evidence |
|---|---|---|---|---|
| V1 | `merge_fact_cues` injects unscoped world facts: the adult's "deep green robes torn to shreds" reaches the reborn-boy prompts although the plan says "plain intact robe" and lists the robe in `forbidden_qa_props`. Hits RI scene 3 only | 12 (attire_leak 6, must_not_show 6) | 12/38 = 32% visual | `B_provenance.md` top-10 table, `B_prompts_ri_opus.json`, `D_live_features.md` (epoch binding partial) |
| V2 | Storyboard shot mix: repeated compositions (LotM 10/23 panels), crowds and two-shots. Grammar arm passes 10/12, the same scene without it 5/12 | 12 (composition_repetitive 10, figurative_literal 1, identity 1) | 12/38 = 32% visual | `B_provenance.md`; `E_grammar_test.md`; `D_renderer_limits.md` D3 (two_shot 0/8, crowd_wide 1/8, establishing 0/8, single_cu 8/8) |
| V3 | Renderer limits, not fixable by prompt: laugh, extreme close-up, extra person in "empty" frames, anatomy | 14 (extra_person 4, epoch_age 3, action 2, anatomy 2, 1 each identity, expression, reveal) | 14/38 = 37% visual | `B_provenance.md`; D1: s04, s07, s09, s12 fail 0/8 at every seed |
| V4 | Compiler prompt vs short direct prompt: compiled 5/14, direct 9/14, baseline-v3 6/14 on the frozen renderer. Hardcoded `WORLD_STYLE_LEAD` is in 30/30 compiled non-xianxia prompts | cross-cutting | n/a | `C4_compiler_vs_direct.md`; `K3_genre_generalization.md` |
| A1 | No loudness master, no room tone, no ducking: chapter -21.5 LUFS vs -16 target, 4.5% digital silence, 74/95 RI lines peak over -1 dBFS (proxy; audible artifacts not measured) | 147 audio_artifact + 1 mix_balance | 148/237 = 62% audio | `G1_audio_audit.md`, `G5_mix_results.json`, `B_provenance.md` |
| A2 | Casting and attribution: 16/29 RI lines wrong speaker voice (vs a hosted-model plan made before D71, not gold); 19 gold speakers on 7 voices; 2/10 gender mismatches | 16 wrong_speaker + 1 voice_inconsistent | 17/237 = 7% | `G_audio_results.md` G3 audit, `B_provenance.md` |
| A3 | Breakdown `tone` field is never read by the voice stage; no non-verbal channel (8/8 planned cues missing) | 31 emotion_flat (LotM 30/30, a missing-field proxy) + 8 nonverbal | 39/237 = 16% | `G1_audio_audit.md`, `B_provenance.md` |
| A4 | Pacing above 220 wpm (proxy): LotM 29/75, RI 4/95 | 33 | 33/237 = 14% | `B_provenance.md`; no fix validated |

Not a cause here: model size. Storyboard checklist was Haiku 18/20, Sonnet 19/20, Opus 19/20 (`C_model_vs_data.md`, hosted, historical only after D71); local ministral 13/20 is confounded by truncation at ctx 4096. Source and breakdown stages: 0 labels; KB 3 (`B_provenance.md`).

## 2. Layer per cause

| Cause | Layer |
|---|---|
| V1 | data/compiler (fact scoping) |
| V2 | storyboard/compiler (shot planning) |
| V3 | renderer (Z-Image-Turbo) |
| V4 | compiler |
| A1 | audio mix |
| A2 | data (KB attribution) plus casting |
| A3 | audio-script plus TTS wiring |
| A4 | TTS (no duration control on installed engines) |

## 3. Built but never live (`D_live_features.md`, `G1_audio_audit.md`)

- Character LoRAs: files exist, `run_autonomous_suite.py` never passes `mc_lora_path` (0 grep hits).
- Best-of-N rerank: not built. D1 shows the payoff: 7/14 (best-of-1) to 9/14 (auto-pick of 8, CCIP + face count), oracle 10/14. Costs 8x render time.
- CCIP check-and-redraw: helper only, not in the render loop.
- Epoch binding: partial. Per-person attire: text-level only. `must_not_show` image check: none.
- Crowd layout and regional prompting: not built (self-built per-person inpaint 34/40 vs single prompt 40/40, so do not build it).
- Audio: `ChatterboxEngine.model_id` never read (the original model loads, not Turbo); `tempo_ratio` ignored by default; `master_loudness` default off; emotion reference clips dead on the shipped bank.

## 4. Smallest fix set (ordered)

Coverage is computed from the labels in section 1. Visual: fixes 1 and 2 cover 24/38 = 63%. It reaches 28/38 = 74% only if the 4 render extra_person labels are credited to the grammar (E: extra_person 0/12 grammar vs 2/12 control, n small). Stated plainly: the 70% target is met on a credit, not on direct mapping. Audio: fixes 4 and 5 cover 148 + 17 + 39 = 204/237 = 86% including the clip-risk proxy, and 57/90 = 63% excluding it (pacing 33 stays open). Same caveat: the 70% target needs the proxy labels.

Owner rule check: fix 1 changes RI only (LotM has 0/23 attire_leak and must_not_show labels), so it is a no-regress fix there, not an improvement. The rule holds for the set, not for each fix.

| # | Fix | RI ch1 | LotM ch1 | Regress risk | Verification |
|---|---|---|---|---|---|
| 1 | Scope `merge_fact_cues` facts per scene and epoch; drop prompt text that matches the plan's `forbidden_qa_props` | removes 12 labels (RI s3) | neutral (0/23 today) | none expected | Rebuild RI s3 prompts offline (stub LLM) and grep for "torn to shreds": 0 of 6 prompts. Rerun `python -m scripts.diagnostic.provenance`. Then re-render s3 with the frozen renderer |
| 2 | Shot-grammar planner: single CU/MS/OTS per beat, crowds as soft silhouettes, object insert instead of empty establishing | RI 10/12 vs 5/12 (E) | targets the 10/23 repeated compositions | steals narrative from siege and crowd beats (E notes C04, C12 were better pictures) | Rerun `part_e.py` on LotM ch1 beats; count distinct compositions per scene; K3 five-genre check |
| 3 | Direct-style short prompt path plus an induced style lead instead of `WORLD_STYLE_LEAD`; auto-pick best-of-N (CCIP + face count) for hero shots only | compiled 5/14 to direct 9/14; best-of-8 9/14 | style 56/60 (A1) vs 2/30 (A0) on 5 genres | K3 leak target of 0 NOT met (15/150 images with an out-of-genre prop, all renderer prior); K1: 0/4 local models produced a valid profile at ctx 4096 with the single-call schema; local route is 6 small calls at ctx 8192 (decision 6, `K1_split/`) | Rerun `part_c4.py` and `part_k3.py`; require RI, LotM and all 5 K3 genres no worse than A0 |
| 4 | Mix chain in chapter assembly: -16 LUFS master, -1 dBFS limiter, room tone, ducked bed | -21.7 to -16.1 LUFS, silence 4.5% to 0.0% (8 lines, 70 s) | chapter mix already passes (0/1 fail); line peaks 72/88 over -1 dBFS | Turbo is 10 LU too quiet without it | `part_g_mix.py` before/after on both chapters; ebur128 and peak per line |
| 5 | Casting from gold gender and speaker-embedding distance; Turbo default; wire `tone` to emotion; no [sob] or [scream] | 7/7 roles identified (G3); tone covers 102/102 strings; Turbo RTF 0.30 vs 0.67 | engine and tone apply; cast measured on RI only | tag effect only evidenced for [laugh] (n=3); original with tone dials clips 11/30 | `part_g.py` rerun on 30 frozen lines; blind sheet `G6_blind_listening.md` (needs the owner) |

## 5. Feasibility on 8 GB

| Output | Measured | Verdict |
|---|---|---|
| Webtoon stills | about 25-31 s per 768x960 image plus about 20 s detailer; peak 7.5 GiB reserved of 8 (`D_run_log.jsonl`) | feasible; best-of-8 costs 8x |
| Motion comic | tier 0 0.24 s, tier 1 3.0 s, tier 2 (no blink) 11.4 s, LTX tier 3 13.3 s per video second; an 11 s mixed scene is about 90 s CPU plus 55 s GPU (`F_motion_ladder.md`) | feasible; tier 1 with tier 0 fallback is the cheapest defensible tier |
| Anime-like | Pepper&Carrot clip: 36.1 s in 918 s, about 25 s compute per video second, peak 6.44 GiB; it is a narrated motion comic, not anime; LTX drifts identity (CCIP 0.927 vs 0.979 tier 1) (`H_manhwa_to_anime.md`) | partial; at most 1 LTX hero shot per about 12 |
| Manga pages | layout under 1 s CPU per page; keyframes about 4-5 min GPU per page of 6 panels (`I_manga_notes.md`) | feasible; needs `lift_levels` before `to_manga_bw`; speaker tails wrong in 5/9 bubbles |
| Audiobook | Turbo RTF 0.30, original 0.67-0.69 (`G_audio_results.md`) | feasible; 1 min of speech is about 18 s (Turbo) |

## 6. Models (all local, D71: 8B class or smaller, 8 GB VRAM, 16 GB RAM; hosted entries do not exist)

| Job | Model | Params | VRAM measured | Licence | Local | Keep or replace |
|---|---|---|---|---|---|---|
| Image | Z-Image-Turbo Q4_K_M | not recorded here | 5.63 alloc, 7.26 reserved GiB (`D_run_log.jsonl`) | not re-checked here | yes | keep (frozen) |
| TTS | Chatterbox original | 0.5B | 3.89 GB | MIT (upstream) | yes | replace as default, keep as fallback |
| TTS | Chatterbox Turbo | 350M | 3.47 GB | MIT per HF metadata | yes | keep, make default |
| Video | LTX-Video 2B 0.9.8 distilled | 2B | 6.56 GiB over idle | OWL source-available, unverified (`video_plan.md`) | yes | keep, hero shots only |
| Video | Wan 2.2 TI2V-5B (Q4_K_M GGUF, umt5 Q4_K_M on CPU) | 5B | 6.21 GiB reserved (5.5-5.8 torch peak), no offload; 276 s + 43 s decode per 2 s clip (ri_a), 205 s + 31 s (lotm_c); LTX is 13.3 s | Apache-2.0 | yes | MEASURED 6 clips: ri_a CCIP 0.945-0.961 (min 0.90), usable; lotm_c colour cycles red/green/magenta, CCIP min 0.855-0.932, fails; not adopted over LTX (F_motion_ladder.md section 4) |
| Layers | isnetis (CPU), Depth-Anything-V2-Small, Z-Image inpaint plate | 176 MB onnx; small | CPU; plates 5.41 GiB peak | Depth-Anything licence unverified | yes | keep |
| ASR proxy | whisper-base.en | small | not recorded | not re-checked | yes | keep as proxy only |
| Planner/induction | ministral-3:8b (mistral3, Q4_K_M) | 8.9B | 6.0 GB on disk; run VRAM in `K1_split/` | Apache-2.0 | yes | planner, ctx 8192 |
| Planner/induction | qwen3.5:9b (Q4_K_M) | 9.0B | 6.6 GB on disk; run VRAM in `K1_split/` | Apache-2.0 | yes | second planner |
| Reader/NER | qwen3:8b (Q4_K_M), gemma2:9b (Q4_0) | 8.2B, 9.2B | not measured here | Apache-2.0, Gemma Terms of Use | yes | keep (D69, D62) |
| Judge | qwen2.5vl:3b, minicpm-v 7.6B (VLM, unvalidated here), CCIP, YOLO/imgutils, colour histograms | 3.8B, 7.6B, small | not measured here | Apache-2.0, MiniCPM terms, small | yes | judges only after calibration against owner spot-checks |
| TTS candidates | IndexTTS-2.5, CosyVoice3, Orpheus 3B | 0.8B / 0.5B / 3.8B | NOT RUN | bilibili custom; Apache-2.0 per card; Apache-2.0 plus Llama base | yes | no verdict |

Hosted labeller or judge, replaced by a local alternative: Claude labels become CCIP, detectors, histograms, a calibrated local VLM of 8B or less, and owner blind spot-checks; Sonnet profile induction becomes decision 6 below.

## 7. Per-genre (K3, 6 shots per genre, `K3_genre_generalization.md`)

Overall pass, arms A0 (compiler) / A1 (induced profile in compiler) / B (direct): pnp 0/6, 4/12, 8/12; sherlock 0/6, 8/12, 9/12; alice 0/6, 9/12, 12/12; dracula (held-out) 0/6, 9/12, 7/12; wotw (held-out) 2/6, 4/12, 4/12; all five 2/30, 34/60, 40/60. Style: A0 2/30, A1 56/60, B 60/60. Modern/urban: NOT AVAILABLE, 0/0 FAIL. Single judge, blind to arm. Dracula globe lanterns not counted, which flatters that row.

## 8. Unmeasured or NOT RUN, and owner decisions

NOT RUN: IndexTTS-2.5, CosyVoice3, Orpheus; the SER model (emotion accuracy); pronunciation and emotion_wrong (0/0 FAIL, needs listening); modern/urban genre; a recorded CC0 SFX bed (kenney.nl 403, SFX are procedural); any playback of the videos (judged from stills and metrics); ASR on the shipped audio. Single-judge everywhere; no inter-rater number exists.

Owner decisions needed, most important first:
1. Complete the blind listening sheet (`G6_blind_listening.md`, 27 trials). It decides Turbo vs original and tone dials.
2. Approve fix 1 and fix 2 as the first code change (RI-only and LotM-mostly effects respectively).
3. Is "every fix improves both RI and LotM" per fix or per set? Fix 1 cannot improve LotM.
4. LoRA policy: character LoRAs are built and never used; keep frozen or enable.
5. IndexTTS licence (custom bilibili terms) and Orpheus Llama terms before any product use.
6. Profile induction runs locally (D71): 6 small K1 calls (world, visual style, shot grammar and pacing, lettering and SFX, voice and music, leak list), ctx 8192, ministral-3:8b or qwen3.5:9b, one validator per part. Results in `K1_split/`. No owner action.
7. Wan 2.2: measured (F_motion_ladder.md section 4), 20x slower than LTX and no better on identity; recommend dropping it and keeping LTX hero shots. The 8 GB of weights in `data/scratch/diagnostic/wan` can be deleted.
