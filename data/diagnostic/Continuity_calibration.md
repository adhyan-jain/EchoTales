# CCIP Continuity Judge Calibration Against Owner Face Flags

Measured CPU-only (`CUDA_VISIBLE_DEVICES=""`, `.venv/bin/python`) using `scripts/ceiling/ccip_utils.py` (`detect_faces` via `deepghs/anime_face_detection` `face_detect_v1.4_s` + `embed_ccip` via `deepghs/ccip_onnx` `ccip-v2-caformer_s36-10/model_feat.onnx` + `model_metrics.onnx`) and `scripts/ceiling/continuity.py` (`ContinuityLedger`) on the 90-frame Gate set (`data/diagnostic/Gate_label_key.json`, `data/diagnostic/Gate_label_form.md`).

Note on `imgutils.metrics.ccip`: the `imgutils` Python package is not installed in `.venv` (`ModuleNotFoundError: No module named 'imgutils'`). However, `ccip_utils.py` invokes the exact upstream ONNX backend (`deepghs/ccip_onnx`, `ccip-v2-caformer_s36-10`): `model_metrics.onnx` outputs `ccip_difference` (`diff`), `ccip_sim = max(0, 1 - diff)`, and `metrics.json` in the local snapshot supplies `ccip_default_threshold = 0.207757` (`ccip_difference <= 0.207757`, equivalently `ccip_sim >= 0.792243`, for a SAME verdict). Across all evaluated pairs, `ccip_diff = (1 - raw_cosine) / 2`, so `ccip_sim = (1 + raw_cosine) / 2`.

## 1. Face Crops Collected (Primary Face `faces[0]`)

All target gate frames yielded at least one detected face (`n_faces >= 1`). Because `step0_ri` and `AD` share identical PNG files for several scenes (verified by SHA-256), tables below report both all gate-frame pairs and deduplicated unique-image pairs.

| group | `sid`s included | gate frames | unique PNGs | primary face conf range |
|---|---|---|---|---|
| `teen_fy` (15yo Fang Yuan) | `s12_reborn_eyes_match_cut` (5), `s13_young_palms_fist` (5), `s14_reborn_window` (5) | 15 | 13 | 0.796 - 0.864 |
| `adult_fy` (first-life Fang Yuan) | `s03_fy_cliff_calm` (6), `s04_fy_laughing` (6), `s06_energy_surge_boom` (6) | 18 | 15 | 0.793 - 0.875 |
| `clan_head` (Gu Yue Bo) | `s07_clan_head_prayer` (6), `s11_clan_head_window` (5) | 11 | 10 | 0.739 - 0.847 |
| `bai_ning_bing` (Vol 1 male prodigy) | `s10_bai_ning_bing_inset` (5) | 5 | 4 | 0.858 - 0.874 |

Duplicate-file pairs inside groups: `G21=G52` and `G30=G45` (`teen_fy`), `G17=G28`, `G63=G81`, and `G36=G86` (`adult_fy`), `G33=G84` (`clan_head`), `G66=G80` (`bai_ning_bing`).

## 2. Pairwise CCIP Similarity, Raw Cosine, and Threshold Verdict

### A. All Gate-Frame Pairs (excluding self-pairs)

