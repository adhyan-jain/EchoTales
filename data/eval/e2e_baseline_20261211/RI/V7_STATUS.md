# V7 whole-chapter status (RI)

Recipe: `V7_RECIPE.md`. Per-step logs, monitor samples and summaries: `ch<N>_v7/`.

| ch | status | panels | wall (storyboard + breakdowns + render) | peak VRAM (device) | panel dir | pages |
|---|---|---|---|---|---|---|
| 1 | done 2026-12-12 | 40 (8 windows) | 604 + 804 + 5736 s | 7863 MiB | `data/novels/RI/panels/ch1/v75_v7-fullchapter-20261211` | comic `data/novels/RI/pages/ch1/v4_v7-comic-20261211/` (11 pages, png/pdf/cbz); webtoon `v5_v7-webtoon-20261211/` (4 strips, png/pdf/cbz); storyboard-grammar webtoon `v6_v7-webtoon-storyboard-20261211/ch1_storyboard/` (38 slices, pdf, cbz) |
| 2 | done 2026-12-12 | 24 (5 windows) | 371 + 482 + 3166 s | 7637 MiB | `data/novels/RI/panels/ch2/v2_v7-fullchapter-20261211` | comic `data/novels/RI/pages/ch2/v2_v7-comic-20261211/` (7 pages, png/pdf/cbz); webtoon `v3_v7-webtoon-20261211/` (3 strips); storyboard-grammar webtoon `v4_v7-webtoon-storyboard-20261211/ch2_storyboard/` (24 slices) |
| 3 | queued | | | | | |

ch2 final QA flags: extra_faces 8 of 24, forbidden prop 0, setting 1, collage 0, border 0, baked text 0.
ch1 final QA flags (minicpm-v / detector, after up to 2 retries): extra_faces 22 of 40, forbidden prop 5, setting 2, collage 0, border 0, baked text 0.
Render RAM floor: 2179 MB available (below the 3000 MB launch threshold during the run, which was met at launch).
Comparison sheets: `data/scratch/e2e_baseline_20261211/compare/`.
