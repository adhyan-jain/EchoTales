# RI chapter 1: adaptation analysis (blind, then de-blinded)

Row ids in panels.jsonl use the chapter's blind label as prefix. Blind labels (key opened after `chapter_scores.json` was saved): A=ChatGPT frontier, B=P1 packaged render, C=V7 research harness. Single judge (Claude). Rows in `panels.jsonl` are grouped per page / strip segment, not per individual panel. Frontier defect lists are notable defects only, not exhaustive. Comprehension key: `comprehension_key.json` (written first).

## Scores (0-5), probe accuracy (10 questions), defects by severity

| dimension | ChatGPT frontier | P1 packaged render | V7 research harness |
|---|---|---|---|
| beat_coverage | 4 | 4 | 3 |
| causality_clarity | 4 | 2 | 2 |
| character_interiority | 4 | 2 | 2 |
| subtext_tone | 4 | 2 | 2 |
| information_management | 3 | 3 | 3 |
| pacing | 3 | 2 | 2 |
| visual_continuity | 4 | 2 | 1 |
| page_scroll_flow | 4 | 3 | 2 |
| craft_aesthetics | 5 | 3 | 2 |
| adaptation_choices | 3 | 2 | 2 |
| **mean** | 3.8 | 2.5 | 2.1 |
| probe right/wrong/cant | 6/3/1 | 8/1/1 | 7/1/2 |
| defects sev1/2/3 | 5/15/3 | 1/9/4 | 6/9/1 |

Probe caution: answers use all page text, so a verbatim text dump keeps probe accuracy high even when the pictures are wrong. Same-face check (all three): see below.

## What each system understood and missed

**Frontier.** Frontier (ChatGPT) delivered the chapter's arc: calm dying demon, six-hour standoff staged with blood/eyes/crowd reaction close-ups (A-013..A-015), the poem over a smiling close-up with an Earth flashback (A-016), a time-clock vortex for the Cicada (A-018), and a rebirth reveal acted on the face (A-027). It missed the 'I shall still be a demon next life' intention, and invented content that changes meaning: rank-three-and-stalled Fang Yuan, a 'Tie Gu' clan, a female Bai Ning Bing, 'Fang Yuan is gone, their genius is dead' (A-021..A-024), '300 years', and three near-duplicate elder-discussion pages (retries).

**P1.** P1 (webtoon strip) kept every text beat by pasting the source sentences, so a reader can follow, but the pictures do not carry the story: a market square in daylight replaces the bloody mountain stand-off (B-s1), the clan head is the same face and hair as Fang Yuan (B-s2..B-s5) and the elders are young clones, so the closing reveal has no image contrast.

**V7.** V7 (comic pages) also pastes the text but the art is incoherent: an interior hall and black robe for the opening (C-p1), moonlight for sunset, palette changing between b/w, red and sepia, clipped balloons (C-p6, C-p7), an invented boy-with-cicada forest panel (C-p10).

## Same-face check

Frontier: only bystander clones (three young heroes in A-014, two smiling rivals in A-021); leads, elders and Fang Yuan are distinct by hair, beard and robe. P1: severe, the clan head, elders and Fang Yuan share one face. V7: faces drift panel to panel and crowds are faceless dark robes.

## Three biggest local-vs-frontier gaps and their stage

1. Beat staging with reaction/silence panels and a Gu-time visual metaphor (frontier A-013..A-018) vs local one-sentence-one-panel dumps. Stage: **director shot planning + lettering/composition**.
2. Setting and period carried through (rain, night, shrine, sunset, robes): local replaced the mountain and the night village with market/hall/day. Stage: **world/compiler (setting not in prompt) and appearance (outfit)**.
3. Distinct faces for lead vs elders vs crowd: P1 clan head = Fang Yuan; V7 elders faceless. Stage: **persona/renderer identity lock, plus the adult-face style lead**.