| comparison | category | n pairs (dup) | `ccip_sim` min / med / max | `raw_cosine` min / med / max | `ccip_diff` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|---|
| `teen_fy vs teen_fy` | same-character | 105 (2) | 0.8102 / 0.8972 / 1.0000 | 0.6204 / 0.7944 / 1.0000 | 0.0000 / 0.1028 / 0.1898 | 105/105 (100.0%) |
| `adult_fy vs adult_fy` | same-character | 153 (3) | 0.7988 / 0.8880 / 1.0000 | 0.5977 / 0.7760 / 1.0000 | 0.0000 / 0.1120 / 0.2012 | 153/153 (100.0%) |
| `clan_head vs clan_head` | same-character | 55 (1) | 0.8231 / 0.9420 / 1.0000 | 0.6462 / 0.8840 / 1.0000 | 0.0000 / 0.0580 / 0.1769 | 55/55 (100.0%) |
| `bai_ning_bing vs bai_ning_bing` | same-character | 10 (1) | 0.7315 / 0.7763 / 1.0000 | 0.4629 / 0.5527 / 1.0000 | 0.0000 / 0.2237 / 0.2685 | 4/10 (40.0%) |
| `teen_fy vs adult_fy` | same-person-diff-epoch | 270 (0) | 0.7283 / 0.8488 / 0.9426 | 0.4567 / 0.6975 / 0.8853 | 0.0574 / 0.1512 / 0.2717 | 219/270 (81.1%) |
| `teen_fy vs clan_head` | different-character | 165 (0) | 0.6466 / 0.7145 / 0.7962 | 0.2932 / 0.4289 / 0.5925 | 0.2038 / 0.2855 / 0.3534 | 1/165 (0.6%) |
| `adult_fy vs clan_head` | different-character | 198 (0) | 0.6726 / 0.7552 / 0.8134 | 0.3452 / 0.5104 / 0.6269 | 0.1866 / 0.2448 / 0.3274 | 20/198 (10.1%) |
| `all_fy vs clan_head` | different-character | 363 (0) | 0.6466 / 0.7340 / 0.8134 | 0.2932 / 0.4679 / 0.6269 | 0.1866 / 0.2660 / 0.3534 | 21/363 (5.8%) |
| `teen_fy vs bai_ning_bing` | different-character | 75 (0) | 0.6533 / 0.7484 / 0.8749 | 0.3065 / 0.4968 / 0.7498 | 0.1251 / 0.2516 / 0.3467 | 19/75 (25.3%) |
| `adult_fy vs bai_ning_bing` | different-character | 90 (0) | 0.6675 / 0.7285 / 0.9009 | 0.3350 / 0.4570 / 0.8018 | 0.0991 / 0.2715 / 0.3325 | 34/90 (37.8%) |
| `all_fy vs bai_ning_bing` | different-character | 165 (0) | 0.6533 / 0.7353 / 0.9009 | 0.3065 / 0.4705 / 0.8018 | 0.0991 / 0.2647 / 0.3467 | 53/165 (32.1%) |

### B. Deduplicated Unique-Image Pairs

| comparison | category | n pairs | `ccip_sim` min / med / max | `raw_cosine` min / med / max | `ccip_diff` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|---|
| `teen_fy vs teen_fy` | same-character | 78 | 0.8102 / 0.8954 / 0.9776 | 0.6204 / 0.7908 / 0.9552 | 0.0224 / 0.1046 / 0.1898 | 78/78 (100.0%) |
| `teen_fy vs adult_fy` | same-person-diff-epoch | 195 | 0.7283 / 0.8395 / 0.9426 | 0.4567 / 0.6789 / 0.8853 | 0.0574 / 0.1605 / 0.2717 | 150/195 (76.9%) |
| `teen_fy vs clan_head` | different-character | 130 | 0.6466 / 0.7121 / 0.7962 | 0.2932 / 0.4242 / 0.5925 | 0.2038 / 0.2879 / 0.3534 | 1/130 (0.8%) |
| `adult_fy vs clan_head` | different-character | 150 | 0.6726 / 0.7488 / 0.8134 | 0.3452 / 0.4977 / 0.6269 | 0.1866 / 0.2512 / 0.3274 | 14/150 (9.3%) |
| `all_fy vs clan_head` | different-character | 280 | 0.6466 / 0.7286 / 0.8134 | 0.2932 / 0.4572 / 0.6269 | 0.1866 / 0.2714 / 0.3534 | 15/280 (5.4%) |
| `teen_fy vs bai_ning_bing` | different-character | 52 | 0.6533 / 0.7617 / 0.8749 | 0.3065 / 0.5234 / 0.7498 | 0.1251 / 0.2383 / 0.3467 | 15/52 (28.8%) |
| `adult_fy vs bai_ning_bing` | different-character | 60 | 0.6675 / 0.7614 / 0.9009 | 0.3350 / 0.5229 / 0.8018 | 0.0991 / 0.2386 / 0.3325 | 28/60 (46.7%) |
| `all_fy vs bai_ning_bing` | different-character | 112 | 0.6533 / 0.7617 / 0.9009 | 0.3065 / 0.5234 / 0.8018 | 0.0991 / 0.2383 / 0.3467 | 43/112 (38.4%) |

Excluding `s06_energy_surge_boom` (`s03+s04` only): `teen_fy vs adult(s03+s04)` (`n=180` all) is `0.7283 / 0.8589 / 0.9426`, `adult(s03+s04) vs clan_head` (`n=132`) is `0.6726 / 0.7559 / 0.8079`, and `adult(s03+s04) vs bai_ning_bing` (`n=60`) is `0.6675 / 0.7123 / 0.8636`.

