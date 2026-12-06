# Owner to-do: blind scoring (do in any order, any sitting)

Rule for all of them: score first, do NOT open the matching `*_key.json` until done.
Tick a box here when finished and tell Claude which one.

Folder for every file below: `data/diagnostic/`

## 0. Pick one face per character (quickest, unlocks consistent faces)
- [ ] Sheets: [Fang Yuan teen](IdentityPool_fang_yuan_teen.png) [Fang Yuan adult](IdentityPool_fang_yuan_adult.png) [Gu Yue Bo](IdentityPool_gu_yue_bo.png) [Bai Ning Bing](IdentityPool_bai_ning_bing.png) [Klein](IdentityPool_klein_zhou_mingrui.png)
- [ ] Form: [IdentityPool_owner_form.md](IdentityPool_owner_form.md): one number (1-12) per character, or "none"
- Unlocks: a consistent face LoRA per character, then a same-face check sheet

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
- Size: 14 sentinel rows x 9 frames = 126 frames (labels `s01-1` .. `s14-9`; the model behind each is hidden).
- Per frame: **P** (right person, right clothes, right action, usable as a webtoon panel) or **F**, then a 1-5 overall look, optional note. Edit the table in the form file directly.
- Progress: s01 has P/F entered; s02-s14 still blank (s01 look 1-5 not yet filled). The form is the live record, this list is only the guide.
- What each row must show (judge against this):

| row | sentinel requirement |
|---|---|
| s01 | angry accusing cultivator confronting Fang Yuan |
| s02 | furious woman shouting at Fang Yuan |
| s03 | blood-soaked torn deep green robes, calm face surrounded by warriors |
| s04 | visibly laughing with mouth open, NOT stoic/neutral |
| s05 | wary or fearful warriors stepping back |
| s06 | blinding surge of energy engulfing Fang Yuan while warriors recoil |
| s07 | middle-aged, graying sideburns, eyes shut, kneeling before tall black case of memorial tablets and copper incense |
| s08 | 10+ elders in loose white ceremonial garments kneeling and kowtowing behind clan head |
| s09 | corridor elder chatting, distinct face from Gu Yue Bo |
| s10 | gifted young boy of the Bai clan in vignette inset |
| s11 | back or three-quarter view overlooking lit village in night rain |
| s12 | extreme close-up of clear dark eyes of a 15-year-old youth reflecting village lights |
| s13 | young soft pale palms outstretched then slowly clenched |
| s14 | 15-year-old boy standing at window in night spring rain, NOT bearded elder, NO floating cicada |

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
