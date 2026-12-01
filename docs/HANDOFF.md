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
