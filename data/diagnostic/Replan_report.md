# Re-plan Combined Evaluation (ECHOTALES_REPLAN=1)

## Model Table
| model | params | VRAM | licence | local |
|---|---|---|---|---|
| Z-Image-Turbo Q4_K_M | 6B | 5.63 GiB alloc / 7.26 GiB reserved | Apache-2.0 | yes |
| Qwen3-4B (text encoder) | 4B | 2.71 GiB alloc (unloaded before denoise) | Apache-2.0 | yes |

## Timing & Peak VRAM (14 RI + 7 LotM sentinels x 3 seeds = 63 frames/arm)
| arm | frames | mean s/shot | median s/shot | peak alloc GiB | peak reserved GiB |
|---|---|---|---|---|---|
| OFF | 63 | 24.51 | 24.71 | 5.63 | 7.26 |
| REPLAN | 126 | 98.21 | 27.17 | 5.63 | 7.26 |

## YOLO Face/Person Count vs Sentinel Intended Range (`gate_calibrate.check_people_count`)
Note: `l05_hermes_notebook` has no entry in `LOTM_FACE_RANGE`, so 20/21 sentinels (60/63 frames per arm) are eligible.

| arm | total pass | RI pass | LotM pass |
|---|---|---|---|
| OFF | 32/60 | 19/42 | 13/18 |
| REPLAN | 22/60 | 7/42 | 15/18 |
