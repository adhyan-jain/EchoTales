# I manga pages: 2 pages from the RI s1 keyframes

Script `scripts/diagnostic/manga_pages.py` (tests `test_manga_pages.py`, 18 passing, ruff clean). Run `python -m scripts.diagnostic.manga_pages build` then `sheet`. Page PNGs (1100x1600) are in `data/diagnostic/I_manga/` and are not committed; the committed copy is `I_manga_sheet.png` (both pages side by side, 227 KB).

## What was built
- Page 1: 5 panels (G01, G02, G03, G04, G05 from the grammar arm of the E test). Page 2: 6 panels (G06, G08, G09, G10, G11, G12). Right-to-left reading order, top row first, exact integer gutters (`page_layout`, tested for no overlap and in-page bounds).
- Cover-crop of each 768x960 or 1024x768 keyframe to its panel with a per-panel focus point, then the existing `to_manga_bw` (45 degree dot screen, solid blacks), called not edited, on the image already at panel size. Panel borders and all lettering are drawn after the screen so no dot overlaps text.
- Lettering: gold lines from `ri_ch01_s1.json`, each cut to at most 9 words plus an ellipsis (short excerpts only, never a full paragraph). Speech tails point at the YOLO face when the detector hits and stop one sixth of the panel short of it; a bubble whose tail would cross another bubble drops its tail.

## Time per page (CPU, one process, `build_stats.json`)
| page | panels | total | screentone | bubbles |
|---|---|---|---|---|
| 1 | 5 | 0.98 s | 0.30 s | 3 |
| 2 | 6 | 0.87 s | 0.15 s | 6 |
Layout, crop, tone and lettering are not the cost of a manga page; the cost is generating the keyframes (about 25 s per image plus 20 s detailer, see E notes, so about 4 to 5 minutes of GPU per page of 6 panels).

## What works
- Once the levels are lifted the pages read as manga: ink contours, dot tones in the midtones, solid black hair and robes, clean white bubbles. Page 2 (single anchored faces, close and medium) is the best result; the face stays recognisable through the screen.
- Layout engine: 4, 5 and 6 panel templates, right-to-left, no overlap, tested.
- By eye, no bubble covers a face in the last build (first build: 3 of 9 lettered panels had one over the speaker's face).

## What fails or is a limit
1. Raw `to_manga_bw` on these keyframes is bad. The first build turned most of every panel into a black slab: the keyframes are dark (median luminance 0.16 over the 11 anchored grammar frames) and `bwlook.BLACK_POINT` is 0.20, so most of the dark robe, hair and background pixels went to solid ink (share not measured). I added `lift_levels` (autocontrast plus gamma 0.55) and `emphasise_lines` (edge darkening) in my script before calling `to_manga_bw`. This is a finding for the real pipeline: the B/W look is tuned for bright colour webtoon frames and needs a levels step for dark scenes; I did not touch `bwlook.py`.
2. Speaker attribution is by line, not by pixel. Tails only land on a real speaker when the detector finds a face AND the lettered line belongs to that face. Page 1 panel 3 letters an accuser line ("Demon, 300 years ago...") over the hero's face close-up, so the tail points at the wrong person; panel 1 and 2 (back-view silhouettes, no detectable face) have no tail at all. Page 2 panel 3 (crowd voices) has no tails. A reader sees bubbles without clear owners in 5 of 9.
3. Screentone moire: at this size the 45 degree screen shows beating where it meets fine hatching or the hair edges (visible on the page 2 faces as a speckled texture). Not tested at print resolution or after downscale to a phone width; the contact sheet at 520 px wide shows the dots as grey, which is the intended look but hides the problem.
4. Panels are rectangles only; no bleed, no slanted gutters, no speed lines, no sound effects, no per-panel size by importance beyond the template weights.
5. The panel content is the E grammar frames, which were chosen for the shot test, not for page storytelling: page 1 has no hero establishing frame before the accusers, and the energy-burst frame (G11) is the one that failed the E judge (no engulfing light), so page 2 panel 5 is a weak climax.
6. Lettering is single-font all-caps, same bubble shape for all, no emphasis (bold, burst bubble for the shouted "!!"). Thought bubbles use the small-circles trail but no page here uses one.
7. Judged by me alone from the PNGs; no reader test, no comparison to a real manga page.
