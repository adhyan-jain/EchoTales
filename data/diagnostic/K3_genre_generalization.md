# K3 genre generalization (diagnostic only)

Answer first: the compiler's hardcoded xianxia/webtoon style block leaks into every non-xianxia prompt it builds (30 of 30 arm A0 prompts), and it wins the style check on 2 of 30 images. Swapping in a profile induced from text alone removes that (style 56/60 for A1, 60/60 for B, against 2/30 for A0), but the leak target of 0 is NOT met: 15 of 150 images (A0 2/30, A1 9/60, B 4/60) still show an out-of-genre prop or clothing item, all drawn by the renderer without the prompt naming it. Prompt-text leaks of profile leak terms: 0 of 90 prompts. Held-out result is a reversal of the dev result (B beat A1 on dev, A1 beat B on held-out), reported as measured, no tuning.

Scope: diagnostic only, renderer frozen (Z-Image-Turbo Q4_K_M, 9 steps, 768x960, seeds `4242 + 17*shot + 1000*k`, no face detailer), no ollama, one judge (me, blind to arm). Images are not committed; `K3_contact_sheet.jpg` is.

## Arms

- **A0**: the existing compiler path called as a library with its defaults (1 seed per shot).
- **A1**: same plan as A0, but `style_lead` replaced by the induced profile and the profile leak terms added to `world_forbidden_props` (2 seeds).
- **B**: profile-driven direct prompts, no compiler (2 seeds). B uses its own storyboard, so A and B differ in shot wording as well as in path.
- 6 shots per genre. Images per genre: 6 (A0) + 12 (A1) + 12 (B) = 30. Five genres = 150 images.
- Profiles: K1 schema, evidence quotes validated against the excerpt, induced from text only by a Sonnet sub-agent. Held-out profiles (Dracula, War of the Worlds) were induced once, after steps 1 to 3 were committed; Dracula needed one retry because the validator rejected `contrast_evidence` given as a string (logged in `K3/dracula/induce_log.jsonl`).

## Per-genre results (denominators shown; 0/0 is FAIL)

Judged blind on shuffled 3x2 sheets, arm decoded only afterwards. A check marked n/m excludes images where it does not apply (None).

| genre | split | arm | n | cast | setting | attire | must_not_show | leak (images) | style | overall |
|---|---|---|---|---|---|---|---|---|---|---|
| pnp | dev | A0 | 6 | 4/6 | 6/6 | 5/6 | 6/6 | 5/6 | 0/6 | 0/6 |
| pnp | dev | A1 | 12 | 4/12 | 12/12 | 12/12 | 12/12 | 12/12 | 10/12 | 4/12 |
| pnp | dev | B | 12 | 8/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 8/12 |
| sherlock | dev | A0 | 6 | 5/6 | 6/6 | 6/6 | 6/6 | 6/6 | 0/6 | 0/6 |
| sherlock | dev | A1 | 12 | 11/12 | 12/12 | 12/12 | 10/12 | 10/12 | 10/12 | 8/12 |
| sherlock | dev | B | 12 | 11/12 | 12/12 | 12/12 | 10/12 | 10/12 | 12/12 | 9/12 |
| alice | dev | A0 | 6 | 5/6 | 6/6 | 6/6 | 6/6 | 6/6 | 0/6 | 0/6 |
| alice | dev | A1 | 12 | 10/12 | 12/12 | 12/12 | 12/12 | 11/12 | 12/12 | 9/12 |
| alice | dev | B | 12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 | 12/12 |
| dracula | held-out | A0 | 6 | 6/6 | 6/6 | 6/6 | 6/6 | 6/6 | 0/6 | 0/6 |
| dracula | held-out | A1 | 12 | 11/12 | 12/12 | 10/12 | 12/12 | 10/12 | 12/12 | 9/12 |
| dracula | held-out | B | 12 | 8/12 | 12/12 | 12/12 | 11/12 | 11/12 | 12/12 | 7/12 |
| wotw | held-out | A0 | 6 | 5/6 | 6/6 | 5/5 | 5/6 | 5/6 | 2/6 | 2/6 |
| wotw | held-out | A1 | 12 | 12/12 | 12/12 | 6/10 | 8/12 | 8/12 | 12/12 | 4/12 |
| wotw | held-out | B | 12 | 10/12 | 12/12 | 9/10 | 6/12 | 11/12 | 12/12 | 4/12 |
| **all 5** | | A0 | 30 | 25/30 | 30/30 | 28/29 | 29/30 | 28/30 | 2/30 | 2/30 |
| **all 5** | | A1 | 60 | 48/60 | 60/60 | 52/58 | 54/60 | 51/60 | 56/60 | 34/60 |
| **all 5** | | B | 60 | 49/60 | 60/60 | 57/58 | 51/60 | 56/60 | 60/60 | 40/60 |

| genre | status |
|---|---|
| modern/urban | NOT AVAILABLE: no K2 text or gold exists. 0/0 FAIL on every metric. |

Check definitions: cast = number of prominent people equals gold `expected_people` (crowd = at least 5); setting; attire = period-correct; must_not_show = K2 gold items; leak = out-of-genre prop or clothing visible; style = matches the profile's palette and lighting. Per-genre detail and leak lists: `K3_report_<genre>.md`; raw rows: `K3/<genre>/judgments.json`.

