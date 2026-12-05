# F motion ladder (Part F): layered keyframes and four motion tiers

8 shots (4 RI s3 reborn-boy keyframes at 768x896, 4 LotM ch1 keyframes at 1024x576), 3 s at 24 fps (72 frames) per shot per tier, so every per-second figure is total / 3.0 s (tier 3: 49 frames = 2.04 s). 0/0 = FAIL. Raw numbers: `F_tiers_results.json`, `F_layers_meta.json`, `F_ltx_record.json`, `F_run_log.jsonl`. Contact sheet (rows = shots; columns keyframe | alpha | clean plate | tier 0 | tier 1 | tier 2 | tier 3 where run; frame 71): `F_motion_sheet.jpg`. Videos (not committed): `F_scene3_motion.mp4` (11.04 s), `F_lotm_motion.mp4` (11.04 s), mixed tiers, NVENC h264.

Judge: me alone, from stills pulled out of the clips plus the metrics. I did NOT watch the videos play, I was not blind to the tier, no VLM. Anything about timing feel (smoothness, shimmer in motion) is therefore inferred from the flicker numbers, not seen.

## 1. Layers (8 shots)
Recipe: alpha = skytnt anime-seg isnetis on CPU (1.5 s per image, 11.7 s for 8) keeping only connected pieces that touch the YOLO face box; depth = Depth-Anything-V2-Small (real, see caveat 1); foreground = nearest 20% depth band outside the character (kept when it is 1.5-30% of the frame); clean plate = Z-Image-Turbo Q4_K_M inpaint (frozen transformer, 9 steps, guidance 0, strength 0.98, mask = character + foreground, scene-only prompt "an empty room, nobody present"), original pixels pasted back outside the mask. GPU: 8 plates 331.7 s total (about 21-23 s each), peak 5.41 GiB allocated / 6.07 GiB reserved.

| layer check | result | denominator |
|---|---|---|
| alpha has the face inside it | 8/8 | 8 shots |
| alpha eyeball: clean silhouette | 5/8 (ri_a, ri_b, ri_c, lotm_c, lotm_d) | 8 |
| alpha leaks (furniture or a soft blob taken as character) | 3/8: lotm_a (69% of frame, the bed), lotm_b (bed and pot), ri_d (soft blob at the lower right) | 8 |
| fine hair strands inside alpha | 0/4 RI (strands clipped to a blob edge; shows as a thin dark halo) | 4 RI shots |
| clean plate: YOLO face count 0 | 8/8 | 8 |
| clean plate: isnet residual-character area 0.0% | 8/8 | 8 |
| clean plate eyeball: no ghost person | 7/8 (lotm_d keeps a dark person-shaped shadow behind the desk) | 8 |
| inpaint left untouched area alone (PSNR outside mask, vs keyframe, before the paste-back) | 30.9-38.7 dB, mean 34.7 | 8 |
| foreground band found (1.5-30% of frame) | 8/8, 6-16% of frame | 8 |
| foreground band is a real near plane (eyeball) | not judged per layer; fringe seen at the band edge in 3/8 shots (lotm_d pink at the books, ri_c blue sliver, lotm_c red edge on the figure) | 8 |
| measured depth order bg > character > foreground (nearer = smaller z) | 1/8 (lotm_d); in 7/8 the "foreground" band is farther than the person (window frame behind him), so I draw layers in measured z order, not in a fixed order | 8 |

Plates are NOT the keyframe minus the person: where the person stood the inpaint invents room (an open shutter, a roof, a lattice) in all 8, so the first frame of tier 1/2 differs from the keyframe wherever the person moves off it. The plates were never shown to an owner as stills.

Layer models and params: isnetis.onnx (176 MB, onnxruntime CPU, 1024 letterbox), Depth-Anything-V2-Small-hf (extract_depth_map), Z-Image-Turbo Q4_K_M (diffusers `ZImageInpaintPipeline`), seeds 21000 + 37 i. Layer z from median depth: far 2.0, near 0.6 (`layer_z`), measured range 0.86-1.88.

