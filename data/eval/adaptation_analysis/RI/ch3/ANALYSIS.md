# RI chapter 3: adaptation analysis (blind, then de-blinded)

Row ids in panels.jsonl use the chapter's blind label as prefix. Blind labels (key opened after `chapter_scores.json` was saved): A=V7 research harness, B=ChatGPT frontier, C=P1 packaged render. Single judge (Claude). Rows in `panels.jsonl` are grouped per page / strip segment, not per individual panel. Frontier defect lists are notable defects only, not exhaustive. Comprehension key: `comprehension_key.json` (written first).

## Scores (0-5), probe accuracy (10 questions), defects by severity

| dimension | ChatGPT frontier | P1 packaged render | V7 research harness |
|---|---|---|---|
| beat_coverage | 4 | 3 | 3 |
| causality_clarity | 4 | 2 | 2 |
| character_interiority | 4 | 2 | 2 |
| subtext_tone | 3 | 2 | 2 |
| information_management | 4 | 3 | 2 |
| pacing | 4 | 2 | 2 |
| visual_continuity | 4 | 2 | 1 |
| page_scroll_flow | 4 | 3 | 3 |
| craft_aesthetics | 5 | 3 | 2 |
| adaptation_choices | 3 | 2 | 1 |
| **mean** | 3.9 | 2.4 | 2.0 |
| probe right/wrong/cant | 9/1/0 | 9/0/1 | 8/1/1 |
| defects sev1/2/3 | 3/3/0 | 0/4/2 | 0/7/4 |

Probe caution: answers use all page text, so a verbatim text dump keeps probe accuracy high even when the pictures are wrong. Same-face check (all three): see below.

## What each system understood and missed

**Frontier.** Frontier gave the whole beat chain with acting: watchman clappers and the fatigue/will line (B-p1), Shen Cui's steaming basin against Fang Yuan's cold eyes (B-p2, B-p3), Fang Zheng's jealousy at the frame edge and the fat old servant (B-p4), 'You can leave' and her confusion (B-p5), consistent colour-coding (FY maroon, FZ blue, SC green) on the dawn walk (B-p7), gossiping youths with the shadow metaphor (B-p8, B-p9). Faults: an invented village-guardians plotting scene (B-p10), and the ending softened to 'a small obstacle' so the contemptuous 'go aside and scram' menace is lost (B-p11, B-p12).

**P1.** P1: everyone in a green robe and the same face, with the stock crowd standing in the bedroom (C-s1, C-s2); text beats all present, the pale-green bamboo setting matches the source.

**V7.** V7: modern business suits, ties and sunglasses, a modern paved street, a shirtless man in bed, a red sunset instead of a blue pre-dawn (A-p1..A-p4); final page has no letters (A-p7). Worst of the nine adaptations.

## Same-face check

Frontier: Fang Zheng and Fang Yuan are close in hair but costume-coded; two gossiping youths are clones (B-p8). P1: Fang Yuan, Fang Zheng, Shen Cui all green and one face type (C-s1). V7: brothers barely distinguishable (A-p3).

## Three biggest local-vs-frontier gaps and their stage

1. Period and genre correctness (V7 suits and sunglasses). Stage: **compiler: the V7 panel prompt is a one-line narrative sentence with no world style lead or outfit lock (panel_plan.jsonl); the harness lacks the setting gate (V7_RECIPE)**.
2. Subtext staging: dismissal and jealousy as framing/eyeline vs verbatim captions. Stage: **director shot planning**.
3. Costume/face differentiation per character. Stage: **persona/appearance: P1 manifest prompt gives Fang Yuan Shen Cui's 'pearl hairpin' and a 'thin silk blanket' as clothing (appearance facts leak)**.
