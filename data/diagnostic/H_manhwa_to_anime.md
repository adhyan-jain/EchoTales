# Part H: manhwa to anime on Pepper&Carrot ep1-2 (diagnostic)

Source art: **Pepper&Carrot, by David Revoy (www.peppercarrot.com), CC BY 4.0**
(https://creativecommons.org/licenses/by/4.0/). The 8 story pages of episodes 1-2 were cropped, edited (text removed,
outpainted, animated) and voiced here; all of that is adaptation of his work and is credited to him. Images, audio and
the 36 s clip stay local (`data/scratch/diagnostic/H*`, `data/diagnostic/H_clip.mp4`, never committed); only this note,
`H_run_log.jsonl`, `H_contact.jpg` (132 KB, frames from the clip) and the scripts are committed.

Hardware: RTX 4060 8 GB, 16 GB RAM, one GPU job at a time. No ollama, no cloud, no CPU offload. Code:
`scripts/diagnostic/part_h.py`, `part_h_lib.py` (10 unit tests, ruff clean). Raw numbers: `H_run_log.jsonl`.

## Result in one line

A 36.1 s clip (12 shots, 7 voiced lines, -16.3 LUFS) was produced end to end in about 15 minutes of compute (918 s
summed, about 25 s of compute per second of video), peak 6.44 GiB VRAM. It is a **narrated motion comic, not anime**:
7 of 12 shots are a plain push-in, there is no lip sync, no music, no sfx.

## Per-step table

Times are wall seconds; VRAM is nvidia-smi peak above the idle baseline unless noted.

| # | Step | Time | Peak VRAM | Success (n/N) | What failed | Viewer verdict (eyeball, mine) | Cheapest acceptable path |
|---|------|------|-----------|---------------|-------------|-------------------------------|--------------------------|
| 1 | Panel detect + OCR (prep, commit 4fd6ef16; crop 4.1 s) | 4.1 s crop | CPU | 21 panels, 36 balloons found on 8 pages. Panel count not checked against a hand count, so no denominator | not measured | Crops used as given | Already CPU-only and seconds |
| 2 | Text/balloon removal, LaMa big-lama (51M) | 14.4 s | 3.03 GiB (torch 1.49) | 32 boxes on 17 panels; 13/17 panels OCR-clean on re-OCR; 8 boxes masked as balloons, 24 as SFX boxes | 4/17 panels keep residual OCR text; 3 balloons on the bright window blurred the window; "Happy?!" left an empty balloon; the author watermark was removed too (credit is kept here) | Clean on flat backgrounds, visibly smeared where a balloon sat on glow | Keep LaMa (already cheap). The 8x balloon cap was tuned on these same 21 panels, so expect worse on new art |
| 3 | Anime face detect + CCIP identity clustering | 14.0 s | CPU (onnxruntime) | **Detection 16/42 visible faces (38%)**: Pepper 9/9, background witch 1/1, cats 6/32. Clustering at the repo threshold 0.178: purity 13/16, pair agreement 93/120, Pepper split into 3 clusters | Cats are mostly missed by the detector. CCIP is not threshold-separable on this art: same-identity distances 0.066-0.28 (39 pairs), different-identity 0.101-0.372 (81 pairs), so they overlap. At 0.10 purity is 16/16 but 13 clusters (Pepper in 7); at 0.25 Pepper is one cluster but purity falls to 12/16 | Identity assignment cannot be automated here | One hand-labelled reference crop per character and nearest-reference matching. Not run |
| 4 | Outpaint to 16:9 (Z-Image Q4_K_M inpaint) | 312.1 s (26 s/shot) | 5.91 GiB (torch 5.19) | 12/12 produced and plausible to me | h06 (61% new area): visible brightness seam and vertical banding at the sides; h08 (45%): soft, low-detail side panels; h07 keeps its torn paper edge; h04 ghosting is in the source art. New area per shot 7%-61% (h07 7%, h01 14%, h05 14%, h09 and h10 16%, h03 17%, h02 20%, h04 22%, h12 22%, h11 45%, h08 45%, h06 61%) | Fine up to about 25% new area; artifacts only on the two largest extensions (45%+) | Proposal, not measured: blur-pad or cover-crop when new area is under about 10%, outpaint only above. I did not compare against the blur-pad baseline side by side |
| 5 | Layer split (isnetis alpha, Depth-Anything-V2-Small, Z-Image clean plates; reuses part_f) | 409.0 s total (isnet 17.7 s CPU, plates 345.8 s) | 5.90 GiB | **5/12 usable** (all 5 are Pepper shots, alpha 3-13% of frame); 12/12 plates have 0 faces left | 5 shots (h05, h08, h09, h11, h12; cats, objects, light rays) got alpha 0, so the segmenter finds no character; h07 and h10 got alpha 92% and 96% (whole room) and fail the 60% cap | Layer split only works on a human figure in this art | Run isnet first (18 s) and inpaint plates only for shots with usable alpha: 7 of 12 plates (about 200 s of the 346 s) were wasted |
| 6a | Motion tier 1 (parallax, tier 0 fallback) | 78.2 s synth for 36.1 s video (layered 4.1-6.9 s per video s; fallback 0.23 s per video s) | 0.1 GiB over base (CPU render + NVENC) | 5/12 layered parallax; 7/12 fell back to the tier 0 push-in | Fallback shots are a plain zoom. Face stability on the 5 layered Pepper shots: CCIP mean 0.95-0.99 (min 0.945), faces detected 5/5 samples each. Flicker warp error 0.0015-0.0028 layered | Reads as a camera move, not animation | Tier 0 everywhere costs 0.23 s per video s; parallax only pays on a human figure |
| 6b | Motion tier 3, LTX-Video 2B (h03 only) | 42.9 s wall for 2.04 s (21 s per video s) | 6.44 GiB (worker 6.65) | 1/1 | Identity drift: CCIP mean 0.927 (min 0.923) vs 0.979 (min 0.970) for tier 1 on the same shot. Clip is 2.04 s, shot is 3.0 s, so the last 0.96 s is a frozen frame | A bright light column is the only real animation in the clip; face similarity is the only identity check I made on it | At most 1 hero per roughly 12 shots. Wan 2.2: **NOT RUN** (download math, same as F) |
| 7 | Voices, Chatterbox (repo engine, default conditioning) | load 20.4 s + synth 10.0 s for 8.64 s audio (RTF 1.16); ASR 10.7 s | 3.30 GiB (torch 3.09) | 7/7 lines synthesised; f0 measured 7/7. Pepper WER (whisper-base.en) 2/18 words | The 2 errors are interjections (whisper heard "Hmm" for "mmm" and "Huh" for "ha"). Carrot's "Glup, glup, glup" was transcribed "Blah, blah, blah" (non-words, excluded from WER). Carrot f0 75.2 Hz on that line is probably an octave error. I have not listened to the audio, so this row is metrics only | Not judged by ear | Keep Chatterbox default voice; the Carrot voice is the same voice pitch-shifted +5 semitones by DSP. No real voice is cloned |
| 8 | Mix and encode (NVENC) | 2.1 s | not sampled (ffmpeg + NVENC) | 1/1 clip: 36.13 s video, 36.10 s audio, 10.7 MB | Raw dialogue normalised to -16 LUFS clipped (peak 1.42); an alimiter fixed it: decoded -16.29 LUFS, peak 0.96. Earlier peak-scaling gave -19.3 LUFS and was replaced | Voices only, no music or sfx; lines start 0.35 s after each cut by construction, not lip-synced | Same |