## 2. The ladder (8 shots per tier unless noted)
| tier | what it is | time per video second (median, range) | peak VRAM | CCIP vs keyframe (mean, min; faces found / sampled) | global lum delta | warp error | pixel lum delta |
|---|---|---|---|---|---|---|---|
| 0 | Ken-Burns: 10% push-in about the face plus 3% drift, ease in-out, one rigid image | 0.24 s (0.21-0.27) | 0.07 GiB over idle (NVENC only) | 0.9970, 0.9871; 40/40 | 0.00025 | 0.00366 | 0.00625 |
| 1 | same camera, layers at measured z, 2x supersampled; falls back to tier 0 when alpha covers > 60% of frame (lotm_a) | 3.0 s (0.23-8.4; 7/8 shots actually layered) | 0.15 GiB (CPU render) | 0.9944, 0.9871; 40/40 | 0.00023 | 0.00326 | 0.00524 |
| 2 | tier 1 + embers or rain particles (compositor `render_particle_frame`), light flicker on the brightest 1% of the plate, breathing (0.8% chest scale, 18/min), eye-band blink, one decaying camera shake (lotm_c) | 8.8 s (0.22-15.1; 7/8 layered) | 0.15 GiB | 0.9821, 0.9321; 40/40 | 0.00027 | 0.00417 | 0.00668 |
| 2 without blink (RI only) | tier 2 minus the blink | 11.4 s (10.5-12.8) | 0.07 GiB | 0.9954, 0.9927; 20/20 | 0.00028 | 0.0048 | 0.00726 |
| 3 | LTX-Video 2B 0.9.8 distilled image-to-video, 49 frames, ri_a 640x736, lotm_c 768x448, 8 steps, via `ltx_worker.py` | 13.3 s (both clips, one process; includes T5 encode 14.7 s and transformer load 13.0 s once for 2 clips) | 6.75 GB torch peak (worker), 6.56 GiB over idle by nvidia-smi | 0.9564, 0.9234; 10/10 | 0.00043 | 0.00478 | 0.01017 |

Reading the metrics (the definitions are pinned in `part_f_lib.py` tests):
- Global luminance delta is exposure flicker. All tiers sit at 2-4 x 10^-4 of full scale, which is under one grey level per frame; tier 3 is about 1.7x tier 0. None of the tiers has measured exposure flicker.
- Warp error is the motion-compensated residual (Farneback). Tiers 0-2 are within 0.003-0.005, with tier 1 lowest (parallax moves layers rigidly, so flow explains it) and tier 2 about 28% above tier 1 (particles and the blink are not flow-explainable). Tier 3 is 0.0048 on 2 clips: no more shimmer than tier 2 by this metric, which says nothing about morphing, because a smooth morph has low residual.
- CCIP drift is the real cost of tier 2 and 3. Blink costs tier 2 up to 0.04 on a sampled frame (min 0.956 RI, 0.932 LotM); dropping the blink restores RI to 0.9954, min 0.9927 (4 shots, 20/20 faces). Tier 3 drifts to 0.947 (ri_a) and 0.965 (lotm_c) mean, min 0.923.
- 5 sampled frames per clip (first, last, 3 evenly spaced) is a small sample; a drift between samples could be missed.

## 3. What a viewer would see (from stills)
| tier | verdict | owner-visible artifacts found |
|---|---|---|
| 0 | Acceptable and free, but flat. It is a slow push-in on a still; nothing moves inside the frame. | none seen; the move is a 10% push-in plus about 23 px of drift over 3 s on the 768 wide frames |
| 1 | The cheapest tier that reads as depth: the person pulls away from the room as the camera pushes. Acceptable on 5/8 alpha-clean shots, not acceptable on lotm_b (bed and pot taken as character: the whole bed slides) so tier 0 is the right choice for lotm_a and lotm_b. | thin dark hair halo (4/4 RI); blue or red edge fringe in 3/8; the plate invents a different room behind the person (8/8, shows as the person slides off); lotm_c char z 1.88 is nearly bg z 1.86, so it barely separates |
| 2 | Not acceptable as built. Particles and light flicker read as life and are worth keeping; the blink does not. | blink: a rectangular smear band across the eyes and a hard seam on the cheek in 4/4 RI blink frames (frame 26); embers drift across a face once (lotm_d); breathing (0.8% scale) is not distinguishable in stills, so it is unverified |
| 2 without blink | Acceptable for RI (CCIP 0.9954), particles and flicker only. Cost is 11 s per video second of CPU, about 45x tier 0, mostly the compositor's particle renderer at 2x | the painted rain in the keyframes already carries most of the weather, so the added rain particles are hard to see in stills |
| 3 | A real camera move and body motion that tiers 0-2 cannot do, at the price of identity and prop stability. Hero-shot only. | ri_a: the head turns to profile and the camera pulls back, face drifts (CCIP 0.923 at worst); lotm_c: the figure shrinks as the camera pulls back, the revolver changes shape, the face redraws (0.953 at worst); 2.04 s only, clips are not loopable |