## 3. Owner-Flagged Teen FY Frames (`G06`, `G50`, `G61`)

In `data/diagnostic/Gate_label_form.md`, the owner explicitly flagged `G06` ("face and clothes change every panel"), `G50` ("too realistic, late-teen, face differs every panel"), and `G61` ("as G50"). All three belong to `s14_reborn_window`.

| pair / set | n pairs | `ccip_sim` min / med / max | `raw_cosine` min / med / max | `ccip_diff` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|
| `G06 vs G50` | 1 | 0.9654 | 0.9307 | 0.0346 | 1/1 (SAME) |
| `G06 vs G61` | 1 | 0.9607 | 0.9215 | 0.0393 | 1/1 (SAME) |
| `G50 vs G61` | 1 | 0.9776 | 0.9552 | 0.0224 | 1/1 (SAME) |
| Flagged (`G06,G50,G61`) vs each other | 3 | 0.9607 / 0.9654 / 0.9776 | 0.9215 / 0.9307 / 0.9552 | 0.0224 / 0.0346 / 0.0393 | 3/3 (100.0%) |
| Flagged vs other `teen_fy` (all) | 36 | 0.8102 / 0.9105 / 0.9461 | 0.6204 / 0.8211 / 0.8922 | 0.0539 / 0.0895 / 0.1898 | 36/36 (100.0%) |
| Flagged vs other `teen_fy` (unique PNGs) | 30 | 0.8102 / 0.8976 / 0.9461 | 0.6204 / 0.7952 / 0.8922 | 0.0539 / 0.1024 / 0.1898 | 30/30 (100.0%) |
| `G06` vs other `teen_fy` (all / unique) | 12 / 10 | 0.8312 / 0.9242 (0.9128) / 0.9432 | 0.6624 / 0.8484 (0.8255) / 0.8864 | 0.0568 / 0.0758 (0.0872) / 0.1688 | 12/12 (10/10) |
| `G50` vs other `teen_fy` (all / unique) | 12 / 10 | 0.8158 / 0.9045 (0.8968) / 0.9461 | 0.6316 / 0.8090 (0.7935) / 0.8922 | 0.0539 / 0.0955 (0.1032) / 0.1842 | 12/12 (10/10) |
| `G61` vs other `teen_fy` (all / unique) | 12 / 10 | 0.8102 / 0.8962 (0.8919) / 0.9368 | 0.6204 / 0.7924 (0.7838) / 0.8736 | 0.0632 / 0.1038 (0.1081) / 0.1898 | 12/12 (10/10) |

Running `ContinuityLedger.sequence_continuity` on the 15 `teen_fy` gate frames using the 4 cast references from `data/diagnostic/Continuity_baseline.md` (`fang_yuan/teen`, `fang_yuan/adult`, `gu_yue_bo/default`, `bai_ning_bing/default`) yields `matched=15/15`, `mean_own_sim=0.922977`, `min_own_sim=0.834933`, and `face_changed_count=0/15`: `G06` (`own_sim=0.9432`, margin `+0.1669`), `G50` (`0.9339`, `+0.1296`), and `G61` (`0.9368`, `+0.1539`) all pass cleanly, as do owner-flagged demonic-face frames `G68` (`0.8817`, `+0.0989`) and `G85` (`0.8656`, `+0.0571`).

## 4. Verdict

CCIP is too coarse on this semi-realistic manhua style to catch 'face changes': `teen_fy` vs `teen_fy` overlaps `teen_fy` vs `bai_ning_bing` by `-0.0647` (`0.8102` min vs `0.8749` max; `-0.0907` vs `all_fy vs bnb` `0.9009` max) with a median gap of only `+0.1337` (`0.8954` vs `0.7617` unique) and 28.8%-38.4% cross-character false-SAME rates while scoring owner-flagged `G06/G50/G61` at `0.9607-0.9776` (0/15 `face_changed`); next local judge to try is OpenCV SFace (`face_recognition_sface_2021dec.onnx` via `cv2.FaceRecognizerSF`, Apache-2.0 licence — not yet cached locally; no InsightFace/ArcFace ONNX model is cached locally, and standard InsightFace pre-trained packs are non-commercial research-only).
