# LotM ch1 panel version index

Render-output tracking only (see data/novels/RI/panels/ch1/VERSIONS.md for the format). Output is gitignored.

## v1
The first real LotM render: 40 panels, drawn in the xianxia style (long hair, hanfu, East Asian screens) because every
style lookup fell back to Reverend Insanity's. Its original manifest was overwritten by a Studio test render on
2026-10-18 and rebuilt from prompt_cache_v1.json as v1/manifest.reconstructed.jsonl (negative prompts not recoverable).
Verdict: wrong genre for this book.

## v2_genre-victorian-10panel-noobai
2026-10-18. First render under the genre profiles (persona/genre.py, Victorian gothic): `--max-panels 10` (10 scenes) made
33 images in 22 minutes on an RTX 4060 Laptop, gemma2:9b director at num_ctx 4096 then NoobAI XL, on a scratch copy of
the database. Verdict from a viewer's point of view: the style is right (tailored coats, cravats, gloves and a revolver,
arched windows, a brown-haired grey-eyed protagonist) and consistent across the panels looked at; not reviewed panel by
panel; one panel carries a stray signature-like artefact.

## v3, v4, v5: abandoned (1 to 2 images each)
2026-10-18. Test slices stopped on purpose, each built on a prompt or locale bug found by the one before: v3 rendered blocks
8 to 40 only (lost who was in the scene: silhouettes) and still carried "a moonlit moor" from "wood" in "wooden"; v4 and v5
put a panelled study on every panel because a scene's only place hit was "temples" (a body part). Kept only as a record.

## v6_bedroom-slice-final2
2026-10-18. Blocks 0 to 40, 2 scenes, after the setting fixes (render review of v2, commits b22fc1a to 97ab2a5): the
setting and key objects rank above mood, no duplicate quality tags, the director no longer copies "day, bright_sunlight",
it is shown the whole scene's place and hour, and a scene with no place cue inherits the chapter's. Verdict from a
viewer's point of view: one consistent wood-panelled bedroom with lamps, a bed, a desk, a notebook and a revolver on the
desk across the panels; the same black coat and ruffled jabot. NOT fixed: hair shade and face shape still vary from panel
to panel (every panel is prompt-only, no reference conditioning), and there is no blood or head wound (that text is
after block 40). Not a full chapter.

## Loose files in ch1/
The p0*.png files, manifest.jsonl and cache_index.json directly under ch1/ are from a Studio stub render on 2026-10-18,
before Studio renders got their own version directory. They are placeholders, not a render.

## v_r2_lotm-no-red-figure (2026-11-20) - scratch render, not in this folder
Panel-quality round 2, `data/scratch/panel_quality/out_r2_lotm/` (blocks 0-40, 16 panels). Block 24 no longer draws a red-glowing extra person (a misspelt name in a one-person cast is now that person). Same desk, lamp, pipes and costume in all 16 panels. Not yet right: 6 of 16 panels show a bright daylight window although the text says night.

## v71_image-staging (2026-12-08, copied from `sentinels_v5_lotm`)
4-panel LotM Ch1 staging check (`l01`, `l04`, `l05`, `l07`) with hand-written donghua style lead. Verdict: staging gate passed, but hand-written prompt injected steampunk gear/candle props not grounded in Ch1 text.

## v72_world-facts-v6 (2026-12-08)
All 7 LotM Ch1 sentinels (`l01`-`l07`) rendered with induced `world_setting` style lead, period light sources, tech-level negatives, and fake gear props stripped (`data/diagnostic/LotM_V6_sheet.png`). Verdict: staging gate `6/7` (`l01`-`l06` PASS; `l07_mirror_temple_wound` failed solo `persons==1` because the mirror reflection counted as a 2nd person/face).

## v73_setting-pose-v7 (2026-12-09)
All 7 LotM Ch1 sentinels (`l01`-`l07`) rendered with V7 fixes A-G (`world_setting_lotm_v7.json` confirmed `early_industrial_steam`, CLIP setting gate + duplicate re-roll; `data/diagnostic/LotM_V7_sheet.png`, `28.1 s/shot`, peak `5.33 GB`). Verdict vs V6: staging `7/7` and setting `7/7` (`l07_mirror_temple_wound` fixed, `6/7 -> 7/7`).