## 4. Tier 3 as asked: Wan 2.2 TI2V-5B is NOT RUN
Measured evidence, not a guess: the Q4_K_M GGUF (3.43 GB) + VAE (1.41 GB) + umt5 GGUF (3.47 GB) are about 8.3 GB; the link measured 200-250 KB/s while another agent was also downloading, so about 9-11 hours; none of it was cached (`~/.cache/huggingface/hub` has no Wan entry) and the diffusers ComfyUI-style GGUF path was never exercised in this repo. Substituted the repo's own cached video model (LTX-Video 2B 0.9.8 distilled, EVOLUTION 4.146) through its existing worker. It is a different model, weaker than Wan 2.2 on motion; the numbers above are LTX numbers, and they say nothing about what Wan would do on identity or on quality.

How LTX was run: `.venv-video` does not exist (`ls` fails), so the worker ran under the main `.venv` (torch 2.6, diffusers 0.39, transformers 5.15) with `PYTHONPATH=data/scratch/diagnostic/F/pylib` (imageio 2.38 + imageio-ffmpeg) and `IMAGEIO_FFMPEG_EXE=/usr/bin/ffmpeg`. It worked first time: 54.4 s wall for 2 clips including a cold prompt-embedding encode, result file ok, 49/49 frames each. Both clips are 2.04 s, concatenated as-is.

## 5. Cheapest acceptable tier mix
Rule from the table: tier 1 where the alpha is clean (RI all 4 plus lotm_c, lotm_d), tier 0 where it is not (lotm_a, lotm_b), tier 2 without blink only where a shot has weather or light worth selling (RI rain, candle), tier 3 for at most one hero shot per scene.
- Mixed videos as assembled: RI s3 = ri_a t3, ri_b t2 (no blink), ri_c t1, ri_d t2 (no blink); LotM = lotm_a t0, lotm_b t1, lotm_c t3, lotm_d t1. Note lotm_b went in at tier 1 although its alpha leaks the bed (I judged this after assembling; by the table above it should be tier 0). I did not re-assemble.
- Cost of that mix for the 11.04 s scenes: about 90 s of CPU render plus 55 s of one GPU job for the two tier 3 clips, versus under 5 s for tier 0 everywhere. A scene of about 10 shots at this mix is therefore minutes, not hours, on this laptop.
- If only one tier is allowed: tier 1 with the 60% alpha rule and tier 0 fallback. It is 12x tier 0's cost (3 s vs 0.24 s per video second), has no measured flicker, drifts identity by 0.003, and is the only tier whose still frames I would defend as a depth effect.

## 6. Caveats
1. First `layers` run silently used a Canny edge map as "depth" (the Depth-Anything weights were not cached and `extract_depth_map` falls back without error). It was caught from depth medians of 0.0, the weights were downloaded, `cmd_layers` now refuses to run without them, and all numbers above are from the rerun. The first run's rows are still in `F_run_log.jsonl` (gpu step "f layers inpaint plates", 293.1 s).
2. n = 1 seed per shot per tier, 8 shots, one reader, not blind, stills not playback. Per-tier differences of 0.003 in CCIP or 0.0005 in warp error are inside what a second seed or a different frame sample could move.
3. Tier 1/2 CPU times were measured while another process was also running on the machine in places (ri_a tier 1 took 6.7 s once and 8.4 s once), so read the time column as +-30%.
4. Tier 0-2 VRAM is "nvidia-smi memory.used minus idle", sampled every 0.25 s; it catches NVENC session memory only, since the renderer is CPU. Tier 3 VRAM is torch peak inside the worker plus an nvidia-smi sample.
5. The blink, breathing and light-flicker parameters were set once and not tuned; the blink failure is of this implementation (eye band at 33-55% of the YOLO face box, vertical squash), not of the idea. A learned face-landmark warp was not tried.
6. Plate prompts are my text per scene (in `part_f.py` `SHOTS`), not engine output.
