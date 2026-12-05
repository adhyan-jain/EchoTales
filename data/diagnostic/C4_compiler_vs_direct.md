# C4 compiler vs Sonnet-direct prompts (14 RI sentinels, frozen renderer)

Date 2026-12-05. Renderer frozen exactly as Part D1 (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, anchor face detailer .45/.52, ControlNet depth .38 for the hall cut, same size per sentinel, same seed = D1 candidate 0 = the baseline-v3 seed). Only the positive prompt differs. Judge: CCIP + YOLO face count (auto) plus my own reading of every image (one reader, not blind to the arm, no VLM), same pass rule as D1. Script `scripts/diagnostic/part_c4.py`; prompts `data/diagnostic/C4_prompts.json`; scores `C4_scores.json`; judgments `C4_judgments.json`; images `data/scratch/diagnostic/C4/<arm>/det/` (gitignored).

## Arms
- **compiled**: Sonnet storyboard (`data/scratch/ceiling/exp_directors/sonnet`, 9 panels) through our `compile_autonomous_prompt` path (with `merge_fact_cues`, `clean_facts`, prop ledger, `RI_SPEC_KEYS`), recompiled offline. The nine strings for plan panels are asserted identical to Part A `05_compiled_prompts.json`.
- **direct**: a Sonnet sub-agent (medium effort) wrote each sentinel's final image prompt from the chapter text, the gold scene breakdowns (cast attire, must_not_show), the world bible, the style block and the Z-Image notes (no negative prompt, positive phrasing, Qwen3 encoder, tight budget). No compiler, no merged facts. It saw the sentinel title and block range only (no pass criteria).
- **baseline-v3**: the existing engine render (`sentinels_v3`); **D1 best-of-1**: hand prompt, candidate 0 (Part D).

## Sentinel to plan mapping (honest)
The planner emits 9 panels, the gold set has 14 sentinels. Nine sentinels map to a plan panel by beat and entity; five have none, so the Sonnet sub-agent wrote one extra panel each in the planner schema (scene prompt rules, same cast keys) and it went through the same compiler. Limits: mapped panels were planned without knowing the sentinel, extra panels and the direct prompts were written knowing the sentinel title and blocks, so arm A on those five and arm B on all 14 had a slightly sharper target than arm A on the nine. s07 and s08 both come from the same prayer/kowtow beat (s07 = plan panel, s08 = extra).

| sentinel | arm A source | tokens compiled / direct (CLIP counter) |
|---|---|---|
| s01_accuser1 | s01_accuser1 (extra) | 312 / 151 |
| s02_accuser4_female | s02_accuser4_female (extra) | 299 / 158 |
| s03_fy_cliff_calm | ri_ch01_s1_p1 (plan) | 394 / 170 |
| s04_fy_laughing | ri_ch01_s1_p2 (plan) | 371 / 152 |
| s05_crowd_reaction_laugh | s05_crowd_reaction_laugh (extra) | 328 / 147 |
| s06_energy_surge_boom | ri_ch01_s1_p3 (plan) | 359 / 140 |
| s07_clan_head_prayer | ri_ch01_s2_p1 (plan) | 353 / 156 |
| s08_elders_kowtow | s08_elders_kowtow (extra) | 331 / 154 |
| s09_corridor_elder | ri_ch01_s2_p2 (plan) | 217 / 145 |
| s10_bai_ning_bing_inset | s10_bai_ning_bing_inset (extra) | 295 / 141 |
| s11_clan_head_window | ri_ch01_s2_p3 (plan) | 334 / 151 |
| s12_reborn_eyes_match_cut | ri_ch01_s3_p1 (plan) | 324 / 138 |
| s13_young_palms_fist | ri_ch01_s3_p3 (plan) | 339 / 145 |
| s14_reborn_window | ri_ch01_s3_p2 (plan) | 343 / 145 |

Z-Image encodes with Qwen3 (512 limit) so neither arm is truncated; the compiled strings are 2 to 4 times longer than the direct ones (see words in `C4_prompts.json`).

## Result
| column | pass | rate |
|---|---|---|
| baseline-v3 (engine prompts, existing render) | 6/14 | 43% |
| D1 hand prompt best-of-1 | 7/14 | 50% |
| arm A compiled (Sonnet plan through our compiler), 1 sample | 5/14 | 36% |
| arm B Sonnet-direct prompt, 1 sample | 9/14 | 64% |

