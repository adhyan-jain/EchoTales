# Owner to-do: blind scoring (do in any order, any sitting)

Rule for all of them: score first, do NOT open the matching `*_key.json` until done.
Tick a box here when finished and tell Claude which one.

Folder for every file below: `data/diagnostic/`

## 1. Gate hand labels (biggest blocker, about 90 frames)
- [ ] Open sheets: [page_01](Gate_label_sheets/page_01.png) [page_02](Gate_label_sheets/page_02.png) [page_03](Gate_label_sheets/page_03.png) [page_04](Gate_label_sheets/page_04.png) [page_05](Gate_label_sheets/page_05.png) [page_06](Gate_label_sheets/page_06.png) [page_07](Gate_label_sheets/page_07.png) [page_08](Gate_label_sheets/page_08.png) [page_09](Gate_label_sheets/page_09.png) [page_10](Gate_label_sheets/page_10.png)
- [ ] Fill form: [Gate_label_form.md](Gate_label_form.md) (OK / NOT OK for identity, people count, costume colour; G01-G90)
- Do not open: `Gate_label_key.json`
- Can be done a page at a time; the form can be partly filled.
- Unlocks: Step 2c / Step 3 (gate false-reject calibration)

## 2. Image-model bake-off
- [ ] Sheet: [Bakeoff_blind_sheet.png](Bakeoff_blind_sheet.png)
- [ ] Form: [Bakeoff_owner_score_sheet.md](Bakeoff_owner_score_sheet.md)
- Do not open: `Bakeoff_blind_key.json`
- Unlocks: final image-model choice (currently provisional: arm D, two-stage)

## 3. Sequence flow (consecutive panels)
- [ ] Sheet: [Seq_blind_sheet.png](Seq_blind_sheet.png)
- [ ] Form: [Seq_owner_score_sheet.md](Seq_owner_score_sheet.md)
- Do not open: `Seq_blind_key.json`
- Unlocks: whether colour match / ledger are adopted (Step 4)

## 4. Audio listening (about 15 min)
- [ ] File: [G6_blind_listening.md](G6_blind_listening.md)
- Do not open: `G6_blind_key.json`
- Unlocks: audio engine/narrator choice

## 5. Decisions (one line each, reply to Claude)
- [ ] K1 genre profiles: try the candidate-quote step (recommended), or you write the 7 profiles by hand?
- [ ] Delete `data/scratch/diagnostic/wan/` (8 GB Wan weights; Wan not adopted)?
- [ ] Allow agy to run commands headless (needs an allow-rule in its settings), or keep routing to Sonnet?
- [ ] A modern/urban text for the K3 genre gap (optional)
- [ ] IndexTTS licence decision; whether to approve qwen3.5:9b above the 8B ceiling (both optional)

## Where things stand
Plan: [docs/design/master_plan.md](../../docs/design/master_plan.md). Live state: top of [docs/HANDOFF.md](../../docs/HANDOFF.md) (Resume block).
