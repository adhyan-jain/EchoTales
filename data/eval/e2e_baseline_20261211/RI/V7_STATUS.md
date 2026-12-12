# V7 whole-chapter status (RI)

Recipe: `V7_RECIPE.md`. Per-step logs, monitor samples and summaries: `ch<N>_v7/`.

| ch | status | panels | wall (storyboard + breakdowns + render) | peak VRAM (device) | panel dir | pages |
|---|---|---|---|---|---|---|
| 1 | done 2026-12-12 | 40 (8 windows) | 604 + 804 + 5736 s | 7863 MiB | `data/novels/RI/panels/ch1/v75_v7-fullchapter-20261211` | comic `data/novels/RI/pages/ch1/v4_v7-comic-20261211/` (11 pages, png/pdf/cbz); webtoon `v5_v7-webtoon-20261211/` (4 strips, png/pdf/cbz); storyboard-grammar webtoon `v6_v7-webtoon-storyboard-20261211/ch1_storyboard/` (38 slices, pdf, cbz) |
| 2 | done 2026-12-12 | 24 (5 windows) | 371 + 482 + 3166 s | 7637 MiB | `data/novels/RI/panels/ch2/v2_v7-fullchapter-20261211` | comic `data/novels/RI/pages/ch2/v2_v7-comic-20261211/` (7 pages, png/pdf/cbz); webtoon `v3_v7-webtoon-20261211/` (3 strips); storyboard-grammar webtoon `v4_v7-webtoon-storyboard-20261211/ch2_storyboard/` (24 slices) |
| 3 | done 2026-12-12 | 25 (5 windows) | 395 + 583 + 3788 s | 7863 MiB | `data/novels/RI/panels/ch3/v2_v7-fullchapter-20261211` | comic `data/novels/RI/pages/ch3/v2_v7-comic-20261211/` (7 pages, png/pdf/cbz); webtoon `v3_v7-webtoon-20261211/` (2 strips); storyboard-grammar webtoon `v4_v7-webtoon-storyboard-20261211/ch3_storyboard/` (23 slices) |

ch3 final QA flags: extra_faces 19 of 25, forbidden prop 2, setting 4, collage 0, border 0, baked text 0.
ch2 final QA flags: extra_faces 8 of 24, forbidden prop 0, setting 1, collage 0, border 0, baked text 0.
ch1 final QA flags (minicpm-v / detector, after up to 2 retries): extra_faces 22 of 40, forbidden prop 5, setting 2, collage 0, border 0, baked text 0.
Render RAM floor: 2179 MB available (below the 3000 MB launch threshold during the run, which was met at launch).
Comparison sheets: `data/scratch/e2e_baseline_20261211/compare/`.

Known harness limits seen in the inputs (not changed): the generated window breakdowns name the protagonist `fang_yuan` with epoch `present`/`default`, so the suite's RI spec-key map gives every such panel the 15-year-old anchor (`fy_body2`); the adult body anchor is only used when the breakdown names epoch `body1_adult` (the hand-gold ch1 scenes). RAM available fell to 1192-3516 MB during steps (floor set at launch only).