Pepper f0 per line (median Hz, pyin): 153.6, 126.2, 109.2, 224.2, 262.8.

## Shot map (12 shots)

h01-h06 are the Pepper kitchen and flight panels (episode 1), h07-h12 the potion-cat panels (episode 2). Dialogue is the
OCR text of the balloon: "...and the last touch." (h01), "...mmm probably not strong enough." (h02), "ha... perfect."
(h03, tier 3), "NO! Don't even think about it." (h04), "Happy?!" (h06). Episode 2 has no dialogue; Carrot's two lines
(h08 "Glup, glup, glup.", h10 "Mmm.") are the panels' own lettering voiced as a stand-in, not transcribed speech.

## Honest caveats

- Face counts by eye (42 visible, 16 detected) and the identity labels are mine, one person, no second rater.
- The balloon-growth cap (8x) was tuned on the same 21 panels it is scored on.
- "Happy?!" was read by eye (OCR returned "ichddoh").
- Whisper-base.en WER on 18 words is a small sample; one word is 5.6 points.
- Outpaint and motion verdicts are from contact sheets and a few frames, not a full watch-through; I have no audio playback, so nothing about how the voices sound.
- The H run log has two LTX lines because the reused F driver logs its own `f tier3 ltx` label.

## NOT RUN

- Wan 2.2 image-to-video (download size, as in F); a second LTX hero shot; the F blink variant (it tore faces in F).
- Side-by-side outpaint vs blur-pad baseline; hand-reference identity matching; any lip sync, music or sfx.
- No ollama, no cloud, nothing touched in `data/scratch/diagnostic/tts_env`.

## Cheapest acceptable path (proposal, assembled from the rows above, not run as one)

Crop panels + OCR (CPU) -> LaMa text removal (14 s) -> outpaint only shots needing more than about 10% new area
(26 s each) -> isnet first, plates and parallax only where a human alpha exists (else Ken-Burns) -> LTX on at most one
hero shot (43 s) -> Chatterbox default voice (about 1.2 s per second of speech) -> NVENC mix. Skip CCIP clustering
until reference crops exist, because it is the one step that did not work.
