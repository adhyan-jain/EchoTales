# EchoTales — Handoff (Active State Only)

**Archived history**: [`docs/archive/HANDOFF_HISTORY.md`](archive/HANDOFF_HISTORY.md) | **Master plan**: `manhwa_master_plan_v3.md`

## Focus & Frozen Tracks
- **Active focus**: Visual adaptation quality -> character-locked RI Ch 1–2 & LotM Ch 1 -> RI Ch 1 voiced 2.5D motion comic.
- **Submit & freeze paper**: `docs/paper/journal/main.tex` passes `journal_numbers.py --check` (`0` missing numbers) with real author emails (`adhyan.jain2024@...`) and updated `overleaf_upload.zip` / `supplementary.tex` (`2d2d329`); pending only target journal choice + final tag + Overleaf/portal upload, then freeze new paper work.
- **Frozen until visual + motion MVP ships**: `packages/ecrdt`, RunPod workers, `comic fetch`.

## Measured Baseline vs `v66_phase1` (`v65_baseline_metrics.json` -> `v66_phase1_metrics.json`)
- Panels: `50` (`39 -> 38` slices)
- `empty_cast` (char/dialogue): `10 (3 char) -> 0`
- `over_filled_vs_present_cast`: `3 -> 0`
- `voids_ge_300px`: `2 (433 px, 320 px) -> 0`
- `mid_panel_cuts`: `1 -> 1` (at `slice_017 -> slice_018`, SFX `BOOM!` tip above panel boundary; `7` intermediate sliver cuts eliminated)
- `bubbles_over_25w`: `6 -> 0`
- `ch1.pdf` (compressed): `7.92 MB` (`data/novels/RI/panels/ch1/v66_phase1/ch1_storyboard/ch1.pdf`)
- `panels_with_ref_plumbed`: `35` | `panels_conditioned`: `0` (honest; awaits Phase 3 LoRA)

## Current Milestone & Next Action
1. **Step -1**: Merged branch & worktree cleaned, history archived, paper TeX compiles cleanly (`overleaf_upload.zip` rebuilt).
2. **Phase 0 & Phase 1**: **Done** -> `data/novels/RI/panels/ch1/v66_phase1/` ready for owner sign-off (layout, text, style, 15yo youth proportions; faces still drift until Phase 3).
3. **Phase 2 (Next after sign-off)**: General cross-chapter Speaker/Gender/Affect pre-pass & Scene Prop/State Ledger (`Spring Autumn Cicada` post-rebirth visibility + fixed wound sides), removing all Ch 1 hardcodes from `critic.py`, then Phase 3 licence-checked CLIP + CCIP benchmark & body-epoch LoRAs.
