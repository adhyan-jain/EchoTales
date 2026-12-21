# Finish line: owner annotation (Wave 0)

Nothing in the finish-line plan is scored until these owner labels exist (owner rule, 2026-12-21). Silver from Claude or ChatGPT is never the judge.

## 1. Studio review (RI ch1 first, then LotM ch1, ORV ch1)
1. Open http://127.0.0.1:8791 (start it with `python3 scripts/review/annotation_studio/server.py --port 8791` if it is not running). Pick the novel at the top.
2. Turn blind mode off, open the **AI review** tab, keep **View: Manga-first queue**.
3. The queue order is ch1-3: appearance claims, then characters, then speaker lines, then the rest. Keys: `a` approve, `c` correct, `r` reject, `u` uncertain, `j`/`k` next/previous.
4. Minimum to unblock the work, per novel's ch1:
   - each character, and which body they have in each scene (e.g. Fang Yuan old body vs 15-year-old body);
   - appearance claims per body (hair, age, build, attire);
   - the speaker of every spoken line;
   - scene setting and time (place, indoor/outdoor, day/night, period clothes). If no candidate covers a scene, add a claim yourself.

Sets in the queue: `owner_gpt62` (ChatGPT gpt-6.2 drafts), `reader_silver` (Claude drafts), `base` (older drafts). All are `machine_candidate` until you approve or correct.

## 2. Panel labels (12 panels + 6 sequences of the current RI ch1)
- Images: `RI_ch1_frozen_panels.png` (the 12 panels); the sequences are listed in `RI_ch1_freeze.json` (panel images under the v2 run in `data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning/novels/RI/adaptations/ch1/v2/images/`, file = panel number).
- Fill `RI_ch1_owner_panel_labels.csv`: for each row write `y` / `n` in identity_ok, setting_ok, era_ok, staging_ok, text_ok, speaker_ok, plus notes.
- These labels give the baseline score and check whether Claude's visual judgement agrees with you. Claude's judgement is only used where it agrees.

`RI_ch1_freeze.json` holds hashes of the frozen board, manifest, PDFs, panels and the ChatGPT ch1 reference pages. Selection was structural, not a defect judgement.
