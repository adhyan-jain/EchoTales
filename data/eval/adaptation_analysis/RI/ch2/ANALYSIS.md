# RI chapter 2: adaptation analysis (blind, then de-blinded)

Row ids in panels.jsonl use the chapter's blind label as prefix. Blind labels (key opened after `chapter_scores.json` was saved): A=P1 packaged render, B=ChatGPT frontier, C=V7 research harness. Single judge (Claude). Rows in `panels.jsonl` are grouped per page / strip segment, not per individual panel. Frontier defect lists are notable defects only, not exhaustive. Comprehension key: `comprehension_key.json` (written first).

## Scores (0-5), probe accuracy (10 questions), defects by severity

| dimension | ChatGPT frontier | P1 packaged render | V7 research harness |
|---|---|---|---|
| beat_coverage | 4 | 4 | 4 |
| causality_clarity | 4 | 2 | 3 |
| character_interiority | 4 | 2 | 3 |
| subtext_tone | 4 | 2 | 3 |
| information_management | 3 | 3 | 3 |
| pacing | 3 | 2 | 2 |
| visual_continuity | 4 | 2 | 2 |
| page_scroll_flow | 4 | 3 | 3 |
| craft_aesthetics | 5 | 3 | 2 |
| adaptation_choices | 4 | 2 | 2 |
| **mean** | 3.9 | 2.5 | 2.7 |
| probe right/wrong/cant | 9/1/0 | 9/0/1 | 9/0/1 |
| defects sev1/2/3 | 3/3/1 | 0/3/2 | 4/3/0 |

Probe caution: answers use all page text, so a verbatim text dump keeps probe accuracy high even when the pictures are wrong. Same-face check (all three): see below.

## What each system understood and missed

**Frontier.** Frontier was best here: the legend and cost of the Cicada in three panels (B-004), a memory/treasure montage (B-006), mountain-boar mortal-danger metaphor (B-007), cage-village (B-008), twins staged with a creaking door and hunched Fang Zheng (B-009, B-010), the C-vs-A reversal staged at the ceremony (B-013, with the wrong grade B for Fang Zheng), and a calm menace close (B-014). Faults: the first composite attempt (B-003) invents living parents and a family breakfast (the source says orphans), a sunset ending, and about eight near-identical window close-ups.

**P1.** P1 again kept the text: Fang Yuan is lettered at length and a birdcage metaphor panel (A-s2) is good, but he stands before the same pointing-crowd stock panel in a scene that is a lone man at a night window, and the twins are the same adult face.

**V7.** V7 stays in a dark red room with static seated reading panels; Fang Zheng is distinguishable (short hair, mirror panel, kneeling) and the 'You can leave' / moonlit exit end is clear (C-p6, C-p7), but captions are long paragraphs and Fang Yuan's hair/robe drift.

## Same-face check

Frontier: twins differ by hair and clothing, no clones. P1: twins and bystanders share one adult face (A-s2). V7: Fang Zheng is distinct (short hair) but Fang Yuan changes between panels.

## Three biggest local-vs-frontier gaps and their stage

1. Exposition by visual metaphor (time river, boar, lotus Gu) and image-led interiority vs paragraph captions over seated figures. Stage: **director shot planning + composition/lettering**.
2. Solitary night interior preserved by frontier; P1 puts a crowd behind every monologue. Stage: **director/compiler crowd slot default (P1 manifest: 34 of 52 prompts contain 'crowd')**.
3. Two brothers distinguished by hair/costume (frontier) vs near-identical adults (P1) or drifting (V7). Stage: **persona/renderer**.
