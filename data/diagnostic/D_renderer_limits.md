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
| condition | persons ok | leak | miss | leak rate | images with both persons ok |
|---|---|---|---|---|---|
| (a) single prompt | 40/40 | 0/40 | 0/40 | 0% | 20/20 |
| (b) per-person inpaint | 34/40 | 1/40 | 5/40 | 2% | 15/20 |
| (c) per-person face+attire detailer | 40/40 | 0/40 | 0/40 | 0% | 20/20 |

## D3 shot reliability (8 samples per shot type)
| shot type | identity | attire | must_not_show | shot type achieved | pass (identity+attire+must_not_show) |
|---|---|---|---|---|---|
| single_cu | 8/8 | 8/8 | 8/8 | 8/8 | 8/8 |
| single_ms | 7/8 | 8/8 | 8/8 | 8/8 | 7/8 |
| two_shot | 0/8 | 7/8 | 8/8 | 8/8 | 0/8 |
| ots | 7/8 | 8/8 | 8/8 | 8/8 | 7/8 |
| crowd_wide | n/a (no named cast) | 1/8 | 8/8 | 8/8 | 1/8 |
| establishing | n/a (no named cast) | 8/8 | 0/8 | 7/8 | 0/8 |

## D1 notes and caveats
- Pass rule: no failure code from my own reading of the image (codes in `D1_judgments.json`: extra_person, expression, attire, count, action, shot) AND, where a CCIP reference exists, the expected identity must win the relative test (margin 0.05). The judge is me (one reader), not a VLM and not blind to the baseline column.
- Baseline-v3 is the existing engine render of each sentinel; only s12 to s14 had a recorded verdict in `v3_report.json`, the other 11 were scored here by the same rule.
- Best-of-1 = candidate 0 (same seed as the v3 run, hand prompt). Best-of-8 auto = highest CCIP + face-count score, with no eye in the loop. Oracle = any of 8 passes my read (an upper bound a good ranker could approach, not a live feature).
- Sentinels that no candidate passes (s04 laugh, s07 eyes-shut single kneeler, s09 elder identity, s12 extreme eye close-up) are renderer or prompt-following limits, not selection limits: more samples did not help. s08 passes on count and kneeling only; no candidate shows the forehead-to-floor kowtow.
- CCIP is unreliable on an open-mouth or expression-heavy face (s04: all 8 fail identity even though the face is the same character), so identity pass rates for expressive shots are lower bounds.
- Cost: about 31 s per 768x960 candidate plus about 20 s detailer; 112 candidates took 54 min of GPU; peak VRAM 7.5 GiB reserved of 8 (`D_run_log.jsonl`). Best-of-8 therefore costs 8x the render time.

## D2 notes and caveats
- Ten two-person prompts with contrasting attire (colour pairs, white vs black, hooded cloak vs long robe, grey robe vs leather jerkin, two same-gender people in similar-cut dresses), two seeds each, 1024x768. Per person: ok = wears its own attire, leak = wears or mixes the other's, miss = not rendered as a distinct person. Judged by my own reading of every image (`D2_judgments.json`), one reader, not blind to the condition.
- (a) single prompt: 40/40 ok. Z-Image-Turbo with the Qwen3 encoder binds "on the left X wearing A, on the right Y wearing B" correctly for every pair here, including same-gender same-cut pairs. Caveat: the pairs differ strongly in colour and silhouette; a subtler pair (two similar greys, accessory-level differences) was not tested, so 0/40 is a floor for this difficulty, not proof of zero leaks.
- (b) per-person inpaint (self-built; the repo has no regional prompting, see `D_live_features.md`): 34/40 ok, 1 leak, 5 miss. Failures are composition collapse, not attire swap: the masked person is re-drawn without the other in context, so the two figures fuse (p04), one disappears (p04 s8202, p06 both seeds) or overlap (p01). It is strictly worse than (a) at this setting and costs one extra denoise per person.
- (c) per-person face+attire detailer (img2img at strength .55 over a head-and-torso box, left then right): 40/40 ok, 0 leak. It runs on top of (a) so it inherits (a)'s binding and changes no attire; the 40/40 shows the detailer does not introduce leaks, not that it repairs any (there was nothing to repair). Cost about 20 s per person.
- Take-away: for this renderer the attribute-binding problem is not what limits two-person shots; person count, placement and fusion are (see D3 two-shot and D1 s07/s09).

## D3 notes and caveats
- 8 samples per shot type, fixed seeds (`9000 + 100*type + k`), RI character fy_body1 (+ clan_head in the two-shot). Pass = identity (CCIP relative test, or both argmax groups for the two-shot; n/a when no named cast) AND attire AND must_not_show (incl. extra_person). Codes in `D3_judgments.json`, my own reading, one reader.
- Single close-up 8/8, single medium 7/8 (s6 identity FAIL at CCIP margin; the face looks the same to me, so CCIP is conservative), over-the-shoulder 7/8 (ots #2 identity FAIL). These work because the anchor face detailer re-pastes the reference face; the shots with one anchored person are the reliable core.
- Two-shot 0/8 on the strict rule: the left man is fy_body1 in 8/8, but the right man (clan head, text prompt only, no anchor) is matched to `accuser_male` in 8/8 and never to the clan_head reference. His look is consistent across seeds (jade crown, white beard, white-silver robe), so this is a second-person identity gap: only one face per image gets the anchor detailer. Attire is right in 7/8 (#3 left robe near-black).
- Crowd wide 1/8: count, framing (from behind and the side) and no-stray-element are all fine, but I flagged attire whenever beige, brown, white or purple robes appear next to the requested slate-blue/indigo/dark-grey palette (7/8). A looser reading (any robed crowd) would give 8/8; the strict one is reported because the prompt named the palette.
- Establishing 0/8: the prompt says "empty of people" and every image has at least one small figure on the street (#5 two). Guidance 0 means the negation clause is ignored, consistent with the positive-only prompt design. #6 also has a white border artifact (shot code). Rain, lanterns, timber houses and peaks are all rendered.
- Cost: t2i 48 images 22.0 min, detailer 10.5 min (`D_run_log.jsonl`); peak VRAM 7.26 GiB reserved.

## Summary of limits (D1-D3)
1. Hand prompts plus best-of-8 lift the 14 sentinels from 6/14 to 9/14 (oracle 10/14); four sentinels (laugh, shut eyes, elder identity, eye extreme close-up) never pass in 8 tries, so more samples do not fix them.
2. Attribute binding in a single prompt is not the bottleneck: 40/40 persons ok for contrasting-attire pairs; per-person inpaint (34/40) is worse, detailer (40/40) neutral.
3. Single anchored person shots are reliable (21/24 on CU, MS, OTS). Two named people (0/8 identity on the unanchored one), negated content ("empty of people") and named crowd palettes are the weak points.

