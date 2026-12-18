# Image pipeline merge plan (R6, 2026-12-12; execution update 2026-12-14)

## Current execution status and precedence

The owner's final completion brief supersedes conflicting steps below. The
historical port/delete list is not a current authorization to delete reusable
planning or rendering infrastructure.

Implemented in the working tree: `commands.py::cmd_adapt` calls
`adaptation.py::adapt_board`, which uses `render/engine.py` for Z-Image/Klein,
existing workers, scoped designs, spatial planning, batch feedback replay and
page exports. The core/pipeline stub suite passes 4,140 tests. Real synthetic
runtime checks and their limits are recorded in `docs/HANDOFF.md`.

Consolidation is incomplete: `commands.py::cmd_render` and the
`pages --storyboard` implementation still use older paths, including
`pages/storyboard_art.py` and `pages/storyboard_render.py`. Their existence and
passing tests are not proof of equivalent behavior or approval to switch them.

Before retiring these entry points, preserve their input/output and regeneration
contracts with adapters to the canonical storyboard/generation contract; verify
stored asset/version compatibility; compare full chapters through the canonical
path; then retire only modules with no required callers or unique functionality.
In particular, reuse `storyboard/blocking_3d.py` and `staging_layout.py` where
appropriate instead of following the blanket deletion proposed below. Preserve
regeneration/editing APIs and historical experiment reproducibility.

Do not enable rejected or unvalidated flags unconditionally. Current negative
evidence includes ControlNet framing risk, whole-scene reference pose carryover,
and Granite's failed multi-person count sentinel. None is resolved merely by
moving code into a production package. Independent release ballots remain absent.

## Problem
Three image paths exist. **P1** is packaged `render` (`pipeline/render/`, 16.2k loc, `panels.py` + `compiler.py`). **P2** is `storyboard` plus `pages --draw zimage` (`storyboard/` 5.3k, `pages/storyboard_art.py`, `storyboard_render.py`). **P3** is `scripts/ceiling/` (17.5k loc, `auto_panel_engine.py` V3-V7), imported by no package. The owner called P1 output "trash" next to P3 V7 / v3 world + anchor (spot-check 2026-12-06, 2026-12-07). The measured V7 result is staging 11/14, setting 12/14 (`data/novels/RI/panels/ch1/VERSIONS.md`, v73). Users run P1; the proof lives in P3. Goal: one packaged path built from the P3 pieces, with P1 and P2 drawing code retired.

## What moves (P3 piece, target module under `pipeline/render/`, what it replaces)

| P3 piece | New module | Replaces |
|---|---|---|
| `WORLD_STYLE_LEAD` induced per novel (`world_style.py`, `style_lock.py`), style anchor first, tech negatives | `render/world_style.py` | P1 `compiler.py` style sections, `persona/genre.py` art-style table, P2 `storyboard_style.py` |
| Anchor portrait, face detailer, cast picks (`build_anchor_portrait_prompt`, `anchor_blend=0.48`, `ccip_utils`, `auto_select`) | `render/anchor.py` | P1 `face.py`, `scene_refs.py`, identity-lock path (D61 single locked identity) |
| ControlNet hall geometry + kneeling/rear-view pose layouts (`staging_layout.py`, `render_controlnet_batch`) | `render/layout_controlnet.py` | P1 `sdxl_control.py`, `staging.py`, P2 `storyboard/blocking_3d.py`; reuses `workers_zimage.py` `ECHOTALES_ZIMAGE_CONTROLNET` |
| Staging gate and setting gate (`staging_image_gate.py`, `setting_gate.py`, CLIP zero-shot, near-duplicate re-roll) | `render/image_gate.py` | P1 `vision_pass.py` candidate scoring, P2 `storyboard/qa_audits.py` image checks |
| V7 fixes A-G (location clause kept, trimmed lead, `pre_industrial` tech induction, kneeling layout, faceless-background rule, setting gate, dedupe re-roll) | folded into the modules above, `render/engine.py` | P1 `panels.py` prompt assembly |
| Outfit ledger + `prop_ledger.strip_hidden` | `render/outfit_ledger.py` | P2 `storyboard_ledger_attire_injection` flag and its QA path |
| `scene_state`, `world_state`, `world_director` (planner) | `render/engine.py` planning step | P1 `director.py`, `direction.py`, P2 `storyboard/director.py` |

Kept as is: `pages/composer.py`, `lettering.py`, `placement.py`, `export.py` (layout and speech balloons are not the failure), `render/captions.py`, `compose.py`, `video/`, `compositor/`.

## Order of steps
1. **Freeze the baseline.** Re-render the 14 RI sentinels with P3 (V7) and P1 (v74 e2e baseline) and store the scorecard under `data/eval/rnd2/`. Every later step is compared against this.
2. **Port pure-function pieces with no GPU** (world_style, style_lock, outfit ledger, staging_spec, prop_ledger, gate geometry). Move `scripts/ceiling/test_*` with them. No behaviour change in P1 yet.
3. **Port the render engine seam**: `render_t2i_batch` and `render_controlnet_batch` become thin wrappers over `workers_zimage.py` so there is one Z-Image worker, not two.
4. **Port `engine.py`** and make it the body of `render` behind `--engine ceiling` (off by default). Run on RI ch1 and LotM, compare to step 1 scorecard.
5. **Flip the default** to the new engine once it equals V7 on staging and setting and shows no P&P regression. Turn the `ECHOTALES_REPLAN` family on unconditionally and delete the six flags.
6. **Retire P2 drawing**: `pages --draw zimage` calls the engine; delete `pages/storyboard_art.py`, `storyboard_render.py`, `storyboard_style.py`, `storyboard/blocking_3d.py`, and the three `storyboard_*` Settings flags.
7. **Retire P1 duplicates** (`compiler.py`, `scene_refs.py`, `face.py`, `sdxl_control.py`, `staging.py`, `vision_pass.py` candidate scoring, `render_prompt_compiler`, `render_storyboard`). Keep `regen.py` redraw API, rewired to the engine.
8. Re-run `docs-sync`, update `VERSIONS.md` with a named version suffix.

## Tests needed
- Move and keep `scripts/ceiling/test_*.py` (19 files) as `packages/pipeline/tests/`, incl. `test_v7_fixes.py` (A, B, D, E) and `test_replan_wiring.py`.
- New: import-direction test (core still imports nothing from pipeline), `test_no_api_clients.py` stays green, CLIP 77-token survival test on the new prompt (CLAUDE.md rule), stub-engine end-to-end `render` test with `--image-engine stub`, regen API contract test, a "no imports from `scripts/`" test in packages.
- Golden check: staging and setting scorecard on the 14 sentinels, accept only if >= V7 (11/14, 12/14).
- Genre check on at least two novels (RI and LotM, or P&P) per the multi-genre rule; the engine must read the world vocabulary from the novel.

## Risk
- **High: scoring regression after merge.** P3 was tuned by hand on RI and LotM; the induced lead is untested on the third genre. Mitigation: steps 1 and 4 gate on the scorecard.
- **Medium: dependencies.** P3 uses CCIP, CLIP zero-shot and `ccip_utils` face detection; 8 GB VRAM means one model at a time. Keep the existing GPU guard and `local-low` defaults (D70).
- **Medium: stored panel records.** Webview, regen and `panel_plan.jsonl` read P1 row shapes (`prompt_sections`). Keep a compatibility writer until step 7.
- **Low: layout code** is untouched.
- **Process:** a render is in flight on this machine; steps 4-5 need the GPU free, and steps 2-3 can run on CPU in stub mode.
