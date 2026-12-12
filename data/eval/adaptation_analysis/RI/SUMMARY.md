# RI ch1-3 adaptation analysis: summary (protocol `docs/research/ADAPTATION_ANALYSIS_PROTOCOL.md`)

Three adaptations of each chapter judged blind (labels A/B/C re-randomised per chapter, key sealed in `data/scratch/analysis/blind_key.json`, opened after scores were saved): ChatGPT frontier, V7 research harness (comic pages), P1 packaged render (webtoon strips). Per-chapter detail: `ch1/`, `ch2/`, `ch3/` (`comprehension_key.json` written first, `panels.jsonl`, `chapter_scores.json`, `ANALYSIS.md`).

## Scorecard (mean of ch1-3, 0-5, de-blinded)

| dimension | frontier | P1 | V7 |
|---|---|---|---|
| beat coverage | 4.0 | 3.7 | 3.3 |
| causality and clarity | 4.0 | 2.0 | 2.3 |
| character interiority | 4.0 | 2.0 | 2.3 |
| subtext and tone | 3.7 | 2.0 | 2.3 |
| information management | 3.3 | 3.0 | 2.7 |
| pacing | 3.3 | 2.0 | 2.0 |
| visual continuity | 4.0 | 2.0 | 1.3 |
| page and scroll flow | 4.0 | 3.0 | 2.7 |
| craft and aesthetics | 5.0 | 3.0 | 2.0 |
| adaptation choices | 3.3 | 2.0 | 1.7 |
| **mean** | **3.87** | **2.47** | **2.27** |
| reader probe right (of 30) | 24 | 26 | 24 |
| severity-weighted defects ch1-3 (noted ones) | frontier 65 (mostly invention) | 57 | 63 |

Per chapter means (frontier / P1 / V7): ch1 3.8 / 2.5 / 2.1, ch2 3.9 / 2.5 / 2.7, ch3 3.9 / 2.4 / 2.0. P1 slightly beats V7 overall (V7 is worse on continuity and choices: ch3 has modern suits and sunglasses). The probe score is not a discriminator: both local systems paste the source sentences into captions, so a reader gets the facts from text while the pictures contradict them (daylight market for a mountain stand-off; a crowd around a lone night monologue). Where the frontier lost probe points it was invention (ch1 elders scene, Fang Zheng graded B in ch2), not omission.

## Where the frontier is better (concrete)

- **Staging by importance.** ch1 stand-off: blood drip, lone figure, eye close-up, crowd flinch, sunset turn (A-013..A-015) vs one panel per sentence. Poem over a smiling close-up with an Earth flashback (A-016). Time-clock vortex for the Cicada (A-018).
- **Exposition by image.** ch2: river of time, golden Cicada and the life-cost line in three panels (B-004), treasure and map montage (B-006), mountain boar as mortal-danger metaphor (B-007), village as cage (B-008). Local used paragraph captions over seated or standing figures.
- **Subtext through framing and character coding.** ch3: Shen Cui's warm face against Fang Yuan's cold eyes, Fang Zheng's jealousy at the frame edge, the old servant panel (B-p2..B-p5); Fang Yuan maroon, Fang Zheng blue, Shen Cui green across the chapter.
- **Same-face.** Checked on all three: frontier only clones bystanders (3 young heroes ch1, 2 rivals ch1, 2 gossipers ch3) while leads stay distinct. P1 gives the clan head, elders and Fang Yuan one face (ch1) and the brothers and Shen Cui one face (ch2-3). V7 drifts between panels.
- **Where the frontier is worse:** invention that changes meaning (ch1: Bai Ning Bing female, Tie Gu clan, Fang Yuan rank three and stalled, "300 years", three duplicate retry pages; ch2: living parents, B-tier; ch3: guardians plotting scene) and softened menace in the "go aside and scram" ending. No grounded-fact check exists.

## Local defects ranked by share (P1 and V7 combined, severity-weighted, 120 points) and stage

| rank | share | defect | stage (evidence) |
|---|---|---|---|
| 1 | 27% | same face, wrong age, wrong outfit | persona/appearance and renderer. P1 style lead says "adult proportions and mature faces" for everyone, and its manifest prompt gives Fang Yuan Shen Cui's pearl hairpin and a "thin silk blanket" as clothing (appearance facts leak). V7_STATUS: the harness maps every `fang_yuan` window to one anchor. |
| 2 | 24% | wrong or anachronistic setting (market for mountain, day for night, suits and sunglasses) | world and compiler. V7 `panel_plan.jsonl` prompt is a bare narrative sentence, no style lead, outfit or setting tokens (V7_RECIPE: the setting gate and style lead are not in this harness); P1 composes a crowd slot (34 of 52 ch3 prompts contain "crowd"). |
| 3 | 24% | static staging, invented panels, missing beats | director. Seated or standing portrait panels for monologues; crowd stock panel reused. |
| 4 | 21% | verbatim text dump, clipped balloons, empty final page | composition and lettering. Source sentences placed 79 of 79 into letters (v6 notes) with no condensation. |
| 5 | 3% | artifacts | renderer. |

The renderer itself is a minor share. The main losses are upstream of image generation.

## Top 5 targets for Stage 2 trials

1. **Short scene-state prompts with a world style lead** (setting, time, weather, period outfit as tokens inside the CLIP budget; setting gate). Evidence: ch3 V7 suits (9 points), P1 market and crowd settings (13), V7 sunset/moonlight errors.
2. **Per-character identity: distinct face, hair and costume codes, multi-reference and region masks** for two-person shots; drop the "mature faces for all" lead for teens. Evidence: P1 same-face 19 points; the frontier succeeds with a design-sheet colour code (ch3 B-p7).
3. **Capability-aware shot planning by beat importance**: reaction close-ups, silence panels, establishing shots; crowd only when a beat names one. Evidence: A-013..A-015 vs P1 crowd panel behind lone monologues; director share 24%.
4. **Condensing lettering with a speaker model**: one short line per balloon, speaker-aware placement, no clipping, narration only where it adds. Evidence: 17 points of text dump and 6 of balloon clipping; frontier boxes are 8-12 words.
5. **Graph-grounded uncertainty and invention check** (use the KG as a validator against the storyboard). This is where the local system can beat the frontier: ch1 gender swap, clan name, rank and "300 years", ch2 parents and grade, ch3 invented plot; and "don't know" for beats the graph does not cover.

## Honest limits

- **Blinding is weak.** Style, lettering look, format (grid pages vs scroll strips vs text-heavy captions) and the ChatGPT design sheets and failed retries identify each system within a minute; I inferred the mapping before opening the key and it was correct. Scores can therefore carry preference for the glossy look; I tried to score evidence panel ids, not impressions.
- **Single judge** (one Claude pass), no inter-rater check. Confounds: page format changes the flow score; the frontier ch1 set includes failed duplicates counted against it; the frontier's page count was model-chosen.
- Panel rows are grouped per page or strip segment (about 77 rows for 300+ panels), not per panel; frontier defect lists are notable ones only. P1 strips were viewed at 40-62% scale, so fine lettering was not checked. The probe measure rewards text dumps. The owner gold is `machine_candidate` (owner brief review), used only to check the key.
