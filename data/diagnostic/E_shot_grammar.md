# E shot grammar (Part E1)

## Reference availability
The owner's commercial reference IS available: the official Lord of the Mysteries anime, episode 1 opening, a 58.6 s screen recording at `/home/adhyan/2026-11-20 19-04-38.mp4` (outside the repo, never committed; contact sheets of it are under `data/scratch/reference/lotm_anime/`). The first 8 s are a browser window, so the analysed span is 8 s to 58 s (50 s). It is one scene with one protagonist alone in a room, so its single-subject share is a property of this scene, not a general law of donghua; a crowd or dialogue scene would show more people per frame. Nothing here covers manhua or manhwa pacing in seconds (there is no clock), only the RI manhua reference notes below.

## Method and its limits
- Shots, shot types, people per frame and face-size class are my own hand labels of a 1 fps contact sheet (`REF_SHOTS` in `scripts/diagnostic/part_e.py`, start second per shot). One reader, not blind.
- Automatic checks failed on this clip, so they are not used for the numbers: the anime-face YOLO found a face in 1 of 202 frames sampled at 4 fps (0.5%, dark painterly light and partial faces); ffmpeg scene detection found 19 cuts at threshold 0.15 and 116 at 0.05 (flicker and flare), against 33 by hand. The hand count is the reported one; treat it as +-3.

## Shot grammar table (clip, 8 s to 58 s)
| measure | value | denominator |
|---|---|---|
| shots | 33 | 50 s |
| cuts per 10 s | 6.6 | 50 s |
| mean shot length | 1.52 s | 33 shots |
| extreme close-up (eye, hand, wound) | 4/33 (12%) | shots |
| close-up (face, hand on body) | 6/33 (18%) | shots |
| medium or wide with a person | 5/33 (15%) | shots |
| object insert | 8/33 (24%) | shots |
| inset vignette panel (flash-back, imagined) | 5/33 (15%) | shots |
| establishing wide, no person | 2/33 (6%) | shots |
| effect wide or abstract flash | 3/33 (9%) | shots |
| shots with no person | 16/33 (48%) | shots |
| shots with exactly one person | 17/33 (52%) | shots |
| shots with two or more people | 0/33 (0%) | shots |
| single-subject share of shots that show a person | 17/17 (100%) | 17 person shots |
| ECU+CU share of shots that show a person | 10/17 (59%) | 17 person shots |

## Face-size distribution (person shots only, face height as share of frame height, by eye)
| class | face height | shots |
|---|---|---|
| extreme close-up | over 40% | 4/17 |
| close-up | 20-40% | 6/17 |
| medium or wide | under 20% or no face (back of head, silhouette) | 5/17 |
| inset vignette | small, inside a frame within the frame | 2/17 |

## What the reference does (visible in the frames)
1. It never shows two people in one frame in this scene; every person shot is one subject, and 10 of 17 are close or extreme close.
2. Faces are partial (half in shadow, one eye, back of head, reflection in a mirror), which removes the face-identity burden.
3. Two empty establishing wides (the attic, the red-moon city with a date card) each open a location; none is used as filler.
4. About 40% of shots are object inserts or insets (blood, revolver, notebook, flash-back vignettes), at a pace of about 6.6 cuts per 10 s.
5. Imagined or remembered content is boxed as an inset with a blurred border, never staged in the room.

## RI manhua reference (from `docs/results/MANHWA_DIRECTING_PATTERNS.md`, 179 slices of RI ch1, read by Opus 2026-11-27)
- The cliff siege (slices 6-37, the same scene as our s1) turns the anonymous besiegers into five or more individual accusers, each with a close-up and a grudge line, plus a tall full-body hero shot and three inserts (blood drop, whipping hair, eye extreme close-up).
- Peak beats get 3-5 panels (shout, face, reaction, insert); exposition shrinks to captions.
- Crowds appear only as wide strips or SFX spreads, not as a hero-and-crowd group portrait.

## Our own gold: RI ch1 s1 (`data/gold/breakdowns/ri_ch01_s1.json`)
- 31 blocks, 5 beats, 10 utterances, 7 speaker slots (4 accusers, 3 crowd speakers) plus Fang Yuan, who has 3 lines (one poem, two thoughts).
- Beat 1 accusers, beat 2 turn and poem at sunset, beat 3 memory (flash-back inset), beat 4 laugh, beat 5 alarm then blinding burst.
- `must_not_show`: literal war flag or banner pole, a floating cicada insect.

## Derived shot-grammar targets for a generator on this renderer
| rule | source | evidence |
|---|---|---|
| at least 70% of shots are one person as close-up or medium | clip: 17/17 person shots single-subject; D3 single CU 8/8, MS 7/8 | `D_renderer_limits.md` |
| two-person exchange as over-the-shoulder, not two-shot | D3 two-shot 0/8 vs OTS 7/8 (the second person gets no anchor) | `D3_results.json` |
| crowds as soft out-of-focus background or tiny silhouettes, never a sharp group | D3 crowd_wide 1/8; manhua uses strips and SFX | `D3_results.json` |
| no empty-establishing frame promised by a negation | D3 establishing 0/8 (guidance 0 ignores 'empty of people') | `D3_results.json` |
| about one in three shots is an object insert or an inset | clip: 8 inserts + 5 insets of 33 | this file |
| 4-7 cuts per 10 s of screen time | clip: 6.6 | this file |

Next: `E_grammar_test.md` tests these rules on RI s1.
