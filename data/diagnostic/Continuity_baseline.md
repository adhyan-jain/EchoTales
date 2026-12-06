# Continuity Baseline (CPU-only CCIP + Outfit Swatch)

Measured on CPU (`CUDA_VISIBLE_DEVICES=""`, `ECHOTALES_LLM_MODE=stub`) using `scripts/ceiling/continuity.py` (`ContinuityLedger.sequence_continuity`) with cached local ONNX models (`deepghs/anime_face_detection` `face_detect_v1.4_s` + `deepghs/ccip_onnx` `ccip-v2-caformer_s36-10`).

## Cast References Registered

| entity_id | epoch | reference frame | torso swatch |
|---|---|---|---|
| `fang_yuan` | `teen` | `data/scratch/diagnostic/style_lock/raw/OFF/ri/s12_reborn_eyes_match_cut_s0.png` | `None` (close-up face; torso clipped) |
| `fang_yuan` | `adult` | `data/scratch/diagnostic/style_lock/raw/OFF/ri/s03_fy_cliff_calm_s0.png` | present |
| `gu_yue_bo` | `default` | `data/scratch/diagnostic/style_lock/raw/OFF/ri/s07_clan_head_prayer_s0.png` | present |
| `bai_ning_bing` | `default` | `data/scratch/diagnostic/style_lock/raw/OFF/ri/s10_bai_ning_bing_inset_s0.png` | present |
| `ri_s2_lead` | `ch1` | `data/novels/RI/panels/ch1/v67_phase2/ch1_storyboard/art/reverend-insanity:1:p031.png` | present |
| `lotm_lead` | `ch1` | `data/scratch/ceiling/auto_suite_m13/lotm_ch01_full/w01/detailed/001.png` | `None` (torso clipped) |

## Sequence Measurements (num / den per entity)

| sequence | entity (epoch) | matched / frames | face_changed (num / den) | mean own_sim | min own_sim | mean outfit_dist |
|---|---|---|---|---|---|---|
| RI teen FY (`s12, s13, s14` x 3 seeds, `style_lock/raw/OFF/ri`) | `fang_yuan` (`teen`) | `9/9` | `0/9` | `0.963149` | `0.930511` | `n/a` |
| RI adult FY (`s03, s04, s06` x 3 seeds, `style_lock/raw/OFF/ri`) | `fang_yuan` (`adult`) | `6/9` | `1/6` | `0.936997` | `0.881310` | `0.396201` |
| Step 4 `Seq_baseline` `ri_s2` (`p030..p039`) | `ri_s2_lead` (`ch1`) | `3/10` | `2/3` | `0.814603` | `0.698585` | `0.578373` |
| Step 4 `Seq_baseline` `lotm_ch1_first10` (`w01+w02`) | `lotm_lead` (`ch1`) | `9/10` | `0/9` | `0.816784` | `0.746198` | `n/a` |

Notes:
- `face_changed` denominator is `n_matched` (frames in the sequence where a face was detected and assigned to that entity).
- `face_changed` counts frames where `own_sim < best_other_sim` among the cast references in the scene (`margin < 0`).
- `ri_s2` (`p030..p039`) has `2/3` matched frames where another cast reference (`fang_yuan`/`bai_ning_bing`) outscored `ri_s2_lead`'s own reference, and `7/10` frames had no face matched to `ri_s2_lead`.
- `ECHOTALES_CONTINUITY` defaults to off (`0`) and is not wired into rendering.
