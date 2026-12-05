# Part C: model vs data (text stages C1-C3)

Date 2026-12-05. Scorer: `scripts/diagnostic/score_plans.py` (checklists in `scripts/diagnostic/checklists.json`), raw numbers in `data/diagnostic/C_scores.json`. Every cell is num/den; FAIL(0/0) means the metric had no denominator for that arm.

## What was run
- C1 plan files: `data/diagnostic/C_plans/{ri,lotm}/<arm>/`. RI Haiku/Sonnet/Opus reuse `data/scratch/ceiling/exp_directors/{haiku,sonnet,opus}`. LotM Sonnet (pack) written from the dumped local planner prompt `data/scratch/diag_c/prompts_lotm/lotm_ch01_s1.prompt.txt` (same prompt, schema, rules). Audio scripts (speaker, emotion, intensity, delivery, non-verbals) for both chapters: `C_plans/{ri,lotm}/sonnet_audio.json` (RI 29 lines, LotM 1 line, written from gold utterances).
- C3 raw arm: Sonnet given the full chapter text and only the planner rules, no context pack: `C_plans/{ri,lotm}/sonnet_raw/` (breakdown + storyboard).
- Local ministral planner arm (RI only): RUN 2026-12-05 with `scripts/diagnostic/part_c_local.py` (ministral-3:8b, ctx 4096, the exact frozen prompts from `exp_directors/prompts`, same options as `_ollama_json` except num_ctx 4096 instead of the engine's 8192, unloaded after). The earlier denial did not recur. At ctx 4096 the plans for s1 and s2 were cut off (done_reason=length: prompt 2797/3092 tokens + output filled the 4096 window), so only the 2 complete panels of each were salvaged; s3 (prompt 2079 tokens) is complete with 3 panels. 7 panels total vs 9 for the other arms, so the beat and checklist numbers are a floor, not a like-for-like score. Plans: `C_plans/ri/local_ministral/` (raw text and `run_log.json` beside them). LotM local planner: NOT RUN (its dumped prompt is not part of this replay). The breakdown stage of four local models is scored from existing outputs in `data/scratch/breakdown_bakeoff_v2/`.
- C4 (compiler vs Sonnet-direct prompts on the 14 sentinels): RUN 2026-12-05 on the frozen renderer, one sample per cell. Compiled 5/14, Sonnet-direct 9/14 (baseline-v3 6/14, D1 best-of-1 7/14). See `C4_compiler_vs_direct.md`.

## Storyboard scores (gold = `data/gold/breakdowns`)
| arm | beats covered | subject in gold cast | attire per person | adult-robe leak avoided (RI s3) | must_not_show clean panels | panels/beats | 20-item checklist |
|---|---|---|---|---|---|---|---|
| RI Haiku | 8/10 | 9/9 | 2/2 | 3/3 | 9/9 | 9/10 | 18/20 |
| RI Sonnet (pack) | 8/10 | 8/9 | 2/2 | 3/3 | 9/9 | 9/10 | 19/20 |
| RI Opus | 8/10 | 9/9 | 2/2 | 3/3 | 9/9 | 9/10 | 19/20 |
| RI Sonnet (raw text) | 6/10 | 12/13 | 1/2 | 3/3 | 13/13 | 13/10 | 19/20 |
| RI local ministral (ctx 4096, 7 panels, s1 and s2 truncated) | 6/10 | 7/7 | 2/2 | 1/3 | 7/7 | 7/10 | 13/20 |
| LotM Sonnet (pack) | 4/4 | 8/8 | FAIL(0/0) | FAIL(0/0) | 8/8 | 8/4 | 20/20 |
| LotM Sonnet (raw text) | 4/4 | 9/9 | FAIL(0/0) | FAIL(0/0) | 9/9 | 9/4 | 19/20 |
| LotM local ministral | NOT RUN | | | | | | |

Caveats: word-match metrics are crude and saturate on 10 and 4 beats. The raw arm uses its own beat list, mapped to gold beats by block midpoint, so its 6/10 is partly a mapping artefact. LotM has only 1 named present person and no attire facts in gold, hence the 0/0 cells.

## Breakdown scores, Sonnet (raw text) vs local models (existing bake-off outputs)
| arm | speaker named | speaker unnamed | epoch exact | attire per person | must_not_show recall | dialogue kept |
|---|---|---|---|---|---|---|
| RI ministral-3:8b | 9/11 | 17/18 | 0/6 | 2/2 | 3/6 | 29/29 |
| RI qwen3.5:9b | 9/11 | 17/18 | 0/6 | 2/2 | 5/6 | 29/29 |
| RI qwen3:8b | 7/11 | 7/18 | 0/6 | 2/2 | 2/6 | 29/29 |
| RI qwen2.5:7b | 4/11 | 16/18 | 0/6 | 2/2 | 2/6 | 29/29 |
| RI Sonnet (raw) | 6/11 | 12/18 | 1/6 | 1/2 | 4/6 | 23/29 |
| LotM ministral-3:8b | FAIL(0/0) | 1/1 | 0/5 | FAIL(0/0) | 1/2 | 1/1 |
| LotM qwen3.5:9b | FAIL(0/0) | 1/1 | 0/5 | FAIL(0/0) | 1/2 | 1/1 |
| LotM Sonnet (raw) | FAIL(0/0) | 1/1 | 2/5 | FAIL(0/0) | 1/2 | 1/1 |

Caveat: Sonnet had no gold schema or entity-id vocabulary, so exact epoch labels and line ids penalise it (23/29 lines matched by id, not necessarily dropped). Epoch is exact-string match, which is why local models score 0/6.

Closest <=9B model on this scorer: qwen3.5:9b and ministral-3:8b tie on RI speaker accuracy; qwen3.5:9b is better on must_not_show recall (5/6 vs 3/6) and beat count. No Gemma model was scored (not in the existing bake-off). Closest-to-Sonnet on storyboard could not be measured (local planner NOT RUN).

## Finding table
| finding | evidence | verdict |
|---|---|---|
| Sonnet storyboard >> local storyboard | RI: checklist 19/20 (Sonnet/Opus) vs 13/20 local; adult-robe leak avoided 3/3 vs 1/3; beats 8/10 vs 6/10 (local has 7 of 9 panels, truncated at ctx 4096) | PARTLY SUPPORTED: the leak difference is on a complete scene (s3: local writes 'torn deep green robes' into 2 of 3 reborn-boy panels, Sonnet and Opus 0), the beat/checklist gap is confounded by truncation; the shipped planner prompt does not fit ctx 4096 (2.1-3.1k prompt tokens plus 1.3k output), so the engine's 8192 is required |
| Sonnet vs Haiku vs Opus storyboard | RI checklist 19 / 18 / 19 of 20, beats 8/10 all | tie: model size does not move the text score |
| Context pack vs raw text (C3) | RI checklist 19/20 vs 19/20; beats 6/10 vs 8/10; attire 1/2 vs 2/2; LotM 19/20 vs 20/20 | pack is equal or slightly better; raw text does not beat the pack. Pack defects (unscoped facts) are the bigger lever, see sonnet_pack/notes.md |
| Sonnet breakdown from raw text beats local breakdown | speaker named 6/11 vs 9/11, dialogue kept 23/29 vs 29/29 | NOT supported on this scorer; local ministral/qwen3.5 are at or above Sonnet-without-schema |
| Epoch labelling is a data/vocabulary problem | exact epoch 0/6 for all local, 1/6 Sonnet | all models fail without a given epoch vocabulary; fix is data side |
| Input defects shared by every arm | `exp_directors/REPORT.md`, `C_plans/lotm/sonnet_pack/notes.md` (family members carry the protagonist's traits, truncated excerpt, unscoped facts) | data/compiler layer, not model |
| C4 compiler vs Sonnet-direct prompts | compiled 5/14, direct 9/14 (baseline 6/14, D1 best-of-1 7/14); compiled arm leaks the adult green robe onto the reborn boy (s12-s14) and crowds single-person shots; direct fails are mostly CCIP identity (s01, s02, s07, s14) plus no laugh (s04) | measured, single sample per cell, my own read (not blind); see `C4_compiler_vs_direct.md` |