Identity (CCIP relative test, sentinels with a reference): compiled 4/7, direct 2/7. Face count inside the intended range: compiled 4/14, direct 10/14. Failure codes (my read): compiled {'attire': 4, 'extra_person': 3, 'expression': 2, 'must_not_show': 1, 'action': 1, 'shot': 1}, direct {'expression': 1}. GPU minutes (t2i + controlnet + detailer): compiled 14.4, direct 12.2.

Contact sheet (rows = sentinels; columns baseline-v3 | compiled | direct; green = pass, red = fail): `data/diagnostic/C4_compiler_vs_direct_sheet.png`.

| sentinel | baseline-v3 | D1 best-of-1 | compiled | direct | compiled fails | direct fails |
|---|---|---|---|---|---|---|
| s01_accuser1 | FAIL | FAIL | FAIL | FAIL | attire,extra_person,ident(CCIP) | ident(CCIP) |
| s02_accuser4_female | PASS | PASS | FAIL | FAIL | extra_person,ident(CCIP) | ident(CCIP) |
| s03_fy_cliff_calm | PASS | PASS | PASS | PASS | - | - |
| s04_fy_laughing | FAIL | FAIL | FAIL | FAIL | expression | expression,ident(CCIP) |
| s05_crowd_reaction_laugh | FAIL | FAIL | FAIL | PASS | must_not_show,expression | - |
| s06_energy_surge_boom | PASS | PASS | PASS | PASS | - | - |
| s07_clan_head_prayer | FAIL | FAIL | FAIL | FAIL | action,extra_person,ident(CCIP) | ident(CCIP) |
| s08_elders_kowtow | FAIL | PASS | PASS | PASS | - | - |
| s09_corridor_elder | FAIL | FAIL | PASS | PASS | - | - |
| s10_bai_ning_bing_inset | PASS | PASS | FAIL | PASS | attire | - |
| s11_clan_head_window | PASS | PASS | PASS | PASS | - | - |
| s12_reborn_eyes_match_cut | FAIL | FAIL | FAIL | PASS | shot | - |
| s13_young_palms_fist | FAIL | PASS | FAIL | PASS | attire | - |
| s14_reborn_window | PASS | FAIL | FAIL | FAIL | attire | ident(CCIP) |

## What the images show (my read, one reader, not blind)
- **Compiled arm leaks the adult torn green robe onto the reborn boy** in s12, s13, s14 (and s13/s14 fail the forbidden green robe rule; s12 is also a medium shot, not the extreme eye close-up). This is the `merge_fact_cues` leak predicted from the code, now seen in pixels: the same unscoped fact reaches the 15-year-old's prompt. It also gives the boy Fang Yuan's long hair, which is the right identity, so the identity side of the compiler is the part that works (s14 CCIP PASS, s03 PASS, s04 PASS).
- **Compiled arm crowds single-person shots**: s01, s02 and s07 render 7-8 faces where one person was asked for (the plan prompts name the group cast and the setting block pulls the crowd in). s01 also paints the accuser in Fang Yuan green.
- **Direct arm is cleaner on attire, shot and count** (s10 white inset, s12 true eye close-up, s13 palms with pale sleeve, s05 fearful crowd, s08 elders): the 90-word prompts carry one clear subject and one costume per image.
- **Direct arm loses identity on named characters**: s14 shows a short-haired boy in a cream robe (CCIP FAIL) because the sub-agent had no canonical hair for the reborn Fang Yuan; s04 FY is tilted toward the sun with a closed mouth (no visible laugh). Four of the five direct failures (s01, s02, s07, s14) are CCIP-only fails with a clean visual read; CCIP is known to be unreliable on open-mouth faces (D report), so the direct count is a floor on a fair reading of s01/s02/s07 and not on s14.
- **Neither arm laughs (s04)**: the laugh needs a different mechanism than prompt wording (D3 shot reliability already showed this).

## Fairness and limits
- One sample per cell (candidate 0 seed), so a single flip moves a rate by 7 points; D1 showed best-of-8 moves 7/14 to 9/14, so differences of 1-2 sentinels between arms are within seed noise. The gap here (5 vs 9) is larger than that but is not a significance test.
- Arm B had the sentinel title and block range and wrote prompts knowing which shot was wanted; mapped arm A panels were planned blind to the sentinels. The five synthesized arm A panels had the same knowledge as arm B. Arm A on the nine mapped sentinels is therefore the harsher test of the planner, arm B the friendlier one.
- The compiler and fact merge are the shipped code; arm B is a Sonnet call per image (cost and latency not measured here) and never saw canon facts, so identity continuity across a chapter is untested for it.
- No VLM, one human-style reader: attire, count, expression and shot codes are my judgment.

