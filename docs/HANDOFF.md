# EchoTales — Handoff (Active State Only)

**Archived history:** [`docs/archive/HANDOFF_HISTORY.md`](archive/HANDOFF_HISTORY.md) | **Plan of record:** [`docs/design/v68_plan.md`](design/v68_plan.md)

## Focus & Frozen Tracks
- **Active focus:** EchoTales v68 Stage A -> B -> C -> D -> E -> F -> G (one stage per gate & owner sign-off, A/B against `v66_phase1`).
- **Benchmark / generalization:** Reverend Insanity ch1 -> RI ch2 & LotM ch1.
- **Paper track:** `docs/paper/journal/main.tex` passes `journal_numbers.py --check` (`0` missing numbers) with `overleaf_upload.zip` / `supplementary.tex` (`2d2d329`); pending only target journal choice + upload, then frozen.
- **Frozen until Stage A-G visual + motion MVP ships:** `packages/ecrdt`, RunPod workers, `comic fetch`.

## Active Stage — Stage A (Baseline Restoration & Evaluation Harness)
- **A1 baseline flags (`config.py`, all OFF by default):**
  - `storyboard_forward_cast_completion = False` (`director.py`, `critic.py`, `validators.py`, `qa_audits.py` -> marks unknown dialogue/crowd casts `unresolved:*` instead of falling back to `last_lead_by_seg` / `seg.present_cast[0]`).
  - `storyboard_ledger_attire_injection = False` (`qa_audits.py`).
  - `storyboard_location_hint_keywords = False` (`director.py`).
  - `render_use_untrusted_loras = False` (`commands.py`, `storyboard_art.py`).
- **A2 sentinels:** `data/gold/sentinels/ri_ch1.yaml` (14 sentinels + card checks) and `data/gold/sentinels/lotm_ch1.yaml` (7 sentinels).
- **A3 image evaluator:** `packages/pipeline/src/echotales/pipeline/eval/sentinel_eval.py` (`echotales sentinel-eval`) + `detect_face_boxes` (`face_eval.py`) + `"panels"` rects in `layout.json` (`storyboard_render.py`) + `--sentinels` partial render mode (`echotales pages`).
- **Gate A:** `v68_baseline` RI ch1 storyboard built with `qwen3:8b` (`82` panels, `7` scenes); rendering sentinel panels and building `data/eval/v68_baseline/sentinel_sheet.png` for owner sign-off.
- **Note for Stage C2 (owner clarification):** Necessary story/mechanic explanations (e.g. what the Spring Autumn Cicada does) must remain as `EXPOSITION_NEEDED` captions or visual insets, while drawable visual prose (e.g. robes, blood) becomes visual direction without captions.

## Next Action
1. Complete Gate A sentinel render & `echotales sentinel-eval` -> present `sentinel_sheet.png` and Stage A report for owner review.
2. Only after explicit owner sign-off on Gate A: start Stage B (identity binding: `source_line_id`, vocative/speaker fix, cast resolution without guessing, isolated appearance/age evidence, owner cast sheet).

## Autonomous panel engine and product surface (2026-12-04)
- **World-state grounding (`scripts/ceiling/world_state.py`, `auto_panel_engine.py`):** facts are extracted block by block; a panel sees only facts up to its beat. Verified on LotM ch1 (m9): the invented top hat is gone; 71 facts, quotes verbatim.
- **Measured defects still open after m9** (independent opus judge, fidelity 1-5/10 per panel): dragon-embroidered robes in 7 of 8 panels, invented child and soldier in panel 6, identity drift across panels 1/3/5/8, brass revolver extracted but never drawn.
  - Root cause of the robes: the world bible LLM guessed "embroidered dragon robe", and block 72 is a narrator proverb about dragons. Fixes: `ground_phrase` (attire must appear in the text), `is_aside` (proverb/fable blocks are dropped from facts and the bible), planner rule to keep key objects in view and lock costume. Re-render m11/m12 pending review.
- **Product surface:** plain-text ingest (`echotales ingest --text`, `.txt` upload), `/make` wizard, plain-language nav with an Advanced group, ZIP export (`GET /api/projects/<id>/export`), and opt-in S3-compatible sharing (`share.py`; off unless `ECHOTALES_SHARE_*` is set, rights tick-box required, mock-tested only, boto3 optional and never exercised against a real bucket).
- **Not verified:** wizard steps 2-4 against a live backend; no real S3 upload; the m11/m12 outputs.

## Whole-chapter autonomous run, LotM ch1 (2026-12-04)

`lotm_ch01_full` (6 breakdown windows from `scripts/maintenance/chapter_breakdowns.py`, 5 panels each, 30 panels) in `scripts/ceiling/run_autonomous_suite.py`. Independent judge (Opus) scores: m12 4.5, m13 6.0; m14 and m15 judged by eye only (m15 best so far, not re-scored).

Root causes found and fixed, each a generic bug, not a LotM rule:
- `forbidden_tropes` ("modern medical tech, digital surveillance") was appended to every positive prompt: a CRT monitor in 22/30 panels (m12). Removed from prompts.
- Whole-chapter prose went to every window's planner: each window replanned the opening. Now `_window_prose` + an "already drawn" caption list.
- World bible read only the first 2400 characters; now samples start/middle/end.
- `ground_phrase` matched colour words ("crimson velvet coat"); now head noun must be in the prose. Attire keeps garment items only (an "iron pot" was in 20 panels).
- `world_prop_replacements` is grounded in the prose and loses words the style lead already says (an unmentioned "crimson veil" put red cloth on heads in m14).

Open: QA does not gate (prop-check FAIL panels are kept, no redraw); red glowing eyes/red hair in a few close-ups; one shirtless panel; no chapter-level identity lock or shared room/moon-position list; ORV not re-run with these fixes. Outputs: `data/scratch/ceiling/auto_suite_m12..m15/`.
