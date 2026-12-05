# D renderer limits (Part D)

Frozen renderer: Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, WORLD_STYLE_LEAD, zero-LoRA anchor face detailer (strength .45, blend .52), ControlNet depth .38 for the hall cut. Judge: CCIP + YOLO face count (auto) plus my own reading of every image (no VLM: ollama was not allowed). 0/0 = FAIL. Timing and peak VRAM: `data/diagnostic/D_run_log.jsonl`.

## D1 ceiling (14 RI sentinels, hand prompts)
| column | pass | rate |
|---|---|---|
| baseline-v3 (engine prompts, existing render) | 6/14 | 43% |
| hand prompt, best-of-1 (candidate 0) | 7/14 | 50% |
| hand prompt, best-of-8 picked by auto score (CCIP + face count) | 9/14 | 64% |
| hand prompt, best-of-8 oracle (any of 8 passes my read) | 10/14 | 71% |

Contact sheet: `data/diagnostic/D1_ceiling_sheet.png` (rows = sentinels; columns baseline-v3 | best-of-1 | best-of-8). Per-sentinel: `D1_results.json`.

| sentinel | baseline | best-of-1 | best-of-8 auto | oracle | candidates passing | best-of-1 fail codes | auto-pick fail codes |
|---|---|---|---|---|---|---|---|
| s01_accuser1 | FAIL | FAIL | PASS | PASS | 4/8 | - | - |
| s02_accuser4_female | PASS | PASS | PASS | PASS | 5/8 | - | - |
| s03_fy_cliff_calm | PASS | PASS | PASS | PASS | 7/8 | - | - |
| s04_fy_laughing | FAIL | FAIL | FAIL | FAIL | 0/8 | expression | expression |
| s05_crowd_reaction_laugh | FAIL | FAIL | FAIL | PASS | 3/8 | expression | expression |
| s06_energy_surge_boom | PASS | PASS | PASS | PASS | 8/8 | - | - |
| s07_clan_head_prayer | FAIL | FAIL | FAIL | FAIL | 0/8 | extra_person,expression | extra_person,expression |
| s08_elders_kowtow | FAIL | PASS | PASS | PASS | 6/8 | - | - |
| s09_corridor_elder | FAIL | FAIL | FAIL | FAIL | 0/8 | attire | attire |
| s10_bai_ning_bing_inset | PASS | PASS | PASS | PASS | 8/8 | - | - |
| s11_clan_head_window | PASS | PASS | PASS | PASS | 7/8 | - | - |
| s12_reborn_eyes_match_cut | FAIL | FAIL | FAIL | FAIL | 0/8 | shot | shot |
| s13_young_palms_fist | FAIL | PASS | PASS | PASS | 8/8 | - | - |
| s14_reborn_window | PASS | FAIL | PASS | PASS | 2/8 | - | - |

## D2 attribute binding (10 two-person prompts x 2 seeds = 20 images, 40 person judgements per condition)
NOT RUN

## D3 shot reliability (8 samples per shot type)
NOT RUN

## D1 notes and caveats
- Pass rule: no failure code from my own reading of the image (codes in `D1_judgments.json`: extra_person, expression, attire, count, action, shot) AND, where a CCIP reference exists, the expected identity must win the relative test (margin 0.05). The judge is me (one reader), not a VLM and not blind to the baseline column.
- Baseline-v3 is the existing engine render of each sentinel; only s12 to s14 had a recorded verdict in `v3_report.json`, the other 11 were scored here by the same rule.
- Best-of-1 = candidate 0 (same seed as the v3 run, hand prompt). Best-of-8 auto = highest CCIP + face-count score, with no eye in the loop. Oracle = any of 8 passes my read (an upper bound a good ranker could approach, not a live feature).
- Sentinels that no candidate passes (s04 laugh, s07 eyes-shut single kneeler, s09 elder identity, s12 extreme eye close-up) are renderer or prompt-following limits, not selection limits: more samples did not help. s08 passes on count and kneeling only; no candidate shows the forehead-to-floor kowtow.
- CCIP is unreliable on an open-mouth or expression-heavy face (s04: all 8 fail identity even though the face is the same character), so identity pass rates for expressive shots are lower bounds.
- Cost: about 31 s per 768x960 candidate plus about 20 s detailer; 112 candidates took 54 min of GPU; peak VRAM 7.5 GiB reserved of 8 (`D_run_log.jsonl`). Best-of-8 therefore costs 8x the render time.

