| arm | model | auto pass | faces in range | CCIP identity pass | median s/shot | peak VRAM (torch alloc GiB) |
|---|---|---|---|---|---|---|
| A | Z-Image-Turbo Q4_K_M (current) | 16/42 | 19/42 | 7/21 | 26.42 | 5.63 |
| B | Z-Image-Turbo Q8_0 | NOT RUN | | | | |
| C | NoobAI-XL 1.1 (Illustrious family) | 9/42 | 14/42 | 1/21 | 19.63 | 6.16 |
| D | Two-stage: A composition, then C img2img refine (strength 0.40) | 18/42 | 21/42 | 7/21 | 35.97 | 6.16 |
| AD | A + current anchor face detailer (reference) | 18/42 | 20/42 | 9/21 | - | - |

| sentinel | A passes of 3 | B passes of 3 | C passes of 3 | D passes of 3 | AD passes of 3 |
|---|---|---|---|---|---|
| s01_accuser1 | 0 | 0 | 0 | 0 | 0 |
| s02_accuser4_female | 0 | 0 | 0 | 0 | 0 |
| s03_fy_cliff_calm | 0 | 0 | 0 | 0 | 1 |
| s04_fy_laughing | 3 | 0 | 0 | 3 | 3 |
| s05_crowd_reaction_laugh | 0 | 0 | 1 | 0 | 0 |
| s06_energy_surge_boom | 1 | 0 | 2 | 3 | 1 |
| s07_clan_head_prayer | 0 | 0 | 0 | 0 | 0 |
| s08_elders_kowtow | 3 | 0 | 2 | 1 | 3 |
| s09_corridor_elder | 0 | 0 | 0 | 0 | 0 |
| s10_bai_ning_bing_inset | 1 | 0 | 1 | 1 | 1 |
| s11_clan_head_window | 3 | 0 | 1 | 3 | 3 |
| s12_reborn_eyes_match_cut | 3 | 0 | 1 | 3 | 3 |
| s13_young_palms_fist | 1 | 0 | 1 | 3 | 2 |
| s14_reborn_window | 1 | 0 | 0 | 1 | 1 |

Notes (measured 2026-12-05/06, RTX 8 GB laptop GPU, one GPU job at a time, no CPU offload in any run arm):
- B NOT RUN. Reason 1: Q8_0 GGUF is 7.22 GB and the download ran at about 220 MB/h (151 MB at 23:11, 372 MB at 00:14), ETA about 30 h. Reason 2: no bf16 transformer on disk, so fp8 cannot be derived locally. Projection from arm A's measurement: peak alloc 5.52 GiB with 3.84 GiB resident weights, so Q8 (6.73 GiB weights) would peak near 8.4 GiB on a 7.7 GiB card, i.e. it needs CPU offload. Not measured; the partial download was deleted.
- Median s/shot for D is the sum A (26.42) + refine stage (9.55); the refine stage alone is 9.55 s plus a 45.7 s one-off SDXL load. AD (reference, current product) = A 26.42 + detail batch 772.0 s / 38 jobs = 20.3 s, about 46.7 s per shot (4 of 42 frames had no face and were copied).
- Pass = intended face count in range AND not a CCIP identity failure where identity applies; this is more lenient than the Step 0 by-eye 5/14 and is only comparable across arms. 2 of 42 is inside noise.
- C ran with only a model-family wrapper (quality prefix, model-card negative, 35 steps, CFG 7), the frozen prompts encoded in 75-token chunks (up to 6 chunks) because they exceed CLIP's 77-token window; VAE tiled at 512 px (untiled decode OOMed at 7.7 GiB).
