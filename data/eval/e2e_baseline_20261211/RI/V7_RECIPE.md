# V7 whole-chapter recipe (RI ch1-3, 2026-12-11)

## What `v73_setting-pose-v7` actually was

- `v73` = `scripts/ceiling/run_v3_sentinels.py --scene-state --world-setting-json data/scratch/ceiling/world_setting_ri.json --v7-sheet ...`.
  It renders **14 hand-written sentinel specs** (`world_director.build_v3_sentinels`: one prompt per sentinel, `WORLD_STYLE_LEAD`,
  `WORLD_CHARACTER_SPECS`, per-sentinel seeds) with the V7 fixes A-G (SceneState enums from `scene_state.infer_scene_states`,
  staging/setting CLIP gates, near-duplicate re-roll) and the anchor face detailer from `data/scratch/ceiling/cast_v2/picks.json`.
- It consumes **no storyboard**. The storyboard only fed v68 (`pages --storyboard --draw --sentinels`, 82 panels, 17 matched).
  So no V7 run over every panel of a chapter exists, and `run_v3_sentinels.py` cannot take one without new prompt-writing code
  (its prompts are hand-authored per sentinel).
- `auto_panel_engine.py` is the only code in the same lineage that takes an arbitrary scene: SceneBreakdown -> world bible ->
  LLM panel plan -> `compile_autonomous_prompt` -> Z-Image + ControlNet location lock -> anchor face detailer -> VLM QA retries.
  `ECHOTALES_REPLAN=1` switches on its V5-V6 layers (style lock to `WORLD_STYLE_LEAD` for RI, staging spec, body state,
  crowd variety, action pose). It does **not** contain the V7-only pieces (SceneState enums, setting gate, duplicate re-roll,
  `world_setting_ri.json` style lead). That is the gap between this run and `v73`; nothing was added to close it.

## Recipe used (existing code, no tuning)

1. DB: `data/scratch/e2e_baseline_20261211/reverend-insanity.db` (fresh extraction, read-only here).
2. Storyboard (lettering only): packaged director,
   `echotales --db <db> storyboard --novel reverend-insanity --chapters N --model qwen3:8b --data-root data/scratch/e2e_baseline_20261211/sb`.
   Why fresh, not `data/novels/RI/storyboard/chN.json`: those were made 2026-12-01 against the old DB and the repo copies must
   not be overwritten; the harness does not read the storyboard for drawing, so it supplies only text, shapes and layers.
3. Window breakdowns (the harness input): `python -m scripts.maintenance.chapter_breakdowns --db <db> --novel reverend-insanity --chapter N --out .../v7/chN/bd`
   (ministral-3:8b, 12-block windows, as for the existing `lotm_ch01_full` job).
4. Render: `ECHOTALES_REPLAN=1 python -m scripts.ceiling.run_autonomous_suite --chapter N --breakdowns-dir .../bd --db <db> --max-panels 5 --out .../suite`
   (ministral-3:8b planner, Z-Image Turbo, picks from `data/scratch/ceiling/cast_v2/picks.json` via the suite's RI spec-key map,
   minicpm-v QA with up to 2 retries). Each GPU step ran under `scripts/eval/run_monitor.py`, `ollama stop` after each LLM step.
5. Lettering: `python -m scripts.ceiling.chapter_pages` maps every storyboard panel onto the harness panel whose beat covers its
   first source block (each letter exactly once; text-only cards keep their slot), copies images to
   `data/novels/RI/panels/chN/vK_v7-fullchapter-20261211/<panel_id>.png`; then
   `echotales pages --storyboard <derived.json> --images <that dir> --export png,pdf,cbz --out data/novels/RI/pages/chN/vK_v7-fullchapter-20261211`.

## Code changes

- `scripts/ceiling/run_autonomous_suite.py`: `--chapter/--breakdowns-dir/--db/--max-panels` run one whole RI chapter; panel records also carry
  `scene_id` and `beat_index`. Default (built-in jobs) unchanged. Test: `scripts/ceiling/test_chapter_window_job.py`.
- `scripts/ceiling/chapter_pages.py` (new) + `test_chapter_pages.py`.

## Page export (owner request 2026-12-12: same panels both ways, comic first)

`chapter_pages` also writes `panel_plan.jsonl` (schema 1, blocks of each chapter partitioned over the harness panels by beat range) into the
panel folder, so the packaged route pages them: `echotales --db <db> pages --novel reverend-insanity --chapters N --format comic|webtoon --export png,pdf,cbz --suffix v7-<fmt>-20261211`
(lettering from the chapter spans, as the e2e baseline pages). The storyboard-grammar webtoon (`pages --storyboard derived_storyboard.json --images <panel dir>`, lettering from the storyboard,
needs `<out>/chN_storyboard/` to exist first, a pre-existing quirk without `--draw`) is a third export of the same panels. Slot kind in the plan is inferred from faces drawn (0 establishing, >=3 crowd, else scene).
