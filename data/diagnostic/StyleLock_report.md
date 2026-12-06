# Style Lock Evaluation (Re-plan Item 1)

## Model Table
| model | params | VRAM | licence | local |
|---|---|---|---|---|
| Z-Image-Turbo Q4_K_M | 6B | 5.63 GiB alloc / 7.26 GiB reserved | Apache-2.0 | yes |
| Qwen3-4B (text encoder) | 4B | 2.71 GiB alloc (unloaded before denoise) | Apache-2.0 | yes |

## Timing & Peak VRAM (14 RI + 7 LotM sentinels x 3 seeds = 63 frames/arm)
| arm | frames | mean s/shot | median s/shot | peak alloc GiB | peak reserved GiB |
|---|---|---|---|---|---|
| OFF | 63 | 24.51 | 24.71 | 5.63 | 7.26 |
| ON | 63 | 25.23 | 25.97 | 5.63 | 7.26 |

## Realism Proxy (flat_ratio < 0.72 and quant_colors > 1800)
| arm | total photoreal | RI photoreal | LotM photoreal | mean flat_ratio | mean quant_colors |
|---|---|---|---|---|---|
| OFF | 0/63 | 0/42 | 0/21 | 0.8776 | 1639.9 |
| ON | 0/63 | 0/42 | 0/21 | 0.8782 | 1740.6 |
