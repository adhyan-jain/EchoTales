# E grammar test: RI s1, 12 shots, frozen renderer, same seeds

Scene: `data/gold/breakdowns/ri_ch01_s1.json` (cliff siege, blocks 0-30, 5 beats). Renderer frozen as in D (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, anchor face detailer .45/.52). Seed of beat i is identical in both arms (`11000 + 13 i`). Judge: CCIP + YOLO face count (auto) plus my own reading of every image (no VLM; ollama not allowed), one reader, not blind to the arm. Codes in `E_judgments.json`. 0/0 = FAIL.

## Shot plan compliance (planned kinds, before rendering)
| arm | shots | CU or MS single subject | + OTS | two-shot / crowd / empty establishing |
|---|---|---|---|---|
| grammar | 12 | 9/12 (75%) | 11/12 (92%) | 0/12 |
| control | 12 | 0/12 (0%) | 0/12 (0%) | 9/12 |

Grammar arm target: at least 70% single-subject CU/MS (the strict count above), soft crowds, OTS for exchanges, no two-shot, no empty establishing. The control arm is my construction of the shot mix the default pipeline produces and D3 measured as failing; it is a designed contrast, not a measured pipeline output.

## Rendered results (paired, 12 beats per arm)
| arm | identity (where a named cast applies) | attire | must_not_show + extra person | shot type achieved | expression + action as asked | face count in range | pass all |
|---|---|---|---|---|---|---|---|
| grammar | 9/10 | 12/12 | 12/12 | 12/12 | 10/12 | 12/12 | 10/12 |
| control (no grammar) | 5/6 | 9/12 | 10/12 | 12/12 | 9/12 | 12/12 | 5/12 |

## Baseline-v3 on the same scene (real pipeline renders, blocks 0-30 = sentinels s01-s06)
| column | pass | denominator |
|---|---|---|
| baseline-v3 engine prompts, sentinels s01-s06 | 3 | 6 |
| hand prompt best-of-1 (D1 candidate 0), s01-s06 | 3 | 6 |
| grammar arm (this test) | 10 | 12 |
| control arm (this test) | 5 | 12 |

The baseline rows come from `D1_results.json` under the D1 rule (eye codes plus CCIP). The sentinels cover six of the beats with single-image shots, so the denominators differ (6 vs 12) and the rows are context, not a paired test; the paired comparison is grammar vs control.

## Per-shot
| id | arm | kind | faces | identity | judge codes |
|---|---|---|---|---|---|
| G01 | grammar | OTS | 1 | PASS/0.92 | - |
| G02 | grammar | MS | 1 | FAIL/0.92 | action |
| G03 | grammar | CU | 1 | PASS/0.92 | - |
| G04 | grammar | MS | 1 | PASS/0.92 | - |
| G05 | grammar | INSERT | 0 | N/A | - |
| G06 | grammar | CU | 1 | PASS/0.93 | - |
| G07 | grammar | OTS | 1 | PASS/0.91 | - |
| G08 | grammar | CU | 1 | PASS/0.95 | - |
| G09 | grammar | MS | 1 | PASS/0.94 | - |
| G10 | grammar | CU | 1 | N/A | - |
| G11 | grammar | MS | 1 | PASS/0.94 | action |
| G12 | grammar | CU | 1 | PASS/0.94 | - |
| C01 | control | TWO | 2 | PASS | - |
| C02 | control | CROWD | 4 | N/A | attire |
| C03 | control | TWO | 2 | PASS | - |
| C04 | control | CROWD | 5 | N/A | attire |
| C05 | control | ESTAB | 0 | N/A | extra_person |
| C06 | control | WIDE | 4 | PASS/0.94 | - |
| C07 | control | TWO | 2 | PASS | - |
| C08 | control | WIDE | 4 | FAIL/0.91 | expression |
| C09 | control | ESTAB | 0 | N/A | extra_person |
| C10 | control | CROWD | 5 | N/A | attire,expression |
| C11 | control | WIDE | 1 | PASS/0.93 | action |
| C12 | control | CROWD | 0 | N/A | - |

Contact sheet (rows = beats; columns grammar | control; green border = grammar arm): `data/diagnostic/E_grammar_sheet.jpg`. Full-size sheet and images: `data/scratch/diagnostic/E/` (not committed).

## Reading the result (what it shows and what it does not)
1. Grammar arm 10/12, control arm 5/12, same seeds, same renderer, one image per beat. Baseline-v3 on the six sentinel beats of this scene is 3/6. With n=12 per arm and one seed each this is a direction, not a significance test.
2. Where the control lost: crowd palette (C02, C04: beige, brown and white robes against the requested slate-blue and indigo; the same strict reading as D3 crowd_wide, a looser reading gives C02 and C04 a pass and the control 7/12), person in an "empty" establishing frame (C05, C09: D3 establishing 0/8 again), group expression and posture not as asked (C10), laugh not achieved plus identity miss (C08, the D1 s04 laugh failure), energy burst with the hero standing apart from it (C11).
3. Where the grammar lost: G02 (identity miss at margin 0.04; the pointing arm is a hand on the rock) and G11 (the hero is not engulfed; green sparks at the hand only). C11 has the same energy shortfall, so the engulfing-light beat fails with or without the grammar.
4. The D3 two-shot failure (0/8) did NOT reproduce here: the three control two-shots (C01, C03, C07) pass the both-argmax identity test, 3/3. In D3 the second person was the clan head, whose text-only render never matched the clan_head reference; here the second person is an accuser whose reference is itself a text-only render of the same spec, so the match is easy. Treat "two named people" as unsolved for characters whose reference is not a text render of the same words, and do not read 3/3 as a general fix. By eye the control two-shots are also static: both figures face the camera side by side, not the hostile face-off of the gold.
5. The grammar costs storytelling: the siege geometry (hero ringed by accusers) is the main point of beat 1, and the best picture of it in this test is the control C04 (ring of silhouettes around the hero in a blood pool at sunset), which fails only the crowd-palette rule. C12 (energy burst over a silhouette crowd) is also better narrative than G11/G12 and passes. So the rule "no crowd wide" is too strict: backlit silhouette crowds with no named palette pass, sharp crowds with a named palette do not.
6. Judge limits: me alone, not blind to the arm, no VLM. Ambiguous cases left unflagged: G04 holds a thin dark rod (reads as a sword hilt or staff, not a banner), G08 shows a faint smirk rather than a clear smile, G09 is knee-up frontal rather than low-angle, G12 is lit warm rather than crimson-and-emerald. Flag any of them and the grammar arm falls to 9/12 or lower, still above the control. The control arm is a constructed contrast (it uses the shot mix D3 measured as failing), not output from the live pipeline.
7. Cost: about 25 s per 768x960 or 1024x768 candidate plus about 20 s for the detailer on anchored shots; 24 images took 20.1 minutes of one GPU job (t2i 409 s + 411 s, detailer 229 s + 154 s; peak VRAM 7.5 GiB reserved of 8; `D_run_log.jsonl` labels `e grammar` and `e control`).

## Rules this supports for a shot-grammar generator
- Prefer one anchored person per frame as CU/MS/OTS (grammar arm: 9 CU/MS + 2 OTS + 1 insert of 12; 9/10 identity checks pass).
- Express a crowd as a soft or backlit silhouette ring or as the background of an anchored shot, with no named robe palette.
- Replace an "empty establishing" frame with an object insert or a landscape with a tiny silhouette allowed (C05 and C09 show the renderer will add a person).
- Keep a beat's key event (engulfing light, a laugh) out of the grammar's pass count until the renderer can do it: it failed in both arms.