## Regression baseline (step 3)

| scope | arm | prompts with leak term | cast | attire | must_not_show | overall |
|---|---|---|---|---|---|---|
| RI ch1 | compiled, 14 shots | 0/14 | 11/14 | 10/14 | 13/14 | 7/14 |
| RI ch1 | direct, 14 shots | 0/14 | 14/14 | 14/14 | 14/14 | 14/14 |
| LotM ch1 | stored suite render, 6 images | not re-scored (no stored planner output) | 6/6 | 6/6 | FAIL 0/0 | 6/6 |

LotM must_not_show and style are 0/0 FAIL (images are not mapped to gold blocks; style was not judged). RI style and setting were not judged in the baseline. Details: `K3_regress_ri.md`, `K3_regress_lotm.md`.

## Leak list with sources

Image leaks (every one is "renderer prior, not in prompt"):

| genre | arm, shot, seed | leaked item | source |
|---|---|---|---|
| pnp | A0 s1 k0 | tuxedo, strapless black evening gown | renderer prior (rendered under compiler constant `WORLD_STYLE_LEAD`) |
| sherlock | A1 s6 k0 | electric light switch | renderer prior |
| sherlock | A1 s5 k1 | electric light bulb sconce | renderer prior |
| sherlock | B s6 k1 | electric light switch | renderer prior |
| sherlock | B s5 k1 | smartphone | renderer prior |
| alice | A1 s6 k0 | utility pole with crossarms | renderer prior |
| dracula | A1 s4 k0, k1 | modern casual jacket | renderer prior |
| dracula | B s5 k1 | electric-style street lamp post | renderer prior |
| wotw | A0 s3 k0 | utility pole with crossarms | renderer prior (under `WORLD_STYLE_LEAD`) |
| wotw | A1 s3 k0, k1; s4 k0, k1 | jeans and modern jackets; hoodie; modern jackets | renderer prior |
| wotw | B s4 k0 | cowboy hats | renderer prior |

Text leaks: 0 of 90 prompts (A0 30, A1 30, B 30) contain a profile leak term. Separate from that, the compiler's own style block is a text-level leak of the opposite kind: every A0 prompt starts with "Dark moody crimson-and-ink painterly Korean dark-fantasy webtoon artwork, uniform crisp sepia-black ink lineart, deep chiaroscuro two-tone shadows ..." (30/30), and the wotw A0 images show the effect (sepia-crimson anime look, style 2/6). `colour_anchor_clause` also appears in 3 A0 prompts (1 Alice, 2 War of the Worlds).

must_not_show failures are mostly not in the leak list above because they are gold items, not leak terms: War of the Worlds B 6/12 and A1 8/12 drew a humanoid-faced Martian, and the phrase "the size of a bear" produced literal bears in several images. Dracula's gold says the lamp has "no chimney or globe"; glass-globed wall lanterns appear in many Dracula images and were NOT counted as failures (judged period oil lanterns), which flatters that row.

## What is hardcoded in the compiler (the thing measured)

- `WORLD_STYLE_LEAD` (xianxia/Korean webtoon style block, in 30/30 A0 prompts).
- "Medium dramatic webtoon shot" and "Natural colouring unchanged by the coloured light".
- The liquor-worm regex.
- `WORLD_CHARACTER_SPECS`.
- Planner examples (subway train car, dormitory, ancestral hall, thumb-sized and similar).
- Bible schema fields `combat_aesthetic` and `elder_build_default`.
- Forbidden props list (monitor, computer screen, smartphone, hologram, plus automobile, plastic bottle, electric streetlight, wristwatch as seen in the wotw A0 bible).
- The RI-only face detailer (skipped for all new genres here, so detailer behaviour on new genres is untested).

## Smallest induced-profile design that worked

Two things from the K1 profile, nothing else:

1. `style_lead`: four visual claims (line_weight, shading, palette, lighting_mood), each evidence-quoted from the text. It replaces `WORLD_STYLE_LEAD` and drives style 12/12 on every genre for B and 56/60 for A1.
2. `leak_list` terms that carry `contrast_evidence`, added to the forbidden-props list. It did not reach leak = 0 because the renderer draws items the prompt never names.

Genres, shot grammar, lettering and `format_convention` were not used by the render path. The smallest working design is therefore: the style lead plus a negative-prop list, validated against verbatim text evidence.

## What this does not show

- Different storyboards for A and B, so arm differences mix path and shot wording.
- Gold is both planner input and scoring reference.
- One judge, blind to arm but not to the cast and expected-count key; strict prominent-person count (hand-only or cropped second person fails cast).
- P&P gold pre-existed this experiment.
- Held-out plan agents were asked to add `cast` and `expected_people` after a first pass (scoring-only fields, prompt text unchanged); held-out profile needed one validator retry.
- LotM re-score covers 6 images, no prompts; modern/urban does not exist.
- 2 seeds per arm cannot rank arms with confidence: 12 images per arm per genre.

Artifacts: `K3_profile_<genre>.json`, `K3_report_<genre>.md`, `K3_regress_*`, `K3_contact_sheet.jpg`, driver `scripts/diagnostic/part_k3.py`, helpers and tests `scripts/diagnostic/k3_lib.py`, `test_k3_lib.py`.
