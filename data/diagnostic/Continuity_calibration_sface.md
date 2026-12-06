# SFace Continuity Judge Calibration Against Owner Face Flags and CCIP

Measured CPU-only (`CUDA_VISIBLE_DEVICES=""`, `.venv/bin/python`, OpenCV `5.1.0`) using `cv2.FaceDetectorYN` (`face_detection_yunet_2023mar.onnx`, Apache-2.0, SHA-256 `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`) and `cv2.FaceRecognizerSF` (`face_recognition_sface_2021dec.onnx`, Apache-2.0, SHA-256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`) cached in `~/.cache/echotales/sface/` (untracked, not committed).

Pipeline per frame: `FaceDetectorYN.detect` (top-confidence face `faces[0]`) -> `FaceRecognizerSF.alignCrop` -> `FaceRecognizerSF.feature` -> `FaceRecognizerSF.match(..., cv2.FaceRecognizerSF_FR_COSINE)`. SFace's standard cosine threshold is `>= 0.363` for a SAME verdict. Side-by-side CCIP columns reproduce `data/diagnostic/Continuity_calibration.md` (`ccip_sim >= 0.792243`, equivalently `ccip_diff <= 0.207757` for SAME) on the exact same 90-frame Gate set (`data/diagnostic/Gate_label_key.json`, `data/diagnostic/Gate_label_form.md`).

## 1. YuNet Detection Rate Per Group (Primary Face `faces[0]`)

YuNet is trained on photographic faces, so stylized manhua faces score lower than photos. At OpenCV's default `score_threshold=0.9`, YuNet misses 23/49 gate frames (including all three owner-flagged frames `G06`, `G50`, `G61`). Lowering to the OpenCV Zoo demo threshold `score_threshold=0.6` yields 49/49 (100.0%) detection (minimum detected confidence across all 49 frames is `0.796`), enabling an exact 1:1 pair comparison with CCIP below.

| group | `sid`s included | gate frames | unique PNGs | YuNet det (`0.9` default) | YuNet det (`0.6` demo) | conf range (`0.6`) | missed at `0.9` |
|---|---|---|---|---|---|---|---|
| `teen_fy` (15yo Fang Yuan) | `s12_reborn_eyes_match_cut` (5), `s13_young_palms_fist` (5), `s14_reborn_window` (5) | 15 | 13 | 4/15 (26.7%) [2/13 uniq] | 15/15 (100.0%) | 0.809 - 0.910 | `G01, G03, G06, G32, G35, G46, G50, G61, G68, G85, G90` |
| `adult_fy` (first-life Fang Yuan) | `s03_fy_cliff_calm` (6), `s04_fy_laughing` (6), `s06_energy_surge_boom` (6) | 18 | 15 | 15/18 (83.3%) [12/15 uniq] | 18/18 (100.0%) | 0.841 - 0.926 | `G49, G57, G59` |
| `clan_head` (Gu Yue Bo) | `s07_clan_head_prayer` (6), `s11_clan_head_window` (5) | 11 | 10 | 5/11 (45.5%) [4/10 uniq] | 11/11 (100.0%) | 0.796 - 0.912 | `G04, G08, G24, G48, G72, G76` |
| `bai_ning_bing` (Vol 1 male prodigy) | `s10_bai_ning_bing_inset` (5) | 5 | 4 | 2/5 (40.0%) [2/4 uniq] | 5/5 (100.0%) | 0.891 - 0.941 | `G43, G66, G80` |

Duplicate-file pairs inside groups (verified by SHA-256): `G21=G52` and `G30=G45` (`teen_fy`), `G17=G28`, `G63=G81`, and `G36=G86` (`adult_fy`), `G33=G84` (`clan_head`), `G66=G80` (`bai_ning_bing`).

## 2. Pairwise SFace Cosine vs CCIP Side-by-Side (YuNet `score_threshold=0.6`)

### A. All Gate-Frame Pairs (excluding self-pairs)

| comparison | category | n pairs (dup) | SFace `cos` min / med / max | SFace SAME (`>= 0.363`) | CCIP `sim` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|---|
| `teen_fy vs teen_fy` | same-character | 105 (2) | 0.0608 / 0.4099 / 1.0000 | 69/105 (65.7%) | 0.8102 / 0.8972 / 1.0000 | 105/105 (100.0%) |
| `adult_fy vs adult_fy` | same-character | 153 (3) | -0.0022 / 0.3103 / 1.0000 | 52/153 (34.0%) | 0.7988 / 0.8880 / 1.0000 | 153/153 (100.0%) |
| `clan_head vs clan_head` | same-character | 55 (1) | 0.0267 / 0.2788 / 1.0000 | 11/55 (20.0%) | 0.8231 / 0.9420 / 1.0000 | 55/55 (100.0%) |
| `bai_ning_bing vs bai_ning_bing` | same-character | 10 (1) | 0.1288 / 0.3094 / 1.0000 | 4/10 (40.0%) | 0.7315 / 0.7763 / 1.0000 | 4/10 (40.0%) |
| `teen_fy vs adult_fy` | same-person-diff-epoch | 270 (0) | -0.1100 / 0.3146 / 0.7164 | 106/270 (39.3%) | 0.7283 / 0.8488 / 0.9426 | 219/270 (81.1%) |
| `teen_fy vs clan_head` | different-character | 165 (0) | -0.0396 / 0.1852 / 0.5242 | 4/165 (2.4%) | 0.6466 / 0.7145 / 0.7962 | 1/165 (0.6%) |
| `adult_fy vs clan_head` | different-character | 198 (0) | -0.0209 / 0.2251 / 0.4550 | 18/198 (9.1%) | 0.6726 / 0.7552 / 0.8134 | 20/198 (10.1%) |
| `all_fy vs clan_head` | different-character | 363 (0) | -0.0396 / 0.2034 / 0.5242 | 22/363 (6.1%) | 0.6466 / 0.7340 / 0.8134 | 21/363 (5.8%) |
| `teen_fy vs bai_ning_bing` | different-character | 75 (0) | -0.0684 / 0.3122 / 0.4733 | 20/75 (26.7%) | 0.6533 / 0.7484 / 0.8749 | 19/75 (25.3%) |
| `adult_fy vs bai_ning_bing` | different-character | 90 (0) | -0.0741 / 0.2660 / 0.5230 | 19/90 (21.1%) | 0.6675 / 0.7285 / 0.9009 | 34/90 (37.8%) |
| `all_fy vs bai_ning_bing` | different-character | 165 (0) | -0.0741 / 0.2776 / 0.5230 | 39/165 (23.6%) | 0.6533 / 0.7353 / 0.9009 | 53/165 (32.1%) |

### B. Deduplicated Unique-Image Pairs

| comparison | category | n pairs | SFace `cos` min / med / max | SFace SAME (`>= 0.363`) | CCIP `sim` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|---|
| `teen_fy vs teen_fy` | same-character | 78 | 0.0608 / 0.3984 / 0.8014 | 50/78 (64.1%) | 0.8102 / 0.8954 / 0.9776 | 78/78 (100.0%) |
| `teen_fy vs adult_fy` | same-person-diff-epoch | 195 | -0.1100 / 0.2915 / 0.7164 | 68/195 (34.9%) | 0.7283 / 0.8395 / 0.9426 | 150/195 (76.9%) |
| `teen_fy vs clan_head` | different-character | 130 | -0.0396 / 0.2003 / 0.5242 | 4/130 (3.1%) | 0.6466 / 0.7121 / 0.7962 | 1/130 (0.8%) |
| `adult_fy vs clan_head` | different-character | 150 | -0.0209 / 0.2333 / 0.4550 | 15/150 (10.0%) | 0.6726 / 0.7488 / 0.8134 | 14/150 (9.3%) |
| `all_fy vs clan_head` | different-character | 280 | -0.0396 / 0.2221 / 0.5242 | 19/280 (6.8%) | 0.6466 / 0.7286 / 0.8134 | 15/280 (5.4%) |
| `teen_fy vs bai_ning_bing` | different-character | 52 | -0.0684 / 0.2836 / 0.4733 | 11/52 (21.2%) | 0.6533 / 0.7617 / 0.8749 | 15/52 (28.8%) |
| `adult_fy vs bai_ning_bing` | different-character | 60 | -0.0741 / 0.2552 / 0.5230 | 11/60 (18.3%) | 0.6675 / 0.7614 / 0.9009 | 28/60 (46.7%) |
| `all_fy vs bai_ning_bing` | different-character | 112 | -0.0741 / 0.2595 / 0.5230 | 22/112 (19.6%) | 0.6533 / 0.7617 / 0.9009 | 43/112 (38.4%) |

## 3. Owner-Flagged Teen FY Frames (`G06`, `G50`, `G61`)

In `data/diagnostic/Gate_label_form.md`, the owner explicitly flagged `G06` ("face and clothes change every panel"), `G50` ("too realistic, late-teen, face differs every panel"), and `G61` ("as G50"). All three belong to `s14_reborn_window` and are missed by YuNet at `score_threshold=0.9`, so SFace scores below use `score_threshold=0.6`.

| pair / set | n pairs | SFace `cos` min / med / max | SFace SAME (`>= 0.363`) | CCIP `sim` min / med / max | CCIP SAME (`diff <= 0.2078`) |
|---|---|---|---|---|---|
| `G06 vs G50` | 1 | 0.6418 | 1/1 (SAME) | 0.9654 | 1/1 (SAME) |
| `G06 vs G61` | 1 | 0.5228 | 1/1 (SAME) | 0.9607 | 1/1 (SAME) |
| `G50 vs G61` | 1 | 0.6316 | 1/1 (SAME) | 0.9776 | 1/1 (SAME) |
| Flagged (`G06,G50,G61`) vs each other | 3 | 0.5228 / 0.6316 / 0.6418 | 3/3 (100.0%) | 0.9607 / 0.9654 / 0.9776 | 3/3 (100.0%) |
| Flagged vs other `teen_fy` (all) | 36 | 0.1416 / 0.4049 / 0.7538 | 25/36 (69.4%) | 0.8102 / 0.9105 / 0.9461 | 36/36 (100.0%) |
| Flagged vs other `teen_fy` (unique PNGs) | 30 | 0.1416 / 0.4049 / 0.7538 | 20/30 (66.7%) | 0.8102 / 0.8976 / 0.9461 | 30/30 (100.0%) |
| `G06` vs other `teen_fy` (all / unique) | 12 / 10 | 0.2094 / 0.3507 / 0.5176 | 6/12 (5/10) | 0.8312 / 0.9242 (0.9128) / 0.9432 | 12/12 (10/10) |
| `G50` vs other `teen_fy` (all / unique) | 12 / 10 | 0.1416 / 0.4198 / 0.6106 | 10/12 (8/10) | 0.8158 / 0.9045 (0.8968) / 0.9461 | 12/12 (10/10) |
| `G61` vs other `teen_fy` (all / unique) | 12 / 10 | 0.1480 / 0.4364 / 0.7538 | 9/12 (7/10) | 0.8102 / 0.8962 (0.8919) / 0.9368 | 12/12 (10/10) |

## 4. Verdict

Neither judge works on this semi-realistic manhua style: SFace does NOT separate same vs different characters better than CCIP (`teen_fy vs teen_fy` unique vs `teen_fy vs bai_ning_bing` unique: SFace median gap `+0.1148` [`0.3984` vs `0.2836`] and overlap `-0.4125` [`0.0608` min vs `0.4733` max, `-0.4622` vs `all_fy vs bnb` `0.5230`], worse than CCIP's median gap `+0.1337` [`0.8954` vs `0.7617`] and overlap `-0.0647` [`0.8102` vs `0.8749`, `-0.0907` vs `all_fy vs bnb` `0.9009`]), while SFace also suffers severe same-character false-DIFFERENT collapse (`35.9%` miss on `teen_fy` unique, `66.0%` on `adult_fy` all, `80.0%` on `clan_head` all) alongside `19.6%-21.2%` FY-vs-BNB false-SAME and YuNet missing `73.3%` of `teen_fy` at default `0.9`. SFace also does NOT score owner-flagged `G06/G50/G61` as different from each other (`0.5228-0.6418`, `3/3` SAME) or from other `teen_fy` frames (unique median `0.4049`, `20/30` SAME, above the `teen_fy` group median `0.3984`).
