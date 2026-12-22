# EchoTales — Handoff (Active State Only)

**Resuming after a context reset? Read [`status/WORKING_STATE.md`](status/WORKING_STATE.md) first:** current goal, latest owner
feedback, open decisions and the next step on one screen.

## Owner style lead (2026-12-21)

The approved per-novel style lead is stored with HUMAN provenance and version history. Use
`echotales --db <db> bible style --novel <id> --set "<lead>" --approved-by <name>`
(or `--file`, `--show`, `--clear`). Adaptation uses the lead before any world-profile
inference and includes its hash in resume and pixel identities. This addresses the observed
RI induction returning abstractions and an unrelated monochrome claim; only stubbed tests
have verified the new path, not a real render.

## Focus & Frozen Tracks
- **Active focus (2026-12-12):** close the measured gap to the ChatGPT baseline on comic pages (see "Pick up here - 2026-12-12"). Master Plan Part A (Steps 0-9) is paused at Step 2c / Step 3 behind it.
- **Benchmark / generalization:** Reverend Insanity ch1 -> LotM ch1, K3 dev/held-out.
- **Paper track:** `docs/paper/journal/main.tex` passes `journal_numbers.py --check` (`0` missing numbers) with `overleaf_upload.zip` / `supplementary.tex` (`2d2d329`); pending only target journal choice + upload, then frozen.
- **Frozen until Part A-C ship:** `packages/ecrdt`, RunPod workers (removed in D71), `comic fetch`.

## Pick up here

### Owner verdict on v15 and the cast-first fix (2026-12-22)

- Verdict on 13 partial v15 panels: no consistency, poor detail, a cartoonish crowd, and a clan head and elders who
  look like beggars and do not match their later descriptions. Distinct faces alone were not enough. v15 itself stopped
  at 13 images when another program took the GPU.
- Cause in `render/performer_slots.py`: the casting table asked for hooked and flat noses, bald crowns and cloth
  headwraps, and nothing carried faction, veteran status or gear.
- Fixed: plain dignified faces; fighting gear only where the scene's narration names fighters and the group's own name
  does not say otherwise; separate faction colours only where it names several factions. Gear and colours are casting
  choices, not story facts.
- Drawn from the pipeline's own prompts, without face anchors (p001-p003, p036, p042, p045; peak 7,291 MiB): the siege
  reads as armed factions and two veterans stay recognisable over three panels. The elders no longer look poor.
- Still open: elders' robes are plain and some lose the white dress; the world clause still puts "silk and linen robes,
  jade hair crowns" on every crowd; the named elders and their later descriptions do not reach ch1 (office tables are
  empty); the clan head and elders have no fixed reference faces. No full chapter render until the owner accepts the cast.
- `270c3bb6`: a reviewed clothing fact now holds from its first block when the scene itself discloses it later. Another
  scene stays blocked, and so do withheld panels.

### Pick up here - 2026-12-21 (finish line; supersedes the focus lines above)
- **Regression:** the 2026-12-18 RI ch1 chapter (klein, preview, stub style line, 0/64 face references) is far worse than the 2026-12-02 v3 sentinels (`v69_v3-world-anchor`). The 12-12 frontier comparison never included v69, so the drop went unmeasured. New rule: a run becomes current only after it beats v69 on the same beats side by side. Full account and ticket table: `docs/CLAUDE_CODEX_HANDOFF.md` "Status 2026-12-21".
- **Committed 2026-12-21:** tickets 02, 03, 04, 05, 07, 08, 10/11, 12, 15 (v3 lead restored, Z-Image high default). Silver for RI/LotM/ORV is in the Studio; the owner annotates before any metric runs.
- **Next:** face-detailer parity with v3 (Astra plan), 6-beat Z-Image pilot vs v69, then tickets 06, 09, 13, 14.

### RESUME HERE - end of 2026-12-13 session (read this first; written because usage was ending)

**Goal (owner, 2026-12-13, D87):** reach ChatGPT's character design and image direction locally (8 GB, no offload); text fidelity is a separate guardrail. Plan: `docs/research/NEXT_GOALS_2026-12-13.md` (M0 measure, B1 design bible, B2 renderer decision, B3 page-first director, B4 acting/mood, B5 genre presets). Queue Q0/Q8 parked, Q5 dropped. Owner rules to keep: Codex implementation on `gpt-6.1-terra` only (planning `gpt-6.2-sol`; the `gpt-6.3-astra` medium use on 2026-12-13 was a one-off exception); Codex stalls on multi-step tasks, so give it ONE job per fresh task and say "you must edit files"; never feed Codex novel text or real data paths; commit and push each commit yourself, no Claude trailer; identity references (faces, anchors, LoRAs) must match the character, never reuse RI faces for other genres.

**Committed and working (all pushed):** Q1 lettering condense (default off; LotM ch1 23 to 26 slices, ch2 and ch3 no change), Q3 `--epoch-traits` (default off, chapter-position only), Q4 invented-fact scorer, Q6 continuity detector, Q1b page miner and CV panel counter, `scripts/eval/blind_pairs.py` (both-orders sheets, per-axis order-consistent scoring, calibrate), `core/design_brief.py`, `scripts/ceiling/design_bible.py` (briefs plus LLM gap fill with avoid list and conflict retry), `scripts/ceiling/design_sheet_render.py` (prompt builder, jobs.json, `--render`), frontier prompt v2 core (not wired into the live drivers).

**In flight / uncommitted:** a Codex task was editing `scripts/ceiling/design_sheet_render.py` to fix truncation (the first dry run dropped palette, signature item and period dress; fix = real Z-Image budget, shorter style anchor, better ordering). Check `git status`, run `scripts/ceiling/test_design_sheet_render.py`, ruff and the lint ratchet, then commit. If the edit is half-done, `git diff` it and finish or `git checkout` it.

**Next steps, in order:**
1. DONE (committed): the design-sheet prompt fix. First real render of LotM ch1 (9 sheets, `data/eval/b1/lotm_ch1_design_sheets_first_run.json`, contact sheet in `data/scratch/q1_lotm/design_sheets_contact.png`): distinct, period-plausible, but faces generic and the same coat on all three. Next improvement: diversify faces/builds and dress per character (dress list is shared), feed ch1-3 facts for more attested traits. Original step text: dry-run: `python -m scripts.ceiling.design_sheet_render --bible data/scratch/q1_lotm/design_bible_ch1_v2.json --out-dir data/scratch/q1_lotm/design_sheets --genre-lead-json data/scratch/q1_lotm/genre_lead.json` and read a prompt (all of palette, item, era dress must survive).
2. If the GPU is free (`nvidia-smi`; the ChatGPT drivers do not use it) render the 9 LotM ch1 design sheets (same command plus `--render`, inside `systemd-run --user --scope -p MemorySwapMax=0`), LOOK at the images, record an honest verdict in `data/eval/` (B1 gate is judged against hand specs on RI by two judges, not yet run).
3. B1 on RI: generate design sheets from the RI facts and compare blind against the hand-written `WORLD_CHARACTER_SPECS` with `blind_pairs.py` (needs two judges; calibrate each first with `make-known-answers` and `calibrate`).
4. DONE provisionally: Q2c klein rerun with matched references (`data/eval/rnd2/q2c_klein_matched_refs.json`): all 8 two-shots keep the same two characters (6/8 lenient on the staging checklist), Z-Image control cannot. Next B2 step: the 30-pair blind comparison against the full Z-Image path with identity anchors, two judges, using `blind_pairs.py --both-orders`, plus a second judge on Q2c.
5. At about 23:30 IST on 2026-12-13 the three ChatGPT drivers (PIDs 763720 RI, 766448 LOTM, 766552 ORV, python in `data/scratch/pw_venv`) wake and redo images; then run `scripts/eval/invented_facts.py` on RI ch4-6 for the Q4 six-chapter win rule. Do not kill them. Studio is on :8791 behind an ngrok tunnel started by the owner (credentials live in that process's arguments, not in the repo).
6. Q1b exemplar retrieval and Q7 merge stay later; the open terms-of-use question on ChatGPT outputs and the CDP driver needs the owner.

**Owner-only (list once):** a 15-minute 20-pair taste calibration; the decision on ChatGPT terms (exemplar or training use, the CDP driver); sign-off before any default changes; Q0 audit is parked.

**Scratch state (not committed):** `data/scratch/q1_lotm/` holds LotM ch1-3 V7 renders (panels, pages_off/on, design_bible_ch1_v2.json, genre_lead.json built from `data/scratch/ceiling/world_setting_lotm.json`), `data/scratch/q3/ch2_epoch/` the RI ch2 epoch-trait render.

### Pick up here - 2026-12-13 (adds to 2026-12-12; details in section 22)
- **Frontier baseline fidelity measured** (exploratory, OCR noise uncontrolled): knowledge-block evidence quotes match the EPUB 99% (RI ch1); storyboard dialogue exact 17% / fuzzy 29%; lettered image text closely matches the book for 17.5% of lines in ch1 vs 2.2% in ch2+. Reading: compact prompt and image-text rendering, not chapter load. Plan `docs/research/FRONTIER_PROMPT_V2_PLAN.md` is NOT applied to the live drivers.
- **Q2b klein probe completed, verdict provisional** (section 22): two-shot 4/8, establishing 6/8, VRAM peak 7637 of 7680 MiB; single judge, second-judge attempt uninformative. Needs a real second judge before the 14-pair sentinel comparison.
- **Q4 invented-fact scorer run on RI ch1-3:** local lower than ChatGPT on 3/3 chapters for names and unmatched dialogue; 5-of-6 win rule not evaluated (needs RI ch4-6 after the ChatGPT redo).
- **Q1 page-level run done on RI ch2; LotM ch1-3 NOT done** (needs LotM cast anchors and a world setting; multi-genre gap).
- **Q3 partly built and opt-in:** `epoch_traits.py`, label sheet and clan-head fix exist; `auto_panel_engine.py --epoch-traits` is default off and currently chapter-position based. Flashback-safe position still needs a breakdown-producer field.
- **Codex policy:** implementation uses the 6.1/6.2 series only; never astra. Config defaults may be stale, so always pass the approved `--model` explicitly.

### Pick up here - 2026-12-12 (supersedes the focus of the items below; they stay as history)
- **Goal:** D84. Opponent = frontier LLMs (measured baselines only); runtime = 8 GB VRAM, no CPU offload, local models <= 8B (`gemma2:9b` excepted). Target: ChatGPT-level adaptation, comic pages first (webtoon from the same panels), audio next, anime later; state what is unreachable. Owner priority: comic/manhwa pages, then audio.
- **Measured gap:** blind RI ch1-3, ChatGPT 3.87 vs shipped CLI 2.47 vs harness 2.27 (`data/eval/adaptation_analysis/RI/SUMMARY.md`, one judge; section 19). Local defects by share: same face / wrong age or outfit 27%, wrong setting 24%, static staging and invented panels 24%, verbatim text dumps 21%. Scoreboard: `docs/results/RESULTS_2026-12.md`.
- **Trials (`data/eval/rnd2/RND2_PROGRESS.md`):** R2 H-pred REJECTED (AUC 0.650 vs 0.763); T1 short scene-state REJECTED (3/12, 0/12, section 20); T2 identity data path FAILED the frozen gate (4/12 vs bar 8, cast-cue 81.8% vs 90%, extra_faces 20/40 vs 14, section 21). T2's persona-join, `subject_ref` and no-default-"adult" fixes stay (4550b3ef), not claimed as a quality win. Lesson: renderer ceiling (Z-Image two-shots 0/8, establishing 0/8), not prompt wording. Open: `subject_ref` `clan head` still unresolved.
- **Inter-stage loss audit:** `docs/results/INTERSTAGE_LOSS_AUDIT.md`, 15 hops; fixes include `typical_attire` vs `attire`, `_context_for` first-occurrence, `done_reason=length` cutoffs; shared `core/loss_audit.py`. 8 hops await design decisions. The audit's fix counts are the doc's own; not re-run here.
- **Planned, nothing built yet:** (1) QLoRA fine-tune of the 8B reader, then the director, distilled from ChatGPT-drafted references; dev RI ch1-20, frozen test RI ch21-35, plus the owner-verified subset. (2) Continuity guard (StoryTrace-style attribute timelines, check each panel plan against `state_of`; design reference `~/Desktop/StoryTrace/docs/ARCHITECTURE.md`, no code copied). (3) Shot planning that avoids renderer-impossible shots. (4) Merge `scripts/ceiling` into the shipped CLI and delete the old render path, the P2 art path and dead flags in the same change (`docs/results/IMAGE_PIPELINE_MERGE_PLAN.md`, `COMPONENT_LEDGER.md`).
- **Honest caveat:** a general 8B will not match frontier reasoning (CharToM 0.44 vs 0.45 passage-only). The claim is narrow: on speaker, appearance, scene state and spoiler-safe state a fine-tuned reader plus persistent state may reach frontier quality at about $0. Untested.
- **Frontier baseline and gold infrastructure:** `scripts/eval/frontier_chatgpt_driver.py` (ChatGPT Plus via Chrome CDP; RI/LotM/ORV ch1-20; `data/eval/frontier_chatgpt/`; RESULTS reports 10/20 chapters complete, rate-limited after) and `scripts/eval/frontier_gold_driver.py` (extends the cumulative annotation ZIP, each batch verified locally, imported to the Studio as `machine_candidate`; `data/gold/frontier_gpt/PROVENANCE.md`). The Studio is multi-novel. Frontier drafts are NOT truth.
- **Operating state:** the ChatGPT baseline drivers sleep until the approximately 23:30 IST image-cap reset; main plans and subagents implement and review. Bedrock paid calls paused (owner approval, public-domain text only).
- **Owner-only items (listed once):** (1) review the Studio gold records; (2) approve or decline Bedrock (~$15); (3) review chapters before any default-changing work. The older owner items below (blind sheets, G6 listening, modern text) are still pending.

### Earlier pick-up items (2026-12-05 to 2026-12-11)
- **D84 (2026-12-11, owner):** BookNLP-era rules (no clustering, generic descriptors, precision over recall) retired; opponent is frontier LLMs under the 8 GB local runtime. Plan: `/home/adhyan/.claude/plans/idempotent-strolling-sprout-of-8bc76963-b10c-422b-9d3c-3d1e61bd6785.md`. Baseline e2e run first, then the frontier-opponent track and own-model work; RI/LotM/ORV gold work paused until the owner supplies a dataset. Defaults unchanged.
- **Narrative-intelligence replan, final pass (2026-12-10):** report `docs/results/NARRATIVE_RND_2026-12.md`, decisions D78-D83, audit `python scripts/eval/replan_audit.py --check` exits 0. LitBank-20 holdout was scored ONCE (`data/eval/replan/final_holdout_litbank20.json`): primary EGIS LEA 45.1 vs raw f-coref 57.8 (p 0.001), BookNLP (contaminated) 42.9; do not rerun or retune. Recommended architecture: f-coref proposes, EGIS keeps evidence and state; EGIS coref extras stay default off. Owner-dependent: score the downstream sheet (R060/R061/R092), annotate events/frames/scene states (R045/R106), reader-model 8B ceiling (R066), production-rule names (R070).
- **KG R&D & EGIS (2026-12-09):** Phase 0B and EGIS Priorities 1–5 are implemented, ported to `master`, and documented in [`docs/results/KG_RND_2026-12.md`](results/KG_RND_2026-12.md). Summary on held-out test splits:
  - **Precision-tuned E1 (`data/eval/e1_verification.json`):** LitBank LEA P `67.9 -> 73.5`, wrong merges `14.9% -> 8.0%` (`322/4035`); P&P LEA P `55.0 -> 62.7`, wrong merges `17.8% -> 11.2%` (`460/4116`). `E2` killed and excluded.
  - **E3 vs E4 (`qwen3:8b`, `num_ctx=4096`, `data/eval/e3_e4_results.json`, silver probes tagged `AGENT_DRAFTED_NOT_GOLD`):** P&P (`42` probes) E3 `0.619 [0.476, 0.762]` vs E4 `0.714 [0.571, 0.857]` (delta `-0.095`, `p=0.945`; E3 wins `observer_asymmetry` `0.80` vs `0.73`); LotM (`ch 1-20`, `12` probes) E3 `0.667 (8/12)` vs E4 `0.750 (9/12)` (`p=1.0`). Human-gold probe adjudication pending owner annotations.
  - **EGIS Priorities 1–5 (`data/eval/egis_verification.json`, `data/eval/egis_ablation.json`):**
    - Mention detection (`multichannel` + tuned E1): LitBank exact R `0.0927 -> 0.6905` (`0.7143` partial R, `0.9446` exact P, `0.0` false-person rate); P&P exact R `0.1654 -> 0.9516` (`0.9681` partial R, `0.8991` exact P, `0.0` false-person rate).
    - Resolved-link precision & wrong merges (`coref_resolved`): P&P resolved LEA P `61.50 -> 70.71 (+9.21, [+6.19, +12.67])`, wrong merges `10.77% -> 8.38%` (`305/3641`), FMPR wrong mentions `622 -> 340`; LitBank wrong merges `5.74% -> 5.64%` (`208/3686`), pre-fcoref co-presence blocks `2,084 / 13,207` (`15.8%`, `3.88%` wrong merges). Full `all` LEA P (`26.18` / `24.59`) reflects unresolved `target_id=None` deferrals scored as singletons under standard LEA.
    - **BookNLP on the same P&P split (2026-12-09, `data/eval/booknlp_pnp_baseline.json`):** BookNLP LEA F1 `36.96` / CoNLL `46.45` beats EGIS full `12.14` / `24.75`; EGIS wins only on wrong merges (`2.64` vs `24.69` per 100 gold mentions). Claim to make is precision, not coref accuracy. LotM/ORV EGIS reruns not done (gold is silver). Detail: `docs/results/KG_RND_2026-12.md` 5b.
    - **Coref recovery (2026-12-10, frozen and scored; plan items 1-15 in `data/eval/COREF_PROGRESS.md`):** one scorer `scripts/eval/scoreboard.py` (half-sampling paired intervals are primary; the with-replacement chapter bootstrap is biased on cross-chapter clusters, `data/eval/bootstrap_check_dev.json`). `anaphora/discourse.py` (opt-in `settings.discourse_pronouns`, default off; operating points `high_precision`/`balanced`/`experimental` gated on calibrated per-category/route/depth reliability). Frozen test ch 21-61 (historically exposed, not a clean holdout): EGIS LEA F1 `12.3 -> 19.0 / 25.7 / 27.1` vs BookNLP `37.0` (BookNLP significantly ahead), wrong merges `8.6 / 14.5 / 16.2` vs `24.7` per 100 gold at lower coverage (`48-68%` vs `96%`), so NOT a matched-coverage win; LitBank untuned holdout LEA F1 `17.6 -> 26.8`. Nominals: 7% of gold, kinship needs knowledge the text lacks, nothing enabled (`data/eval/nominal_bottleneck_dev.json`). Done: reversible `resolve/correction.reassign_surface` (mechanism only, no automatic proposer), read-only RI Studio adapter/validator/eval/recalibration entrypoints, V7 `knowledge/contract_check.py`, requirement audit (`data/eval/requirement_audit.json`), leakage audit, gold-noise suspects, isolated fastcoref env (`scripts/eval/fastcoref_env/`). Known failures re-examined: the paths test was environment-dependent (now hermetic); ruff 232 vs baseline 202 predates this work. Details: `docs/results/KG_RND_2026-12.md` 5c, D77.
    - **RI gold-dependent run (owner annotating):** `python -m echotales.pipeline.eval.studio_adapter validate|derive`, `python scripts/eval/ri_gold_eval.py eval|recalibrate` (needs >= 150 confirmed mentions per split; read-only on `data/gold/ri_studio/`; recalibrated model written to `data/scratch/`, promotion needs the owner). Open and annotation-dependent: gold ScoringModel recalibration, RI scoring, V7 sign-off, any evidence-driven correction. Open and not annotation-dependent: wiring `count_independent_contexts` into the alias writer, an automatic proposer for name reassignments, a local-8B adjudicator for nominals (untried).
    - Remaining open items: human-gold annotations (`RI` in Studio + `P&P`/`LotM` gold probes), `retrain/recalibrate` `ScoringModel` against held-out gold (currently `0` unassisted scorer links above `0.80`, `ECE 0.0833`), and wire `V7` visual panels onto `build_scene_graph_contract` / `build_uncertainty_repair_budget` once gold gates are signed off.
- **V7 panels (`claude/panels-v7`):** Merged cleanly into `master` (`d693e048`) with `v73_setting-pose-v7` RI and LotM renders, `V7_sheet.png`, `LotM_V7_sheet.png`, and `VERSIONS.md` entries; paused while KG/EGIS stabilizes.
- **Step 1 image-model bake-off (14 RI sentinels x 3 seeds = 42 frames/arm):** D (Z-Image-Turbo Q4_K_M + NoobAI-XL 1.1 refine 0.40) is provisional (`18/42` auto-pass, `36.0` s/shot vs A `16/42` at `26.4` s/shot, C `9/42` at `19.6` s/shot, AD reference `18/42` at ~`46.7` s/shot; `data/diagnostic/Bakeoff_summary.json`, `Bakeoff_report.md`). Arm B (`Z-Image-Turbo Q8_0`) NOT RUN (7.22 GB GGUF download ~220 MB/h, ~30 h ETA, no local bf16 to derive fp8, ~8.4 GiB projected peak requires CPU offload).
- **Steps 2a / 2b (cheap consistency, measured on same 42-frame base):**
  - 2a outfit ledger alone: no measurable effect on this set (`18/42` on vs `18/42` off, `36/42` frames byte-identical; kept on by default; `data/diagnostic/Step2a_report.md`). Needs a multi-outfit sequence to test.
  - 2b scene colour-match: not adopted (`shift-only 0.5` drops colour std `5.182 -> 3.035` and lighting std `11.526 -> 6.810` across 18 sentinel groups, and `7.39 -> 4.839` on RI s2 / `6.014 -> 3.957` on LotM ch1 10-panel sequences, but dims deliberate sunset/dusk lighting and reduces flat colours; `Step2b_shift_report.md`, `Seq_baseline.json`).
- **Step 2c (adaptive best-of-N) and Step 3 (hard gate):** not started; blocked on owner hand-labelled known-good frames (needed to calibrate <= 2% false-reject rate).
- **K1 genre profile (local split, `ministral-3:8b`, 6 calls x 7 books):** target not met — run 5 (500 repeat-limit retry + one-shot schema repair) `30/42` parts (`0/7` books assembled) vs run 4 `26/42`, run 3 `11/42`, run 2 `7/42`, run 1 `0/42`; HTTP 500 failures `0/42` and `shot_grammar` rose `1/7 -> 4/7`, while `leak_list` (`0/7`, 6/7 in-world terms, 1/7 quote text instead of candidate ID) and 3 nested-dict candidate-ID errors in `shot_grammar` still block full-book assembly (`data/diagnostic/K1_split/*_run5.json`, section 9).
- **Wan 2.2 TI2V-5B (measured 2026-12-06, section 6):** fits 8 GB with no offload (6.21 GiB reserved), 319 s (ri_a) / 236 s (lotm_c) per 2 s clip vs LTX 13 s; ri_a CCIP 0.945-0.961, lotm_c colour cycles (CCIP min 0.855); not adopted over LTX.
- **Owner-only items pending:**
  1. Blind sheets: `data/diagnostic/Bakeoff_blind_sheet.png` (`Bakeoff_owner_score_sheet.md`, 126 frames) and `data/diagnostic/Seq_blind_sheet.png` (`Seq_owner_score_sheet.md`).
  2. G6 blind listening: `data/diagnostic/G6_blind_listening.md` (27 level-matched A/B trials).
  3. Modern/urban text: supply a usable modern/urban text for K3.

## 1. Diagnostic run, RI ch1 and LotM ch1 (2026-12-05, diagnostic only, measured)

Full write-up and artifact paths: [`data/diagnostic/J_root_causes_and_plan.md`](../data/diagnostic/J_root_causes_and_plan.md). No pipeline code was changed; the `merge_fact_cues` bug below is NOT fixed. One labeller, no VLM, mostly one sample per cell, 8 GB card, so these are directions, not significance tests.
- **Visual failures start late.** 38 labels: storyboard 12, prompt 12, render 14; source, KB and breakdown contribute 0 visual labels (`B_provenance.md`). Storyboard checklist is Haiku 18/20, Sonnet 19/20, Opus 19/20 (`C_model_vs_data.md`), so model size is not the lever.
- **Bug, open:** `merge_fact_cues` (`scripts/ceiling/auto_panel_engine.py:212`) injects unscoped facts, so the adult's "deep green robes torn to shreds" reaches the reborn-boy prompts in RI scene 3 (12 labels) although the plan says "plain intact robe".
- **Compiler vs direct prompt (frozen renderer, 14 RI sentinels):** compiled 5/14, Sonnet-direct 9/14, baseline-v3 6/14, hand best-of-8 auto-pick 9/14 (`C4_compiler_vs_direct.md`, `D_renderer_limits.md`). `WORLD_STYLE_LEAD` is in 30/30 compiled prompts for non-xianxia genres; an induced profile lifts style 2/30 to 56/60 but 15/150 images still show an out-of-genre prop (`K3_genre_generalization.md`).
- **Shot grammar:** single CU/MS/OTS passes 10/12 vs 5/12 without it; two-shot 0/8 and establishing 0/8 in D3 (`E_grammar_test.md`).
- **Never live:** character LoRAs, best-of-N rerank, CCIP redraw, per-item must_not_show check, crowd layout (`D_live_features.md`).
- **Audio:** the shipped model is the original Chatterbox (`model_id` is dead); chapter -21.5 LUFS vs -16, 4.5% digital silence; 16/29 RI lines wrong speaker voice vs the Sonnet plan (not gold), 19 speakers on 7 voices; breakdown `tone` never reaches TTS. Turbo RTF 0.30 vs 0.67, WER 0.032 vs 0.050, 0/30 clipped lines; a mix chain took 8 lines from -21.7 to -16.1 LUFS (`G_audio_results.md`).
- **K1 genre profile, local split (2026-12-05, D71):** target of a valid profile for all 7 books NOT met. ministral-3:8b, 6 small calls per book: run 1 0/42 parts, run 2 (shorter-quote prompt) 7/42, run 3 (plus shape repair) 11/42, 0/7 books assembled; the blocker is verbatim evidence quotes not found in the excerpt, and `leak_list` never passes. Results and per-part causes: `data/diagnostic/K1_split/`, tallies in D71.
- **Known pre-existing test failures (recorded, not fixed; latest run 3594 passed, 2 failed, 3 skipped, 1 collection error):** `test_contradiction.py` collection ImportError (`EvalMode`); `test_lint_ratchet` (ruff 228 vs baseline 202, from docs/research and scripts/chimera/paper files, not diagnostic); `test_paths_layout::test_the_database_defaults_to_the_novels_own`.
- **NOT RUN:** Wan 2.2 TI2V-5B (download pending, about 250 KB/s, roughly 9 h), IndexTTS-2.5, CosyVoice3, Orpheus, the SER model, modern/urban genre. The 27-trial blind listening sheet needs the owner.

## 2. Audio Step 0: chapter master, Turbo default, casting, breakdown tone (2026-12-05, commits f0050bd6, a86ea5d5, 0c0d7dc8, 5ddfe1cf)

Supersedes the "Audio" bullet in section 1 for the four defects it names (loudness master off, original model loaded, 19 speakers on 7 voices, `tone` never consumed). Landed on master; the unverified items are listed last.
- **Chapter master.** `chapter_track(master_loudness=True)` (default on) runs a two-pass loudnorm to -16 LUFS / -1.5 dBTP (`voice.master_lufs`, `voice.true_peak_db` in config.json; settings `voice_master_lufs`, `voice_true_peak_db`).
- **Measured on 10 real TTS lines** (RI ch1, `data/diagnostic/G2_test_lines.json`, reference `libritts_r174`, seed 1234+i; one chapter track per condition):

  | | raw median LUFS (min / max) | raw true peaks over -1 dB | assembled chapter LUFS / TP | mastered LUFS / TP |
  |---|---|---|---|---|
  | BEFORE (original model, old 0.95 ceiling) | -19.34 (-21.39 / -18.58) | 6 of 10 (max +0.11) | -20.11 / -0.37 | -16.61 / -1.43 |
  | AFTER (Turbo, -1 dBFS per-line ceiling, tone tags) | -26.20 (-28.27 / -24.39) | 0 of 10 (max -3.47) | -20.56 / -0.95 | -16.31 / -1.48 |

  After per-line normalisation the AFTER lines sit at -20.0 LUFS median, with 2 of 10 true peaks at -0.95 (over the -1.5 ceiling until the chapter master runs). Turbo raw is about 7 LU quieter than the original, so the per-line stage and the master are what make it usable.
- **Turbo is the default model.** `voice_model = "turbo"` (set in `config.py`; override with `voice.model` in config.json, `"original"` stays as the fallback). Local weights: `ECHOTALES_VOICE_TURBO_DIR` (`voice_turbo_dir`). The take cache key includes the engine variant, so original and Turbo takes do not collide.
- **Casting.** Gender-constrained; reuse is spread over the whole cast (`casting.py` cost counts all assignments; `runner._pick`, `_unconfirmed_voice`, `_crowd_voice`).
- **Breakdown tone** (`voice/tone.py`). A tone -> emotion lexicon (102 of 102 gold tones covered) fills only lines the reader left neutral. The lexicon was written on those same strings, so this is coverage, not held-out accuracy. Turbo gets a style tag plus a non-verbal tag (only valid `TURBO_TAGS`; `[sob]` and `[scream]` are never emitted). The original model's exaggeration is capped at 0.85. Source directory: `voice.tone_dir` (default `data/gold/breakdowns`). The voice manifest records `tone_source`, `style_tag`, `nonverbal_tag`.
- **Unverified.** n=10 lines, one chapter track each; no listening check and no blind listening; no new WER or speaker-similarity run on the changed path; the 0.85 cap value is untested; tone exists only where a breakdown JSON exists (RI ch1 gold files), otherwise lines keep the reader's emotion.

## 3. Step 0 verification rerun of the sentinels (2026-12-05, diagnostic only, measured)

Question: do the Step 0 compiler fixes (merge_fact_cues scoping 5209ea9b, per-scene canon facts abf3e64a, outfit ledger 53f63ff1, WORLD_STYLE_LEAD removal 3897e730) move the sentinel scores? Driver `scripts/diagnostic/step0_rerun.py` (+ `step0_lotm_capture.py`); images in `data/scratch/ceiling/sentinels_v4_step0/` (not committed); numbers in `data/diagnostic/Step0_*`. Renderer frozen as C4/D1 (Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, anchor face detailer .45/.52, ControlNet depth .38 for s08, baseline-v3 seeds). Pass rule as C4: my own read shows no failure code AND, where a CCIP reference exists, the expected identity wins. Single judge, not blind to arm.

| RI ch1 (denominator 14) | pass |
|---|---|
| baseline-v3 | 6/14 |
| C4 compiled, old code | 5/14 |
| v4_step0, current code | 5/14 |

- **RI per sentinel vs old compiled:** gained s14 (reborn boy at window); lost s09 (CCIP: elder_1 wins, margin 0.011). Unchanged passes: s03, s06, s08, s11. Still failing: s01, s02, s04, s05, s07, s10, s12, s13.
- **Reborn-boy robe (the leak the Step 0 work targeted):** fixed as a colour leak. In the old compiled arm s12/s13/s14 wore the adult deep-green torn robe; now none is green (grey-brown). NOT fixed as a carry-over: s12 and s13 still wear torn cloth, s13 has blood spatter, s14 has a frayed sleeve. s12/s13 stay failed (shot, attire).
- **New regressions vs baseline-v3 (not tuned away):** s02 (female accuser now reads as Fang Yuan by CCIP, green torn robe plus crowd), s10 (adult man in a torn bloody robe instead of the white-haired prodigy), and s09 (CCIP). s14 passes but its sky is sunset, not rain night. s01/s02 still get FY's green robe in the prologue crowd scenes.
- **Net:** the fixes remove the style-lead constant and the green leak on s12 to s14 but do not raise the RI pass count (5/14 = 5/14). Pass count differences of 1 on n=14 are inside single-judge noise.

| LotM ch1 (denominator 7) | pass |
|---|---|
| old code (git 5209ea9b^, fresh plan) | 1/7 |
| current code (fresh plan) | 2/7 |

- LotM has no stored baseline, so both arms are `run_chapter_scenes` of `lotm_ch01_full` run with the diffusion step recorded and then rendered at fixed seeds (7201+i) with the same engine settings. Each arm ran its own ollama plan (`ministral-3:8b`, ctx 8192), so plan variance is part of the difference. 27 panels per arm; a sentinel maps to the panel whose beat range overlaps its block range.
- l05 (Hermes notebook, blocks 51-54): neither plan has a panel there, scored as a failure in both arms. New: l06 and l07 pass (bloody palm, temple wound); l02 regressed (revolver absent, giant eyes backdrop). l01 old drew a long-haired female-looking face. l03 and l04 fail in both.
- Do not read 1/7 vs 2/7 as an effect size.

**K3 leak metric, text level (rerun on the 5 K3 genres, compile only, no images):** WORLD_STYLE_LEAD in 30/30 arm-A0 prompts before and 0/30 now; prompts with a profile leak term 0/60 before and 0/60 now (so the leak terms never fired at text level); RI compiled prompts: WORLD_STYLE_LEAD 14/14 before and 0/14 now, profile leak 0/14 both. Image-level K3 (15/150 out-of-genre props before) was NOT rerun. Outputs `data/diagnostic/Step0_k3/*_arm_A.json`; the committed `K3/*/arm_A.json` were left unchanged.

**Time (RTX GPU, one job at a time):** RI 14 panels t2i 399.5 s, ControlNet 196.3 s (includes loading the depth model; was 82 s in C4), detail 281.0 s = 62.6 s/panel. LotM old arm 6 panels, t2i 202.7 s + detail 110.5 s = 52.2 s/panel; new arm 6 panels, t2i 191.2 s, no detail pass because every new panel was planned as an extreme close-up (31.9 s/panel). Planner ~6 min per chapter (ollama, 27 panels). Projection for 199 chapters at 27 panels per chapter: 68 GPU hours without the detail pass, 113 with it (planner included). Single chapter and one run, so a rough figure.

Not verified: any scene beyond ch1 of two books; blind judging; a second seed per sentinel; whether the carry-over of torn cloth to the reborn boy comes from the outfit ledger or the planner.

## 4. Step 1 image-model bake-off, RI ch1 sentinels (2026-12-06, diagnostic only, measured)

Question: which base image model for the RI look? Driver `scripts/diagnostic/bakeoff.py` (test `test_bakeoff.py`); results `data/diagnostic/Bakeoff_{report.md,summary.json,scores.json}`; images stay in `data/scratch/diagnostic/bakeoff/` (not committed). The 14 sentinels x 3 seeds (42 frames per arm) use the SAME frozen Step 0 prompts, D1_PLAN sizes and `cand_seed` seeds in every arm, raw text-to-image, no ControlNet, no face detailer, no per-arm prompt tuning (arm C gets only the model-family wrapper: `score_9, score_8_up` prefix, model-card negative, 35 steps, CFG 7).

| arm | pass (denominator 42) | faces in range | CCIP identity | s/shot | peak torch VRAM |
|---|---|---|---|---|---|
| A Z-Image-Turbo Q4_K_M (current) | 16/42 | 19/42 | 7/21 | 26.4 | 5.63 GiB |
| B Z-Image-Turbo Q8_0 | NOT RUN | | | | |
| C NoobAI-XL 1.1 | 9/42 | 14/42 | 1/21 | 19.6 | 6.16 GiB |
| D two-stage: A, then C img2img refine (strength 0.40) | 18/42 | 21/42 | 7/21 | 36.0 (26.4 + 9.6) | 6.16 GiB |
| AD A + current anchor face detailer (reference) | 18/42 | 20/42 | 9/21 | about 46.7 (26.4 + 20.3) | 5.67 GiB |

- **Pass metric:** intended face count in range and no CCIP identity failure where identity applies. More lenient than the by-eye 5/14 of section 3, so only comparable across arms; 2 of 42 is inside noise. The owner blind score is still pending: `Bakeoff_blind_sheet.png` (arms A, C, D, 126 frames, order shuffled) with the key in `Bakeoff_blind_key.json` and the score sheet `Bakeoff_owner_score_sheet.md`.
- **B NOT RUN:** the Q8_0 GGUF (7.22 GB) downloaded at about 220 MB/h (ETA about 30 h) and no bf16 transformer exists locally to derive fp8. Projection from A: peak 5.52 GiB alloc with 3.84 GiB weights, so Q8 (6.73 GiB weights) peaks near 8.4 GiB on a 7.7 GiB card, which needs CPU offload (not measured, flagged). Partial download deleted.
- **C findings:** weakest on identity (CCIP 1/21) and faces in range; its best sentinels are s06 (2/3, A 1/3) and s08 (2/3, but A 3/3). Needs a 512 px tiled VAE decode (untiled OOMed at 7.7 GiB) and chunked 75-token prompt encoding because the frozen prompts run 190 to 305 words. No fp16 VAE NaN seen.
- **D findings:** matches A on identity (7/21), gains on s06 (3/3) and s13 (3/3), loses on s08 (1/3 vs 3/3); ties the current product reference AD on pass rate (18/42) at about 10 s less per shot, but needs both models run one after the other (SDXL load 45.7 s once per batch).
- **Recommendation (provisional, owner blind score decides):** D by pass rate plus seconds per shot, with A as the cheap fallback (16/42 vs 18/42 is noise); drop C as a standalone base.
- **Projected GPU time:** per 100 shots A 0.73 h, C 0.55 h, D 1.0 h, AD 1.3 h (excludes model loads); a 27-panel chapter (the LotM ch1 plan size) is 0.20, 0.15, 0.27 and 0.35 h.

| model | params | VRAM measured | licence | local |
|---|---|---|---|---|
| Z-Image-Turbo Q4_K_M + Qwen3-4B text encoder | about 6B DiT + 4B | 3.84 GiB resident, 5.63 peak | Apache-2.0 | yes |
| Z-Image-Turbo Q8_0 | about 6B DiT | not measured (about 8.4 GiB projected) | Apache-2.0 | no (does not fit without offload) |
| NoobAI-XL 1.1 (SDXL, Illustrious family) | about 3.5B | 5.05 GiB resident, 6.16 peak | fair-ai-public-license-1.0-sd | yes |
| CCIP, face detector (scoring) | small | CPU/onnx | per `imgutils` | yes |

Not verified: blind human judgment, the other novels, shot types beyond the 14 sentinels (D3 shot types not run), a second prompt style per arm, whether D refine at other strengths helps (only 0.40 tried), and B.

## 5. Step 2a/2b and sequence metrics, RI ch1 sentinels (2026-12-06, diagnostic only, measured)

Base arm AD (Z-Image-Turbo Q4_K_M + anchor face detailer) as in section 4: same frozen Step 0 prompts, D1_PLAN sizes, `cand_seed` seeds, same auto-metric (`bakeoff.auto_pass`). Drivers `scripts/diagnostic/step2.py` (2a), `colormatch.py` (2b), `seqmetrics.py` + `step4.py` (sequence test); tests `test_step2.py`, `test_colormatch.py`, `test_seqmetrics.py`, `test_step4.py`, and `test_ceiling_units.py` (ledger switch). Results `data/diagnostic/Step2a_{report.md,scores.json}`, `Step2b_*`, `Seq_*`; frames stay in `data/scratch/diagnostic/` (not committed).

**2a, outfit ledger alone: no measurable effect on this set, kept on (default).** New switch `ECHOTALES_OUTFIT_LEDGER=0` (`auto_panel_engine.outfit_ledger_enabled`, default on). Recompiling the 14 prompts with it off changes only 2 (s07, s11, the clan head: "ceremonial white robes" stamped on, absent off); the s01-s04 and s12-s14 prompts are identical. All 42 frames re-rendered with it off.

| arm | pass (of 42) | faces in range | CCIP identity | t2i s/shot | detail s/shot |
|---|---|---|---|---|---|
| ledger on (Step 1 AD) | 18/42 | 20/42 | 9/21 | 26.0 | 20.3 |
| ledger off | 18/42 | 20/42 | 9/21 | 26.4 | 20.0 |

- **Render noise floor is zero:** 36 of 42 frames are byte-identical between the two runs; only the 6 frames of s07/s11 differ, with identical per-sentinel pass counts. So on/off differences elsewhere would be real, and there are none.
- **Costume consistency (mean pairwise clothing-histogram distance, lower is more consistent, mean of 3 seeds):** boy s12-s14 0.607 on and off (identical frames); adult s03/s04/s06 0.512 on and off. By eye: the green robe holds across s03/s04/s06 in both arms because the prompt carries the costume text; the boy s12-s14 still drifts (grey robe in s12/s14, maroon in s13 seed 1) and the ledger cannot fix that since it never touches those prompts.
- **Not shown:** the ledger helping where it is exercised. Two prompts out of 14 is too few, and by eye the s07/s11 on/off pairs both read as white robes with only layout differences. A test needs a sequence where one character changes outfits.

**2b, colour match to the scene's first panel (CPU only, 18 scene-seed groups on the 2a frames): not adopted yet.** Lab per-channel transfer on background pixels only (a column under each detected face is excluded), partial strength. Two variants: full (mean and contrast, contrast ratio clipped 0.75 to 1.33) and shift-only (mean only).

| variant | mean colour std before to after | mean lighting std before to after | groups where colour std dropped | flat colours kept | edge contrast kept | L levels kept |
|---|---|---|---|---|---|---|
| full, strength 0.5 | 5.18 to 3.12 | 11.5 to 7.0 | 9/9 | 0.875 | 0.987 | 0.941 |
| full, strength 1.0 | 5.18 to 2.90 | 11.5 to 7.0 | 8/9 | 0.769 | 0.956 | 0.872 |
| shift-only, 0.5 | 5.18 to 3.04 | 11.5 to 6.8 | 9/9 | 0.918 | 0.994 | 0.970 |
| shift-only, 1.0 | 5.18 to 2.63 | 11.5 to 6.3 | 8/9 | 0.856 | 0.977 | 0.937 |

Per scene (shift-only 0.5, colour std): s1 5.12 to 2.40, s2 7.45 to 4.98, s3 2.98 to 1.73. Reject reasons: (1) the variance drop includes removing deliberate lighting, by eye the s04 sunset frame goes dark and the s11 dusk sky dims when pulled to a different reference; (2) flat distinct colours fall 8 to 12 percent at 0.5 (some of that is 8-bit rounding, the synthetic unit test shows rounding alone loses colours); strength 1.0 is clearly worse on every guard. Line-art contrast is safe (0.99). Verdict: shift-only 0.5 is the only variant worth a blind test, and it is in the sequence blind sheet below as the B arm. Adopt only if the owner prefers B.

**Sequence metrics (`seqmetrics.py`, generic, no novel strings), baseline on 10 consecutive panels:**

| sequence | colour std | lighting std | CLIP spread | costume spread (largest face) |
|---|---|---|---|---|
| RI s2, v67_phase2 p030-p039 (A, as rendered) | 7.39 | 18.21 | 0.212 | 0.779 |
| same, shift-only 0.5 (B) | 4.84 | 12.68 | 0.214 | 0.774 |
| LotM ch1 panels 1-10, auto_suite_m13 (A) | 6.01 | 10.70 | 0.208 | 0.725 |
| same, shift-only 0.5 (B) | 3.96 | 7.18 | 0.210 | 0.696 |

CLIP spread does not move with a colour shift, as expected (it measures content more than grade). RI s2 per-character costume spread: Gu Yue Bo 0.663 (A) vs 0.621 (B); the second label has one panel so it is null. Caveats: the RI sequence is from the v67 storyboard route (p029 absent on disk, so it starts at p030), older code than the Step 0 compiler; the LotM sequence is from the 2026-12-04 autonomous run (windows w01+w02), because the Step 0 LotM rerun rendered only its 6 sentinels. Character labels come from the render's own prompt fields. Owner sheet: `Seq_blind_sheet.png` (not committed, image), key `Seq_blind_key.json` (not opened by the author), score sheet `Seq_owner_score_sheet.md`.

**Cost (AD):** 26.2 s t2i + 20.2 s detail = 46.4 s per shot, 1.29 GPU-hours per 100 shots, 0.35 h for a 27-panel chapter (excludes model loads). 2b and the metrics add no GPU time (2b under 1 s per panel on CPU including face detection; CLIP on CPU a few seconds per panel).

| model | params | VRAM | licence | local |
|---|---|---|---|---|
| Z-Image-Turbo Q4_K_M + Qwen3-4B encoder | about 6B DiT + 4B | 3.84 GiB resident, 5.63 peak | Apache-2.0 | yes |
| CLIP ViT-L/14 (`openai/clip-vit-large-patch14`, sequence metric) | about 428M (vision tower about 304M) | 0 (CPU) | MIT (from the openai/CLIP repo; the model card is not on disk, not re-checked) | yes |
| anime face detector + CCIP (scoring, 2b face boxes) | small | 0 (CPU, onnx) | per `imgutils` | yes |

Not verified: whether the ledger helps on a multi-outfit sequence; owner blind preference for the colour-matched strips; colour match on a reference that is not the first panel (a hand-picked grade frame); 2c and the gate (not started, need the owner-labelled false-reject set); LotM beyond one older run; costume spread is a face-anchored torso histogram, so it is blind to panels without a face and to costume details inside similar colours.

## 6. Wan 2.2 TI2V-5B image-to-video on the two LTX hero frames (2026-12-06, diagnostic only, measured)

**Result: it runs on 8 GB with no offload, but is 20x slower than LTX and not better; not adopted.** Same frames and prompts as LTX (ri_a 640x736, lotm_c 768x448), 49 frames at 24 fps, 30 steps, guidance 5.0, 3 seeds each (4242-4244), 6 clips, all ok. Full tables in `data/diagnostic/F_motion_ladder.md` section 4; scores in `data/diagnostic/F_wan_results.json`; runner `scripts/diagnostic/wan_f.py`, scorer `scripts/diagnostic/wan_score.py`.

| clip | s/clip (denoise + decode) | peak VRAM | CCIP mean (min) over 3 seeds | colour |
|---|---|---|---|---|
| ri_a | 276 + 43 = 319 | 5.78 GiB alloc, 6.21 reserved | 0.945-0.961 (0.900-0.906); LTX 0.947 (0.923) | stable except seed 4242 exposure pulse |
| lotm_c | 205 + 31 = 236 | 5.52 GiB alloc, 6.21 reserved | 0.908-0.952 (0.855-0.932); LTX 0.965 (0.953) | cycles red/green/magenta, total RGB shift 0.09-0.15 vs LTX 0.036 |

- **How it fits:** GGUF Q4_K_M transformer resident on the GPU (diffusers `GGUFQuantizationConfig`, bf16 compute); umt5-xxl runs once on CPU in fp32 from its GGUF, one Linear dequantized at a time (133 s), and only embeddings are kept; latents go to CPU, transformer freed, tiled VAE decode (2.3 GiB). transformers' own GGUF loader needs about 11 GB RAM and was not usable here (5-8 GB free).
- **Defects found on the way:** diffusers' Wan VAE converter fails on the Wan2.2 (z_dim 48) VAE, so `convert_wan22_vae` remaps the original keys (36.1 dB roundtrip proves it); `QLinear` needs an fp32 empty `weight` stub or umt5 `wo.weight` raises AttributeError.
- **Verdict:** keep LTX for hero shots and tier 1 as the default (CCIP 0.993). Wan fails the master-plan C3 rule on lotm_c (0/3 seeds acceptable) and is marginal on ri_a (2/3).
- **Projection, hero shot per 12 panels in a 27-panel chapter (3 shots):** Wan about 3 x 5.3 min = 16 min (0.27 GPU-h) per pass, about 0.8 GPU-h with a 3-seed best-of; LTX about 3 x 13 s = 0.01 GPU-h.
- **Not measured:** fewer steps, Q8_0 GGUF, a reference-encoder check of the CPU text embeddings, a toned-down lotm_c lighting prompt. Single judge (me, from stills, not playback).
- **Cleanup for the owner:** `data/scratch/diagnostic/wan/` holds 8.0 GB of weights; delete it if Wan is dropped.

## 7. Step 3 gate blind hand-label set (2026-12-06, blind, unlabelled)

- **Selection (90 frames, stratified, shuffled):** 32 bake-off arm `AD` + 32 bake-off arm `D` (14 RI sentinels across seeds `s0..s2`) + 14 Step 0 RI `detailed` + 12 Step 0 LotM `detailed` (`6` `lotm_new` + `6` `lotm_old`). All 14 RI and 6 rendered LotM sentinels are represented.
- **Artifacts:** opaque key `data/diagnostic/Gate_label_key.json` (do not open before labelling), 10 3x3 contact sheets `data/diagnostic/Gate_label_sheets/page_01.png` .. `page_10.png` (untracked PNGs), and owner form `data/diagnostic/Gate_label_form.md` (`frame id | identity OK? | people count OK? | costume colour OK? | notes`).
- **Scripts & tests:** `scripts/diagnostic/gate_sheets.py` (sheet/form/key builder, no automated scoring), `scripts/diagnostic/gate_calibrate.py` (parses form + key, runs CCIP relative identity via `ccip_utils.py`, YOLO people count, torso HSV histogram vs costume swatch, prints `num/den` FRR and `<= 2%` rule verdict), and `scripts/diagnostic/test_gate_calibrate.py` (5 unit tests passing).
- **Blind invariant:** no automated check or score was run on the 90 frames; calibration waits on owner labelling.

## 8. Step 5 fallback ladder and Step 8 bible gate (2026-12-06, code plus unit tests only, NOT measured on real data)

- **Step 5, `scripts/ceiling/fallback_ladder.py` (24 tests in `test_fallback_ladder.py`).** After the 2-attempt VLM-QA retry cap in `run_autonomous_scene_render`, a panel that still fails steps to the most reliable untried shot type that is no less reliable than its own (D3 table parsed from `data/diagnostic/D_renderer_limits.md`: single_cu 8/8, single_ms 7/8, ots 7/8, crowd_wide 1/8, two_shot 0/8, establishing 0/8). A step must keep the beat's named-cast count, a visible setting if the panel has one, and a body-level action if it has one; otherwise it is logged with `to_shot: null` and left. Every decision is one JSON line in `<out_dir>/fallback_log.jsonl` (panel id, from/to shot, failing QA codes, both reliabilities). No per-failure or per-novel rule (a test greps the module for novel names).
- **Off by default:** `ECHOTALES_FALLBACK_LADDER=1` enables it; `ECHOTALES_FALLBACK_TABLE` overrides the table path. Fallback renders reuse the retry path (no face detailer on the re-render, like the existing retries).
- **Expected reach, from the capability table, not measured:** with strict element-keeping the only live step is two_shot -> ots; a medium shot with a stated action or setting has no safe step (a close-up shows neither), and crowd/establishing have no more reliable castless shot. The current planner emits single-subject or `GROUP:` panels, so the ladder will rarely fire until B2 plans two-person beats. Whether it raises the pass count is untested.
- **Step 8, `scripts/ceiling/bible_gate.py` (20 tests in `test_bible_gate.py`).** Input is a JSON `{"facts": [{id, kind, value, provenance, evidence[], chapter?}]}` plus chapter text files. A fact is validated only if provenance is one of `text|inferred|owner` and (except `owner`) every evidence quote of at least 3 words occurs verbatim in the named chapter after whitespace/case/quote-mark normalisation. `default` provenance, missing or unknown labels, unsupplied chapters, duplicate ids and malformed rows are vetoed. It prints validated/total per kind and reason, `0/0` prints `FAIL(0/0)` and exits 1; the veto sheet `veto_sheet.md` lists every unverified fact for owner keep/drop. The CLI refuses any `--out` outside `data/scratch/` (outputs quote source text).
- **Not wired and not measured:** nothing yet produces facts in this schema (the K1 profile and `WorldBible` use their own shapes; `scripts/diagnostic/genre_profile.py` has the same verbatim-quote rule), so no real bible has been through the gate and no real validated/total exists. Quote presence does not prove the quote supports the value; that needs a calibrated judge and is not claimed.
- **Test state:** `scripts/ceiling` 90 passed. `scripts/diagnostic`: 2 to 5 failures in `test_genre_profile.py` (candidate-id tests) came from another session's uncommitted edits to `genre_profile.py` / `test_genre_profile.py` in the working tree, not from this work.

## 9. K1 split run 4 & run 5: candidate-quote mode, 500 retry, one-shot schema repair (2026-12-06, diagnostic only, measured)

- **Run 4 (`ministral-3:8b`, ctx 8192, `K1_TAG=run4_candidates`, `K1_REPAIR=1`, `K1_CANDIDATES=1`, `data/diagnostic/K1_split/*_run4_candidates.json`, failure table `data/diagnostic/K1_split/run4_failure_table.md`):** `26/42` parts valid (`0/7` books assembled), up from `11/42` in run 3 (`7/42` run 2, `0/42` run 1). Quote-not-found errors dropped to `0/42`. Of the `16/42` failed parts: `12/42` `schema` (`shot_grammar` `6/7`, `leak_list` `4/7`, `visual_style` `2/7`), `3/42` `other` (in-world `leak_list` terms in `pnp`, `sherlock`, `study`), `1/42` `ollama 500 token-repeat` (`study` `voice_music`; 8 total 500 call errors across 4/7 books).
- **Run 5 fixes (`scripts/diagnostic/genre_profile.py`, `part_k1_split.py`, 40 unit tests in `test_genre_profile.py` + `test_part_k1_split.py` passing):** (1) `call_ollama` retries HTTP 500 repeat-limit errors with `temperature=0.2`, `repeat_penalty=1.15`, and lower `num_predict=800` for that part (`build_chat_options`); (2) `repair_fragment` wraps string `evidence`/`contrast_evidence` into lists; (3) `induce_part` runs a validator-gated one-shot `SCHEMA_REPAIR_PROMPT` on `ValidationError`/`ProfileRejected` when `raw` is non-empty. Evidence-quote validator unchanged.
- **Run 5 (`ministral-3:8b`, ctx 8192, `K1_TAG=run5`, `K1_REPAIR=1`, `K1_CANDIDATES=1`, `data/diagnostic/K1_split/*_ministral-3_8b_run5.json`):** `30/42` parts valid (`0/7` books assembled).
  - **Per-book valid parts (denominator 6):** `orv` `5/6`, `pnp` `5/6`, `alice` `4/6`, `lotm` `4/6`, `ri` `4/6`, `sherlock` `4/6`, `study` `4/6`.
  - **Per-part valid counts (denominator 7):** `world` `7/7`, `voice_music` `7/7` (up from `6/7`; 2 transient HTTP 500 repeat-limit calls in `lotm` `leak_list` and `orv` `voice_music` both recovered on retry, `0/42` 500 failures), `visual_style` `6/7` (`alice` missing `format_convention` evidence), `lettering_sfx` `6/7` (`study` nested `{value, evidence}` dict in candidate IDs), `shot_grammar` `4/7` (up from `1/7`; `lotm`, `ri`, `sherlock` nested `{value, evidence}` dict in candidate IDs), `leak_list` `0/7` (`contrast_evidence` string-type schema errors dropped `4/7 -> 0/7`, but `6/7` failed on in-world leak terms and `sherlock` failed `invalid candidate id` by typing quote text).

## 9. Part B6 local TTS bake-off prep (2026-12-06, code + CPU tests done, GPU run NOT RUN)

- **Adapters & CPU unit tests (`scripts/diagnostic/tts_adapters/`, `test_tts_adapters.py`, 6 tests):** added `norm_loudness` float32 cast and `.venv` fallback in `chatterbox_turbo.py`; added `build_instruct` in `cosyvoice3.py`; added `decode_snac_token` range validation and stop-token handling (`128258`, `128009`) in `orpheus.py`. All 13 CPU tests across `test_tts_adapters.py`, `test_tts_bakeoff.py`, and `test_b6_bakeoff.py` pass.
- **Bake-off harness (`scripts/diagnostic/b6_bakeoff.py`, `test_b6_bakeoff.py`):** runs engines sequentially on the 30 frozen lines (`G2_test_lines.json`), scores LUFS (`pyloudnorm`), true peaks/clipping, ASR WER (`faster-whisper` small if installed, else local `openai/whisper-base.en` CPU, else `NOT RUN`), and speaker-embedding consistency (`VoiceEncoder` centroid + ref cosine), and writes `data/scratch/diagnostic/b6/` + `data/diagnostic/B6_bakeoff.md`.
- **Weights & envs:** `chatterbox_turbo` (3.8G) and `orpheus` Q4_K_M + `snac_24khz` (2.4G) weights are on disk; `cosyvoice3` remaining ~2.99G weights (`llm.pt`, `speech_tokenizer_v3.onnx`) and `cosyvoice3`/`orpheus` venv installs stalled/timed out on the ~15-40 KB/s link (partial files deleted). `indextts2` not downloaded (optional).
- **GPU wait:** `wait_for_gpu_free(max_wait_s=1200)` waited 20 min while the K1 job held 6873 MiB and returned `False`, so the GPU bake-off itself is recorded as `NOT RUN` in `data/diagnostic/B6_bakeoff.md`.
- **Chatterbox Turbo GPU run (2026-12-06, offline, GPU idle at 15 MiB on two checks 65 s apart):** ran `chatterbox_turbo` only (`30/30` ok, RTF median `0.329`, LUFS median `-26.20` (`30/30`, spread `11.20`), peak > -1 dB `1/30`, clipping `1/30`, WER mean `0.0342` (`25/30` via local `openai/whisper-base.en`; `2/25` >= 0.2), speaker consistency `0.9064` (`30/30`), ref sim `0.8623` (`30/30`), peak VRAM `3.63 GiB`). Fixed three harness bugs during the run: redirected worker `sys.stdout` to `sys.stderr` in `_proc.py` (PerthNet stdout broke JSON IPC), added `soundfile.info` fallback in `wav_duration` (`tts_bakeoff.py`, IEEE float WAV format 3), and loaded `AutoModelForSpeechSeq2Seq`/`AutoProcessor` with `local_files_only=True` in `b6_bakeoff.py` (`pipeline(..., local_files_only=True)` rejected by `generate`). `cosyvoice3`, `orpheus`, and `indextts2` remain `NOT RUN`.

## Active Stage — Stage A (Baseline Restoration & Evaluation Harness)
> Status check 2026-12-05: the Gate A artifacts below exist (`data/eval/v68_baseline/sentinel_sheet.png` and `sentinel_report.json`, 2026-12-01) and the report says `overall_gate_passed: false` (identity 6/13, VLM 28/30, cards 2/3). No owner sign-off is recorded in this file, and later work (autonomous panel engine, section above) ran outside the A-G gates. Treat the "rendering sentinel panels" line in Gate A as done, not in progress; the sign-off state is unverified.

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
3. Open image-model decision: owner blind score of `data/diagnostic/Bakeoff_blind_sheet.png` (key `Bakeoff_blind_key.json`, sheet `Bakeoff_owner_score_sheet.md`) picks the base model; arm B (Q8_0) not run. See section 4.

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

## 10. Step 3 gate calibration on model-made labels (2026-12-06, measured)
- Labels: the owner pasted Gate_label_form (90 frames), Bakeoff rows s03-s14 and the Seq sheet, all judged by a Claude model, NOT by the owner (s01-s02 bake-off rows are the owner's). They are a stand-in until the owner spot-checks; do not treat them as an independent human reference.
- `python -m scripts.diagnostic.gate_calibrate` false-reject rate on frames the labeller called OK: identity 16/30 (53.3%), people_count 36/78 (46.2%), costume_colour 29/50 (58.0%). All three FAIL the 2% rule, so no hard gate ships; checks stay ranking scores only (Step 3 rule).
- Likely cause (not yet verified): the checks are thresholded on raw CCIP / YOLO / histogram values and disagree with the labeller on age, crowd and blood cases; threshold tuning or a different signal is needed before any gate is enabled.
- Seq verdict (model-made): colour-match harmless and marginally positive; flow is limited by content (outfit ledger, prop ledger, POV staging, shot variety).

## 11. Staging as a 4th gate check (2026-12-06, model-made labels)
- `data/diagnostic/Gate_staging_addendum.md`: 29/90 frames NOT OK for staging (flanking bodyguards, line-ups facing camera, elders facing each other instead of the tablets, standing clan head with a kneeler). Several passed all three original checks. Labeller is a Claude model, not the owner; spot-check pending.
- Bake-off rescored for staging: s03, s08, s09 now 0/9 (were 6, 6, 2). Rows passing: s06, s11, s14 at 6/9 each; s01-s02 are the owner's.
- Plan change in `docs/design/master_plan.md` B2: planner emits a staging spec per panel; ControlNet pose/depth from the blocking map; staging becomes gate check 4. Not implemented yet; staging check calibration not run (needs a pose estimator).


## 12. Bake-off key opened (2026-12-06, model-made scores for s03-s14, owner for s01-s02)
- Pass counts by arm (all 14 rows, 42 frames per arm): A Z-Image-Turbo Q4_K_M 15/42 (mean look 3.00), D two-stage 15/42 (3.00), C NoobAI-XL 1.1 0/42 (1.02). Rows s03-s14 only: A 9/36, D 9/36, C 0/36.
- C is the off-model arm (chibi, collage, shirtless). NoobAI is out as a standalone model on this evidence.
- A and D tie on pass rate and look; D costs 35.97 s/shot vs 26.42 s for A (Bakeoff_report.md). Provisional choice: arm A (current), since the refine step buys nothing here. Owner spot-check still pending.

## 13. Owner spot-check of 10 gate frames (2026-12-06)
- Owner agreed with the model label direction on 6/10 (G06, G14, G22, G33, G68, G77); corrected 4/10: G01 costume (tattered clothes), G18 identity (not the actual elders), G50 and G61 identity (face differs each panel). The model labels were too lenient on identity. Overrides are in `Gate_label_form.md` notes ("OWNER:").
- Recalibration after overrides: identity 14/27, people_count 36/78, costume 29/49 false rejects; still all FAIL the 2% rule, but the OK labels are now known to be unreliable, so these numbers are not a verdict on the checks.
- Owner's verdict: almost all images unusable. Wants manhwa/animated look, NOT hyper-realistic; positioning/staging beyond common sense. Specific defects: ancestral-tablet scene drawn as kneeling to living elders; elders must be distinct from each other and from the real elders; a second white-haired standing man beside the kneeler; Bai Ning Bing duplicated and off-description; hands drawn clasped as praying when the text has him checking his palms; demonic face on a child; blood carried over after reincarnation; face and clothes change every panel.

## 14. Re-plan (2026-12-06): generation quality first
- `docs/design/master_plan.md` section "Re-plan 2026-12-06" (7 items: style lock, cast by role, staging spec + ControlNet, body-state ledger, action vocabulary, continuity, then gates). Step 3 gate calibration paused. Owner reasoning: RI manhwa look was decent; other novels need tuning.

## 15. Re-plan item 3: panel staging_spec (2026-12-06, unmeasured on GPU)
- Added `scripts/ceiling/staging_spec.py` (`extract_staging_spec`, `render_staging_clause`, `staging_spec_enabled`) with `scripts/ceiling/test_staging_spec.py` (9 synthetic unit tests).
- Rule-based extraction of `relation`, `facing`, `formation`, `object_of_focus`, and `hands` with per-field `citations` and `solo`/`single` fallback; `render_staging_clause` emits a <= 15-token phrase.
- Wired OFF by default behind `ECHOTALES_STAGING_SPEC=1` in `scripts/ceiling/auto_panel_engine.py:assemble_zimage_prompt`. Not yet measured on rendered frames or ControlNet blocking.

## 16. Re-plan items 2 & 4: crowd_variety and body_state (2026-12-06, unwired, unmeasured on GPU)
- Added `scripts/ceiling/body_state.py` (`BodyStateLedger`, `extract_body_state`, `render_body_state_terms`, `body_state_enabled`) with `scripts/ceiling/test_body_state.py` (8 synthetic unit tests). Tracks `(character, epoch, scene)` blood, wounds, torn clothes, and age band with verbatim citations; clears on scene/epoch changes and emits positive/negative prompt terms (e.g. `adult, beard, demonic, fangs` in negative for teen/child).
- Added `scripts/ceiling/crowd_variety.py` (`describe_crowd_members`, `render_crowd_clause`, `crowd_variety_enabled`) with `scripts/ceiling/test_crowd_variety.py` (9 synthetic unit tests). Deterministically generates N distinct `(age, hair, beard, build, expression)` descriptors from a seed, respecting text/explicit group facts and never contradicting locked looks.
- Both modules are pure and unwired (no edits to `auto_panel_engine.py`): `body_state` plugs into `compile_autonomous_prompt` / `merge_fact_cues`, and `crowd_variety` plugs into `extract_canon_cast_traits` (`GROUP:{gid}`) / `compile_autonomous_prompt`.

## 17. Re-plan item 5: action_pose vocabulary (2026-12-06, unwired, unmeasured on GPU)
- Added `scripts/ceiling/action_pose.py` (`extract_action_pose`, `render_action_pose_terms`, `action_pose_enabled`) with `scripts/ceiling/test_action_pose.py` (16 synthetic unit tests, including owner defect G61).
- Maps generic hands (reusing `staging_spec.extract_staging_spec` for `hands` plus reaching and holding named objects), gaze (looking down, out of window, staring at someone), and posture (kneeling, kowtowing, standing, sitting at desk, lying) to <= 12-token positive clauses, negative terms, and trigger citations; unknown text returns empty.
- Pure and unwired (no edits to `auto_panel_engine.py`); plugs into `compile_autonomous_prompt` alongside `staging_clause` behind `ECHOTALES_ACTION_POSE=1`.

## 18. Re-plan item 1: style_lock (2026-12-06, measured on GPU, blind sheets pending owner)
- Added `scripts/ceiling/style_lock.py` (`STYLE_LOCK_ANCHOR`, `STYLE_LOCK_NEGATIVE_TERMS`, `scrub_realism_terms`, `apply_style_lock`, `style_lock_enabled`) with `scripts/ceiling/test_style_lock.py` (5 synthetic unit tests, `746e8a94`). Wired behind `ECHOTALES_STYLE_LOCK=1` (off by default) in `auto_panel_engine.py` (`compile_autonomous_prompt`, `build_anchor_portrait_prompt`) and `zimage_runner.py` (`RenderJob.negative_prompt`).
- Rendered 14 RI + 7 LotM sentinels x 3 seeds = 63 frames/arm (`OFF` baseline vs `ON` style lock; Z-Image-Turbo Q4_K_M, 9 steps, guidance 0, no NoobAI refine; RI `OFF` reused 42 identical `bakeoff` arm-A frames): `OFF` 24.51 s/shot mean (24.71 median), `ON` 25.23 s/shot mean (25.97 median), peak VRAM 5.63 GiB alloc / 7.26 GiB reserved both arms (`data/diagnostic/StyleLock_report.md`).
- Realism proxy (`flat_ratio < 0.72` and `quant_colors > 1800`): `OFF` `0/63` photoreal (`0/42` RI, `0/21` LotM), `ON` `0/63` photoreal (`0/42` RI, `0/21` LotM).
- Built 14 shuffled 3x3 blind sheets (`data/diagnostic/StyleLock_sheet_01.png`..`14.png`, 126 tiles `SL001`..`SL126`), `data/diagnostic/StyleLock_owner_form.md`, and `data/diagnostic/StyleLock_blind_key.json` (key unopened).


## 19. Blind adaptation analysis, RI ch1-3: frontier vs V7 vs P1 (2026-12-12, single judge, measured by eye)

Applied `docs/research/ADAPTATION_ANALYSIS_PROTOCOL.md` to ChatGPT (frontier), V7 comic pages and P1 webtoon strips, blind labels A/B/C re-randomised per chapter (key `data/scratch/analysis/blind_key.json`, opened after scoring); outputs in `data/eval/adaptation_analysis/RI/` (`SUMMARY.md`, `chN/{comprehension_key.json, panels.jsonl, chapter_scores.json, ANALYSIS.md}`). Mean over ch1-3 on the 10 dimensions: frontier 3.87, P1 2.47, V7 2.27 (V7 ch3 has modern suits and sunglasses). Probe accuracy does not separate them (24, 26, 24 of 30) because both local systems paste source sentences into captions. Local defects by severity-weighted share: same face, wrong age and outfit 27% (persona/appearance, plus the P1 adult-face style lead and appearance facts leaking between characters), wrong or anachronistic setting 24% (world/compiler; V7 panel prompts are bare prose with no style lead), static staging and invention 24% (director), verbatim lettering and clipped balloons 21%, renderer artifacts 3%. The frontier's weakness is invention (gender swap, clan name, living parents, an invented plot scene, softened menace), and it only clones bystanders, not leads. Top Stage 2 targets: short scene-state prompts with a world style lead, per-character identity codes with region masks, beat-importance shot planning, condensing speaker-aware lettering, and a KG-grounded invention check. Limits: blinding is weak (style identifies the source), one judge, rows grouped per page or strip segment, P1 strips viewed at reduced scale.

## 20. T1 short scene-state prompt on RI ch1: REJECTED (2026-12-12, GPU, one judge, sealed key)

- **Gate and result**: pre-registered in `data/eval/rnd2/RND2_PROGRESS.md`, numbers in `data/eval/rnd2/t1_short_scene_state.json`. Flag `ECHOTALES_SHORT_SCENE_STATE` (default off; `scripts/ceiling/short_scene_prompt.py`). Two attempts (CLIP 77 budget; budget 120) both failed: blind preference 3/12 and 0/12 for the variant (need 8), although extra_faces fell 22/40 -> 4/40 and 7/40. LotM sample not run (gate not passed).
- **The "bare prose, no style lead" premise was wrong for the harness**: the drawn prompt already started with the hand-written RI `WORLD_STYLE_LEAD` (`style_lock.resolve_style_anchor`); the bare sentence is only the caption in `panel_plan.jsonl`. The drawn prompt was never saved before; `prompts.jsonl` now is, per window.
- **Why the flags fell without a better picture**: the short prompt dropped crowd staging (8-face panels 12 -> 1 at budget 77, 7 faceless panels) so extra_faces measures fewer crowds, not better identity; the frozen metric also flags legitimate crowds. Identity codes had who/age/gender in only 24/40 panels (DB persona rows say `adult` for everyone; window cues rarely state age).
- **Defects found that are worth fixing separately**: (1) `extract_canon_cast_traits` reads `attribute` by `self_entity.id` but persona attributes are keyed by `persona.id` (join through `self_persona_binding`; done in `short_scene_prompt.persona_identity_rows`). (2) The planner writes the label as `subject_ref` (`Fang Yuan`) so cast lookup, cues and face anchors are empty for those panels (`resolve_subject_ref`). (3) The induced `world_setting_ri.json` says `tech_level: early_industrial_steam` and dress "jade skin armor"; as a prompt lead it produced iron chimneys and green armour on elders (v77). (4) The planner is not reproducible run to run even with seed 0 (0/40 captions equal across two runs on the same inputs), so paired image trials need the plan saved (`ECHOTALES_PLAN_DUMP` / `ECHOTALES_PLAN_FROM`).
- **Cost**: attempt 1 5,240 s, peak VRAM 7,867 MiB; attempt 2 4,599 s, 7,869 MiB (a first launch died at 519 s on a CUDA OOM when another process held 5.2 GiB). Panels: `data/novels/RI/panels/ch1/v76_t1-short-scene-state`, `v77_t1-budget120` (VERSIONS.md).
- **Keep the flag?** Keep the code (default off, unit-tested) only for `resolve_subject_ref` and the persona join; do not enable the short prompt.

## 21. T2 identity datapath fix on RI ch1: gate FAILED (2026-12-12, GPU render, one judge, sealed key)

- **Result**: `v78_identity-datapath-fix` vs `v75`: cast-cue coverage 81.8% strict (bar 90%), extra_faces 20/40 (bar 14), setting FAIL 4/40 (bar 2), blind preference 4/12 (bar 8). Numbers in `data/eval/rnd2/t2_identity_datapath.json`; gate row in `data/eval/rnd2/RND2_PROGRESS.md`.
- **Open defect**: `subject_ref` values like `clan head` (w06, w07) still do not resolve to a cast block, and subject_ref `fang_yuan` sometimes carries a `Gu Yue Clan Head` block (w04). The datapath fix stays committed (4550b3ef) but is not claimed as a quality win; no comic pages exported for v78.

## 22. Frontier fidelity, Q2 klein probe, Q3 epoch traits, Q1 lettering (2026-12-13)

- **Frontier dialogue fidelity** (`data/eval/frontier_fidelity/ocr_summary.json`, `ocr_all.json`, `ocr_ri_ch2_ch3.json`, `position_study.json`): knowledge-block evidence quotes match the EPUB 99% (RI ch1). Storyboard dialogue: exact 17%, fuzzy 29%. OCR of lettered image text: ch1 17.5% of lines closely match the book vs 2.2% for ch2+; no decline by chat position 2..7. Reading: the compact prompt and image-text rendering, not chapter load. Exploratory; OCR noise is not controlled. Tools: `scripts/eval/frontier_verify.py`, `frontier_extract_units.py`, `frontier_position_study.py`. Plan: `docs/research/FRONTIER_PROMPT_V2_PLAN.md`, not yet applied; the live drivers sleep until the approximately 23:30 IST image-cap reset. The gold driver stopped 2026-12-12 19:20 after 5 reopen failures at RI 70 / LotM 65 / ORV 65 chapters and was deliberately not restarted.
- **Q2 klein probe:** weights in `~/.cache/echotales/flux2-klein-4b` (11 GB, pinned revisions, text encoder pre-quantized to 4-bit in `encoder_bnb4/`). Smoke render with 1/2/3 references worked (about 18/27/39 s); the 2-reference image was a clean two-shot (single image, unscored). Full probe Q2a aborted on system swap (no images; `data/eval/rnd2/q2a_aborted`). Amendment A1 changed the rule to per-process swap (+256 MiB) and the probe id to Q2b. Q2b also aborted (process swap 336 MiB; about 15 GB swap already in use, RAM pressure from browser and editor). No Q2 verdict exists. Owner: close Brave and VS Code before the rerun.
- **Q3:** built `packages/core/src/echotales/core/epoch_traits.py` (prefix-causal age band and outfit per story time, with test), `scripts/eval/q3_label_sheet.py`, and the clan-head unique-descriptor fix in `scripts/ceiling/short_scene_prompt.py`. `auto_panel_engine.py --epoch-traits` is now an opt-in, default-off path with chapter-based position; flashback-safe position still needs a breakdown-producer field. The hop 10 leak fix and unbound marking of ambiguous descriptors remain open.
- **Q1 lettering condense** (commit `4ea7b6df`): the storyboard-level gate passed; the RI ch2 page-level check is done, and LotM checks remain open.
- **Codex model policy:** implementation uses the 6.1/6.2 series only; never astra. The config default may be stale, so always pass the approved `--model`.
- **Q2b klein probe COMPLETED (supersedes the aborted-Q2b bullet above; `data/eval/rnd2/q2b_klein_probe.json`, `q2b/`).** Launched inside `systemd-run --user --scope -p MemorySwapMax=0`, so the A1 per-process swap rule holds by construction (an unscoped rerun still aborted on process swap). Gate passed provisionally: klein two-shot 4/8, establishing 6/8, observed device VRAM peak 7637 MiB vs 7680 limit. Reference-free Z-Image controls on the same checklist: two-shot 7/8, establishing 3/8 (not comparable to the old 0/8, which used identity anchors). Single judge, not truly blind (engine identifiable by style). A second-judge attempt with two local VLMs (minicpm-v, qwen2.5vl:3b) was uninformative (agreement 16/32 and 20/32), so the verdict stays provisional; the 14-pair sentinel comparison needs a real second judge. Klein failures were pose/action adherence, not identity.
- **Q4 invented-fact scorer** (`scripts/eval/invented_facts.py`, `export_attested_facts.py`, `common_words.txt`; run `data/eval/q4/ri_ch1_3_first_run.json`), after fixing name false positives, unit-based rates and SFX exclusion: local is lower than ChatGPT on 3/3 chapters for names (0 vs 0.07-0.18) and unmatched dialogue (0.42-0.65 vs 0.85-1.0). Kinship is uninformative (the graph holds no kinship relations). ChatGPT ch2-3 numbers include OCR noise. The 5-of-6 win rule is not evaluated: it needs RI ch4-6, which await the ChatGPT redo after the ~23:30 IST image-cap reset.
- **Q2b is confounded (owner 2026-12-13):** the klein probe used RI anchor faces as references for invented modern characters, so identity and attire results are not meaningful; only pose, composition and setting adherence are. Rerun needs references generated from each test character's own description (rule in `NEXT_GOALS_2026-12-13.md`).
- **NEXT GOALS (2026-12-13, D87):** `docs/research/NEXT_GOALS_2026-12-13.md` supersedes the queue order: measure design and direction blind (M0), then B1 design bible, B2 renderer decision, B3 page-first director, B4 acting/mood, B5 genre presets; Q0/Q8 parked, Q5 dropped. Owner-only: a 20-pair taste calibration, a decision on ChatGPT terms (CDP driver and any reuse of outputs beyond evaluation).
- **Q1b step 1-2 built** (`scripts/eval/mine_page_decisions.py`, `scripts/eval/count_panels_cv.py`; outputs `data/eval/q1b/`): transcript headers give panels per page for only 21/48 RI, 2/12 LotM, 0 ORV pages, so layout is counted from the page images by a gutter-based CV counter (`--min-gutter 0.002`, set by eye on one RI ch2 page; real ChatGPT gutters are about 0.5% of page height). ChatGPT pages run roughly 3-6 panels (RI ch2 3.5, ch4 5.2, ORV ch4 5.9). NOT built: the exemplar bank, the retrieval into the director prompt, or the 5-metric gate; scene-type keys need per-page beat text, which stays private.
- **Frontier prompt v2 core** (`scripts/eval/frontier_prompt_v2.py`): builders, local quote verifier, locked-script hash, atomic staging. Not wired into the live drivers (phase routing, manifests, lettering).
- **Q1 LotM ch1 page check** (`data/eval/q1/page_level_lotm_ch1_ch2.json`): ch2 too: 35 slices off and on (no change, lettering already short). first LotM whole-chapter V7 render ran without RI anchors (30 panels, 47/47 letters mapped); 23 slices off vs 26 with `--condense-lettering`; one slice inspected, balloons stay in frame; defect: a split ends on a dangling `like` (not in the function-word list). ch2-3 not run.
- **Q3 first real-data run** (`data/eval/q3/ri_ch2_epoch_traits_first_run.json`): RI ch2 V7 render with `--epoch-traits`: 15/20 panels carry the main character's age band (baseline 0/24), correct for present-day scenes, wrong for the childhood flashback panel (chapter-position fallback). Prompts only; images and LotM not judged.
- **Q1 page-level** (`data/eval/q1/page_level_ri_ch2.json`): `pages --storyboard <V7 derived_storyboard.json> --images <panel dir> --condense-lettering` needs `<out>/chN_storyboard/` to exist first. Condensation turns walls of text into smaller in-frame balloons (24 -> 26 slices). A mid-phrase split defect was fixed in `packages/pipeline/src/echotales/pipeline/pages/condense.py` (balanced split, no dangling function words); the earlier `lettering.py` `_pieces` change does not affect the storyboard path. LotM ch1-3 page check NOT done: only 9 sentinel images exist for LotM ch1, and the V7 whole-chapter recipe uses cast anchors keyed to RI (`scripts/ceiling` picks.json), so a LotM V7 run needs LotM cast anchors and a world setting first (a multi-genre gap).
- **Process:** a Codex prompt that quoted novel lines was blocked by the privacy classifier and was resent with invented text. All Codex prompts use invented text only.


## Adapt workflow working-tree update (2026-12-13)

**Latest later-chapter plan-only result:** Guarded Qwen3:8B on a disposable chapter 199 database completed seven calls in 217,866 ms, at 6,170 MiB sampled peak of 8,188 MiB. The plan has 85 panels and 34 pages, covers 88/88 source blocks and 129 source lines, and independent `source_link_failures` is empty. Repairs made 22 authoritative speaker corrections and restored 21 narration spans as text-only panels. This supersedes the block-coverage failure below for source integrity. The subsequent audit still found `visual_names_absent=8`, `visual_repeat=6`, `emotion_missing=7`, `cast_outside_present=1`, `withheld_has_cast=1`, six unique shots and two anchor-order inversions. Prompt-budget logs continue to show dropped examples and, in some windows, the brief. No images were rendered; visual verification remains unverified, rendering is blocked by missing reviewed canon locks, and independent reviewer ballots remain absent.

**Post-cast-fix verification (2026-12-14):** Source-grounded dialogue repair covers per-letter speaker IDs, present multi-speaker panels, withheld speech, ambiguous names, narrator/SFX letters, and stale/off-scene cast entries. Exact-source-block narration is accepted only for a verbatim block with no parsed lines; setup repair avoids duplicates and stays within the cited scene, and later critic omission patches cannot drop it. Unsupported ledger environment details are not injected. In-memory replay on the saved chapter-199 board retained zero source-link failures and full source block/line coverage; `cast_outside_present` and `withheld_has_cast` each changed from 1 to 0. The current audit reports `emotion_missing=28`; older visual-audit counts above are not directly comparable to current `audit_v2` counters. Two fresh guarded Qwen3:8B attempts stopped at 1,370 MiB and 1,136 MiB available host RAM before writing a final board. Device sampling was about 6,079 MiB / 8,188 MiB and both zero-swap scopes reported no swap. Both traces hit the 3,000-token `LNarrationTagList` response cap; narration classification now batches 20 lines with deterministic fallback and has synthetic 45-line coverage, but still needs a completed real-model confirmation. No images were rendered; visual verification and the independent reviewer gate remain open. The full core/pipeline suite exited 0 before the final edge-case follow-up; afterward affected storyboard/source/quality/cast modules passed. Webview Jest passed 32 suites / 265 tests; Ruff and `git diff --check` passed.

**Earlier post-fix later-chapter status (superseded above):** Production repairs exact source-linked speaker IDs and restores missing speech or thought only under uniquely safe placement, otherwise failing closed instead of silently falling back. Bounded full-block narration restoration has 37 passing source-validation tests. The same disposable real later chapter reran guarded Qwen3:8B for about 4.4 minutes at about 6,170 MiB sampled peak of 8,188 MiB, but stopped with `missing source block coverage (1)`; no storyboard or render was produced. Prompt examples and, in some windows, the brief continue to be trimmed and logged. The tested CLI emits concise JSON without source text in stdout.

**Earlier real-novel later-chapter planning blocker (superseded above):** On a disposable local SQLite snapshot, chapter 199 guarded Qwen3:8b inference completed seven calls with zero model request failures in 265,605 ms, with 6,170 MiB sampled peak of 8,188 MiB and a 15 MiB baseline. No rendering was performed. Source-link validation rejected the generated board for 22 speaker mismatches, 22 missing speech/thought IDs and missing block coverage. The then-current fallback produced 129 extractive panels covering 88 blocks, all medium shots, with a 34-page plan; status was planned only and visual verification unverified. Prompt-budget audit logged dropped examples and, in some windows, the brief. This is a failure/blocker and supports no creative-quality conclusion.

**Follow-up synthetic high-quality smoke:** The sheet prompt specified “Single feminine-presenting person” from reader-visible `visual_presentation` provenance `source_row_id` 9 and reader-visible hair and outfit. Panel 0000 is an empty pond establishing shot; 0001 shows Mira finding the seed and 0002 handles action. Both Mira panels visibly show a female-presenting figure with black bob and blue coat, correcting the previous wrong male design and appearing more consistent. This one synthetic two-block story does not establish generalized consistency. Focused adaptation/design tests exited 0; lint and diff-check were clean. The full suite remains incomplete.

**2026-12-14 synthetic follow-up:** A one-case matched B2 pilot used the same reference, prompt, seed and 512×768 dimensions. Reference-conditioned Klein peaked at 4499 MiB in 40.88 s; anchored Z-Image peaked at 6965 MiB in 95.91 s. Receipts report Klein references and Z-Image `anchor_face` applied. The scorecard remains unverified with `pilot_under_30` and `calibrated_independent_ballots_missing`; no superiority conclusion follows.

The latest high-quality Qwen synthetic smoke preserved exact narration and used a scoped design sheet and one reference, CLIP embedding sessions, and comic and webtoon export. Per-beat actor repair inserted a cast panel before the later block, yielding three panels in source order with the actor present in action panels; output hashes remained stable after resume. Sampled peaks: renderer 5469 MiB, design sheet 4529 MiB, CLIP 1009 MiB, Qwen 6168 MiB. A visual spot-check suggests possible character or gender appearance inconsistency between the first two generated Mira images despite the scoped sheet. Quality and continuity remain unverified.

The uncommitted `adapt` CLI and Studio Pages panel add a separate storyboard-to-comic/webtoon workflow; they do not replace the older routes. The [adaptation guide](results/ADAPTATION_GUIDE.md) documents prerequisites, commands, source and visual verification, model integrity, zero-swap GPU admission, manifests and resume. Planning, stub rendering, sequence/design/spatial plans, source-linked lettering, bounded feedback and exports have corresponding synthetic tests in `packages/pipeline/tests/test_adapt*`, `test_studio_adapt.py`, `test_runtime_admission.py` and the related render and planning tests. Their presence is not a claim they were run in this documentation task, nor a release or quality claim.

Latest experimental changes add a guarded, versioned source-backed Qwen3-8B director, evidence-scoped design sheets for high-quality Klein, optional high-quality CLIP feedback, and eligible approved anchors for high-quality Z-Image. Spatial control maps remain disabled. Source block coverage is not proof of visual meaning, and no automatic judge establishes subject or artistic fidelity. The [adaptation benchmark guide](../scripts/eval/ADAPTATION_BENCHMARK.md) and [adaptation guide](results/ADAPTATION_GUIDE.md#review-and-evaluation) describe local review and calibration packets, the B2 pilot and scorecard protocols. Two independent judges were unavailable; the handoff is local only, no acceptance is recorded, and paired original portrait B2 remains unrun.

Further synthetic evidence: offline Qwen3-8B peaked at 6178 MiB; four source-linked Klein images peaked at 5465 MiB and had unchanged hashes after resume. Standalone real CLIP produced four 768-dimensional image embeddings at sampled peak 1029 MiB in 10.46 s (revision `32bd64288804d66eefd0ccbe215aa642df71cc41`). Local deterministic planning across five chapters and one 97-panel stub chapter plus resume succeeded. A high-quality two-image Qwen run covered source blocks but depicted no actor; it yields no valid conclusion on design or artistic fidelity. These results are not a production or quality acceptance.

Measured 2026-12-13 using `scripts/eval/render_admission.py`: one cold, unconditioned synthetic 512×512 scenery image per backend on RTX 4060 Laptop (8188 MiB), cap 7680 MiB, systemd `MemorySwapMax=0`, Hugging Face offline and competing CPU load. Klein: sampled device peak 4023 MiB, 37.599 s; Z-Image: 5467 MiB, 107.711 s. Sampling can miss transient peaks. Neither result establishes artistic quality, reference-conditioned capacity or end-to-end chapter performance. Check `git status` for the current uncommitted work; assess it and run appropriate tests before relying on it.

## Q2d (2026-12-13): klein panel renderer on real LotM ch1 prompts
`scripts/ceiling/klein_scene_render.py` (+ test, 7 passing) renders harness prompts with design-sheet references (max 2, drops recorded). 16/16 LotM ch1 panels rendered with one consistent protagonist (`data/eval/rnd2/q2d_klein_lotm_panels.json`, provisional, single judge). Next: blind two-judge compare vs V7 (`blind_pairs.py --both-orders`), then B2 decision. Run: `python -m scripts.ceiling.klein_scene_render --prompts P.jsonl --characters C.json --out DIR` under `systemd-run --user --scope -p MemorySwapMax=0`.

## Adaptation trace repair (2026-12-14)
Persist the actual executed request (including a bounded retry's prompt and seed) alongside each accepted receipt. Resume now validates that request against the original plan and receipt, restores it into `panel_plan.jsonl`, and restores the chapter retry budget from saved refinement records. This prevents a resumed manifest from describing an image with stale prompt/seed metadata or repeatedly spending the same retry budget. Synthetic regression plus adaptation/render integration tests pass; this does not validate rendered-image quality.

The panel plan now records an `execution_digest` distinct from its planned-request cache key. The adaptation compiler also turns declared `past`, `memory`, `lore`, `imagined`, `dream`, `symbolic` and `montage` storyboard decisions into protected renderer clauses; symbolic and montage clauses explicitly prohibit unsupported literal events or additions. Synthetic prompt-contract and shared panel-plan tests pass. These cues rely on the storyboard's layer/purpose being correct; they do not independently validate the director's decision or the rendered image.

Spatial blocking remains persisted but ControlNet remains disabled in automatic adaptation. The local worker loads ControlNet alongside Z-Image, while no isolated control comparison or measured combined-residency result proves it improves staging under the 7,680 MiB ceiling. Do not enable it by default until the paired image-quality and full device-memory gates pass.

Text-only storyboard panels now bypass renderer dispatch and are recorded with `composed` provenance; their source-linked letters still pass through the deterministic comic/webtoon compositor. This avoids loading/running diffusion for cards with no intended art. Synthetic test verifies no renderer call, both exports and source-span receipts.

Automatic Qwen storyboard generation now has a 60-second isolated-server handshake deadline, a 30-minute per-chapter inference deadline and bounded worker cleanup. On timeout, the parent gracefully stops the verified isolated Ollama process group first, waits up to ten seconds before escalating that group, gives the worker up to 30 seconds to unwind, and then escalates worker termination with bounded joins. Synthetic lifecycle tests cover timeout, TERM/KILL ordering and bounded escalation; CLI/adaptation tests pass. Actual model latency remains hardware- and chapter-dependent.

Automatic Qwen storyboard cache reuse now also requires the exact pinned Ollama digest and Q4_K_M quantization in addition to the behavior version and production-safe marker. Generator metadata records those values; old caches without them are regenerated. Tests cover exact match and digest mismatch. Explicit `--storyboard` remains available after source verification.

The source-safe storyboard path now uses a distinct disclosure-limited system prompt. The ordinary director system prompt states that it knows the whole novel, which contradicted the production path's removal of future cards and lookahead; the safe prompt instead limits the model to the passage and cited prior-source excerpts, and instructs it to preserve report/belief/memory/dream/hypothesis status. Prompt and behavior versions advanced to `sb-7` / `source-fidelity-5`, invalidating stale automatic caches. Context-memory, director, and cache/CLI tests pass; this does not prove the model always follows the rule.

## Factual visual audit integration (2026-12-14)

After local renders are complete and renderer workers are unloaded, adaptation may run a separate isolated `granite3.2-vision:2b` factual checklist against accepted images. It requires the exact pinned Q4_K_M tag/digest, a verified zero-swap GPU session, and full Ollama GPU residency; no CPU model offload or hosted endpoint is used. Expectations are limited to cast count and, when available, source-fact-backed hair/outfit colour families. The checklist emits observations and mismatches into the manifest, sequence plan and Studio exports, but does not yet trigger automatic rerenders. Missing expectations skip the check; failed admission or inference is reported as unavailable. A synthetic production-scope smoke passed on 2026-12-14: expected one foreground figure, received one person / foreground visible / brown hair / blue outfit, sampled 4,034 MiB peak VRAM from 15 MiB baseline, and used the pinned digest under `MemorySwapMax=0`. This validates the local execution path only, not real-art calibration or adaptation quality. `visual_verification` remains `unverified`; this VLM is not calibrated as an identity or artistic-quality judge.

Real adaptation also refuses to run while actionable source/speaker corrections remain unapplied. CLI and Studio jobs pass their project-specific corrections log path to the adaptation worker; direct CLI runs default to `data/corrections/<db-name>.jsonl`. Non-actionable flags do not block. The user must apply pending decisions, rebuild and relock the canon before a real render, so the locked graph and rendered dialogue stay aligned.

The refusal is at `adapt_board` immediately after the existing stale-build/locked-canon gate and before renderer admission or loading. It checks `CorrectionLog.summary().pending_actionable`, so flags remain visible without preventing production. The Studio's server-chosen corrections path is forwarded by the job worker as `--corrections`; callers cannot select a path through the HTTP request. Tests verify actionable corrections block, flags do not, and Studio subprocesses preserve the configured path.

The current broad core/pipeline suite reached completion with one live-server fixture setup timeout (`test_project_busy_code` timed out while the fixture POSTed `/api/projects`). That case passed on two isolated retries, and the three related webview errors/IDs/jobs modules passed together on a subsequent run. Treat the broad run as one transient test error, not as a fully clean suite; the touched adaptation/source-validation suites and lint checks did pass.

## Protected disclosure context (2026-12-14)

Production-safe storyboard memory is now passed as a distinct mandatory `context_memory` prompt field rather than an optional generic `brief`. The ordinary future-oriented brief remains optional on the non-safe path. If the total prompt cannot fit with source text, rules and retrieved context intact, the director's existing post-assembly budget check rejects the window; it will not silently omit retrieved prior context. A prompt-assembly regression confirms protected memory survives even an impossible budget, leaving the caller to fail explicitly.

That explicit budget refusal now enters the existing bounded recursive bisection path instead of aborting the whole chapter. Windows that are still too large below the six-block split threshold use the deterministic extractive panel fallback, with a distinct `prompt_budget_fallback` audit event and no false LLM call/failure count. This preserves source lines while exposing that creative planning was unavailable.

## Source-block repair follow-up (2026-12-14)

The first real Qwen3:8B production-safe plan-only run on RI chapter 199 failed source coverage after narration recovery because exact parsed narration blocks 60 and 61 fell inside an existing panel's source-block interval. `storyboard/source_validation.py` now has a narrow additional repair: it may place complete narration into that panel only if there is exactly one ordinary spanning panel, its entire lettering has unique exact source citations with valid source-kind and speaker attribution, the cited lines run in source order with anchors on both sides, and surrounding panel anchors establish that the panel itself is correctly positioned. It extends that panel's source-block coverage and records `restore_narration_in_spanning_panel`; ambiguous or flagged cases still fail closed. Focused synthetic tests cover the positive and reversed-citation cases.

The next disposable RI chapter-199 plan-only run completed with Qwen3:8B Q4_K_M in a `MemorySwapMax=0` systemd user scope. It reported `source_verification=verified`, 68 panels, and 29 pages, with complete block coverage 0–87. The observed run restored several exact narration blocks as separate text-only panels; it did not exercise the new spanning-panel branch, so that branch's evidence remains synthetic. No images were rendered and visual verification remains unverified. The disposable SQLite backup and generated plan stayed under `/dev/shm`.

The full focused `test_storyboard_source_validation.py` and `test_storyboard_production.py` suites passed (45 tests), along with Ruff and `git diff --check`, before adding one final surrounding-panel-order guard and its bounded diagnostic receipt to the spanning-panel branch. The shell sandbox then repeatedly failed to mount the workspace (`.agents` mount quota exceeded); command execution recovered on the following continuation, where the new guard was verified. The user-authorized AGY marketplace/plugin commands then confirmed the marketplace and installed plugin. AGY CLI 1.5.19 required Google OAuth; the noninteractive read-only review timed out before authentication, so no AGY findings were returned. Its prompt contained only sanitized implementation details and synthetic metrics; it did not receive repository access or novel text.

The command sandbox recovered on the next continuation. The final surrounding-panel-order guard compiled, and the complete `packages/pipeline/tests` suite exited 0 (the quiet output reported 1 expected xfail and 3 skips); focused source-validation/production tests, Ruff, and diff checks also exited 0. A local reviewer calibration packet was generated from 20 synthetic geometric comparisons and persisted under `data/eval/local_review/echotales-review-calibration-2026-12-14/`; the sealed answer key remains in its 0700 `sealed/` directory. `/tmp` has a per-user quota and was full, so the packet was generated in `/dev/shm` before copying into the workspace.

## Spatial-control dispatch probe (2026-12-14)

An independent integration audit found the production adaptation path had kept `plan_spatial(..., enable_control=False)` and discarded renderer conditioning. A same-prompt/same-seed synthetic two-actor Z-Image pair now verifies the local capability: the no-control and control images were both rendered, the latter receipt reported `controlnet`, total sampled device peak was 7,327/8,188 MiB under `MemorySwapMax=0`, and the pair took 117.92 s. Initial loading failed because the worker omitted the lite-union checkpoint config. Reusing the existing P3 config (`control_layers_places=[0,2,4]`, refiner places `[0,1]`, `control_in_dim=33`, `add_control_noise_refiner="control_noise_refiner"`) fixed it; ControlNet-only load peaked at 2,129 MiB.

The output pair is saved under `data/eval/local_review/zimage-spatial-control-smoke-v2-2026-12-14/`. In visual inspection, the unconditioned result retained the prompted full-body framing while the controlled result cropped the actors closer. This is one unblinded synthetic case, not a quality verdict, but it shows a real framing risk. Therefore spatial ControlNet remains disabled in the default production adaptation path until a broader blind paired test supports it. The unified renderer still verifies actual control consumption for explicit experimental requests. ControlNet loader warnings and the 7,680 MiB sampled ceiling are not a hard device-level limit; the comparison does not prove transient VRAM stayed below that cap.

## Studio factual-check visibility (2026-12-14)

The adaptation export API now reports factual-check row, checklist-mismatch, and abstention counts from the manifest. Studio distinguishes `checked`, `unavailable`, `skipped`, and `not run`; a checked result explicitly says it is not identity or artistic verification. The backend export-list tests pass, and the full webview Jest suite passes 32 suites / 266 tests. This makes advisory mismatch states visible but does not trigger automatic rerenders.

## Blind comparison packet usability (2026-12-14)

The local exploratory `scripts/eval/review_packet.py` now accepts an optional bounded shared scene context shown identically for both swapped presentations, with safe DOM text rendering, and collects source fidelity separately from design, direction and overall preference. The existing swapped-order blind-pair scorer now accepts the fidelity axis, so these ballots can be scored without a custom incompatible scoring path. The packet and scorer tests pass, including context injection escaping, context-size rejection, and candidate mapping across swapped fidelity ballots; Ruff and diff checks pass. This does not establish evaluator calibration or release quality; no real reviewer ballots or quality claims were added.

## Renderer provenance in panel receipts (2026-12-14)

Every unified renderer receipt now records the configured model identity, pinned file hashes (Z-Image) or upstream pinned revisions and quantization (Klein), declared steps/guidance/token limit, prompt character count, per-image generation duration, and worker-reported token/context stats. Klein now emits the actual checked prompt-token count and per-image timing; Z-Image's existing per-image worker stats are retained in receipts. The adaptation manifest now retains the selected renderer's file-integrity preflight result, and resume rejects legacy receipts without the new renderer/context trace. `production_scorecard.py` checks the pinned-file set, preflight success and per-panel renderer/context trace; malformed trace data returns unverified instead of raising. These remain local integrity/runtime evidence, not a cryptographic signature or an artistic-quality judgment. Focused renderer, adaptation integration and scorecard suites pass, including malformed nested receipt handling, with Ruff and diff checks.

## Director decision information-flow follow-up (2026-12-14)

The storyboard's model-authored `shot_reason` was stored on `Panel` but was dropped by sequence serialization and renderer compilation. It now appears in the sequence plan and decision trace, is preserved as a protected renderer clause, and is covered by a prompt-receipt integration test. The same pass carries `match_cut_anchor` and compiles `foreshadow` / `curiosity` labels into bounded instructions that emphasize only attested clues without drawing future outcomes or inventing explanations. Sequence, adaptation, director and storyboard suites pass (one expected skip), with Ruff and diff checks. This repairs a known information-flow loss; it does not independently validate the director's creative rationale.

The sequence's contextual `reported`, `hypothetical`, `abstract_mechanics`, `strategy`, `history`, `parallel_cut`, `crosscut`, and `diagram` modality labels now compile into explicit image-treatment guidance. Exact diagram labels/graphs remain in source-linked lettering; diffusion is explicitly told not to fabricate them. An end-to-end prompt test verifies report, hypothetical and ability-mechanics cues arrive intact. Adaptation, sequence and production storyboard tests pass, with Ruff and diff checks. These cues improve execution of an existing modality decision; they do not yet provide learned modality classification or structured diagram extraction.

The sequence planner's existing joint shot/page beam search now gives a bounded preference to opening a fresh page on declared hero/reveal beats, especially after an attested foreshadow/curiosity beat. The resulting `page_plan` records ordered panel IDs, focus, opening rationale, silent panels, scene IDs and closing hooks while preserving the compositor's existing `pages` index contract. A synthetic setup-to-foreshadow-to-reveal test verifies the page-turn intent; sequence, adaptation and export suites pass with Ruff and diff checks. This is a directing prior, not a learned page-layout policy or human-validated pacing result.

## Atomic panel publication (2026-12-14)

Unified renderer output now stages each image in a unique temporary file beside its destination, syncs the completed file, and atomically replaces the destination. Write, file-sync and replace failure injection verifies that a previous accepted asset survives and temporary files are removed. The renderer adapter suite passes 14 tests. This provides atomic visibility and protection against interrupted writes; directory-entry durability across power failure is not yet guaranteed. AGY authentication succeeded in a prior sanitized review; CLI invocation requires sandbox escalation for its local socket and user authentication/log files.

## Resume feedback replay verification (2026-12-14)

Correction to the session's earlier diagnosis: starting resume with an empty observation list is intentional causal replay, not evidence of missing feedback. Each batch reconstructs cheap deterministic pixel observations from hash-validated cached images before the next batch is planned. Preloading all saved observations incorrectly leaks later image history into earlier planning and cache keys; that attempted change was removed. A five-panel/two-batch integration test verifies zero renderer dispatch on resume, identical panel-plan bytes, and identical ordered observed image hashes. All 20 adaptation integration tests and focused Ruff checks pass. AGY independently reviewed the sanitized algorithm and recommended the same causal replay approach. This verifies deterministic pixel-feedback replay, not semantic visual understanding or cross-chapter audience memory.

Adaptation JSON/text persistence now uses unique same-directory staging files with file fsync, atomic replace and directory fsync. Failure injection verifies old state survives pre-publication failure, while directory-sync failure raises after complete new state is published. Rendered image publication also now includes directory fsync, superseding the earlier directory-durability limitation above. Hard process termination can still leave hidden staging files; they are not accepted assets.

## Current real-render admission recheck (2026-12-14)

With sandbox escalation, actual GPU and Ollama access work; earlier driver/socket failures were environmental restrictions. The existing `render_admission.py` Z-Image harness completed under a `MemorySwapMax=0` user scope. Report and synthetic scenery are in `data/eval/local_review/zimage-durable-receipt-2026-12-14/`. Device total 8,188 MiB, baseline 15 MiB, sampled peak 5,467 MiB; cold render 120.712 s, generation 12.017 s, checked chat-template tokens 25, one prompt chunk. Receipt image digest independently matches disk bytes and protected clauses are present. Visual inspection shows the requested lake, wooded shore and mountain under blue sky; the synthetic prompt did not request manhwa style. This validates the current real render/receipt/publication path, not anchored character consistency, adaptation quality, or absence of unsampled VRAM transients. Encoder loading emitted a non-writable NumPy-array warning; no failure occurred.

The matching Klein admission recheck also completed (`data/eval/local_review/klein-durable-receipt-2026-12-14/`): 4,023 MiB sampled device peak from 15 MiB baseline, 31.965 s cold render, 4.070 s generation, 29 checked template tokens. Image digest matches disk bytes; visual inspection shows the requested mountain lake, pine shore and blue sky. This reference-free single scenery case compares runtime only; it cannot establish renderer superiority for adaptation. Inspection also confirms `scripts/eval/adaptation_b2.py` explicitly restricts cases to one character and one matched reference. It cannot cover the required multi-character B2 comparison. The current Z-Image anchor implementation refuses ambiguous/multiple generated people rather than silently applying one face reference to multiple characters; faithful multi-person reference conditioning remains a production limitation to resolve before broad routing claims.

## Two-actor execution probe (2026-12-14)

`render_admission.py` now accepts explicit prompt, uint32 seed and protected clauses. A synthetic Klein manhwa envelope-handoff probe completed under a no-swap scope at sampled 4,023 MiB device peak and 63.769 s cold runtime. Art, receipt and exploratory inspection are under `data/eval/local_review/klein-two-actor-2026-12-14/`. Direct unblinded inspection finds both foreground actors, requested left/right arrangement, hair/clothing cues, full-body framing and visible envelope handoff. A background bystander is present; the prompt permits at least two characters. Whether the envelope is sealed is unverifiable. No character references were used; this one seed establishes neither identity consistency nor renderer superiority. Production multi-character prompts now protect an explicit minimum cast count; an integration test confirms names/count survive dispatched prompt and receipt. GPU worker cleanup now has bounded joins and terminate/kill escalation. The adaptation integration suite passes 22 tests.

## Production reference-conditioned pose-change probe (2026-12-14)

The unified Klein worker consumed the prior synthetic two-actor image as one combined reference for a new seated bench scene. Report, image and unblinded inspection: `data/eval/local_review/klein-two-actor-reference-2026-12-14/`. Runtime completed under no-swap scope with 4,241 MiB sampled device peak, 63.170 s cold runtime, and a receipt attesting reference consumption and exact reference SHA-256. Inspection finds recognizable hair/clothing, station continuity and both figures seated. Requested side-by-side blocking and both looking down failed: they remain oriented toward each other and largely retain the earlier handoff composition. This is a concrete execution limitation despite reference consistency, not a successful overall staging result. One combined reference and one seed cannot identify whether separate references or weaker conditioning would solve it. No renderer routing/promotion changed.

The bounded seated-scene control completed with identical prompt and seed 72 but no image reference (`data/eval/local_review/klein-two-actor-seated-control-2026-12-14/`): 4,023 MiB sampled peak and 43.892 s cold runtime. Direct unblinded inspection finds side-by-side seated arrangement and both looking down, whereas the reference-conditioned arm retained the earlier facing/handoff arrangement. The unchanged prompt includes a reference instruction even in the control, so this is a narrow conditioning ablation, not a clean general benchmark. This one pair supports a specific risk: whole-scene references may preserve unwanted blocking. Existing character-sheet references should remain the default identity-conditioning source; previous scene images belong in sequence observation/context unless scene-reference conditioning is explicitly selected and tested. No production routing rule was inferred from this pair.

## Factual observer failed real-art cast-count sentinel (2026-12-14)

The pinned Granite vision audit ran on the three synthetic Klein two-foreground-person outputs, under a no-swap scope at 4,042 MiB sampled device peak. It answered `people=1` on all three, falsely reporting checklist mismatches. Direct image inspection shows two foreground people in every case (and a background bystander in two). Results: `data/eval/local_review/klein-cast-observer-2026-12-14.json`. This is negative calibration evidence, superseding confidence from the earlier single-person execution smoke. Runtime audit results now explicitly carry `calibration_status=failed_multi_person_sentinel`, `automatic_correction_authorized=false`, and the documented limitation. No automatic rerendering is authorized by this observer; identity/artistic judgment remain unverified. Seven runtime vision-audit tests and Ruff pass. Do not treat its cast-count mismatches as objective ground truth or solve this by merely renaming/re-prompting the judge without independent calibration.

## Independent native-CPU person-detection signal (2026-12-14)

Reused the existing `render/anchor.py::detect_persons` ONNX detector with cached weights and `CPUExecutionProvider` on the same three Klein outputs. Counts were 3, 2, 2, versus Granite's 1, 1, 1; all three detections cover both foreground figures. It missed the small background bystander in the reference-conditioned image, so this does not validate exact total-person counting. Boxes, thresholds and image hashes are saved in `data/eval/local_review/klein-person-detector-2026-12-14.json`. No GPU model offload was involved: this is the existing native-CPU detector. It remains exploratory, with no acceptance/retry policy promotion on three related images. This is an independent count signal, not identity matching or artistic judgment.

The independent person detector is now retained in production factual-audit rows as a separate advisory `person_detector` observation (count, boxes, image SHA-256, model path, CPU backend, threshold and explicit no-automatic-correction status). A fresh integrated run reproduced VLM counts 1/1/1 versus detector counts 3/2/2 on the three synthetic images, with 4,042 MiB sampled GPU peak. Full integrated evidence is in `data/eval/local_review/klein-cast-observer-2026-12-14.json`. Studio export metadata now carries the VLM calibration failure, and the UI shows independent-review wording instead of generic mismatch counts for that state; direct UI coverage passes. The VLM adapter also rejects malformed field types rather than coercing strings or invented defaults into observations (26 vision tests pass). This integration preserves disagreement; it does not promote the detector to ground truth or fix the absent calibrated semantic critic.

## Broad regression verification (2026-12-14)

Current core + pipeline suite completed: **4,140 passed, 3 skipped, 1 expected xfail, 2 deprecation warnings**, exit 0, 371.50 s. Command: `TMPDIR=/dev/shm ECHOTALES_LLM_MODE=stub .venv/bin/python -m pytest packages/core/tests packages/pipeline/tests -q -o addopts='' -p no:cacheprovider --tb=short`. Log currently at `/dev/shm/echotales-completion-regression.log` (volatile storage). The first attempt using default temporary storage ended with disk-quota exhaustion and pytest INTERNALERROR; its 752 failures/273 errors are not a valid regression verdict. The successful rerun preserved all existing files and used available shared-memory temp storage. This covers core/pipeline stub tests, including integration contracts, not the research suite, full webview suite, real-novel visual quality, reviewer agreement, or frontier parity. Real renderer and observer probes are documented separately above.

Full webview regression also passed after the calibration-status UI change: **32 suites, 266 tests**, 7.797 s, exit 0 (`CI=true TMPDIR=/dev/shm npm test -- --watchAll=false --runInBand`). Log: `/dev/shm/echotales-webview-regression.log` (volatile). Legacy `_pages_from_storyboard` still supports custom style tables, supplied images, character looks, reference generation, LoRAs and sentinel filtering; redirecting it straight to `adapt_board` would discard contracts and has not been done. Its retirement requires explicit compatibility mapping and caller tests, not a blind redirect.

## Durable design-asset generation trace (2026-12-14)

Design-sheet generation now protects every appearance/design prompt clause and rejects incomplete coverage or wrong renderer identity in receipts. Cache keys include the renderer's pinned identity/settings, and cached sheets require a matching image hash, prompt, seed, renderer and protected-coverage receipt. Receipt sidecars are exposed as `receipt_path` and published before the visual-asset manifest; both use the shared durable atomic writer in `pipeline/persistence.py`, also reused by adaptation metadata. Missing, malformed or tampered receipt sidecars force regeneration. A tampered-digest test confirms that path. The focused design/adaptation suites pass 27 tests using `TMPDIR=/dev/shm`. These later changes postdate the recorded full 4,140-test run; do not treat that earlier broad run as verification of subsequent edits.

## Persisted chapter visual timeline (2026-12-14)

Completed adaptation runs now write `visual_timeline.json` and bind its file digest in the manifest. `storyboard/visual_timeline.py` builds ordered records from accepted image receipts and hash-matched pixel observations, retaining thumbnails/descriptors, scene/panel identifiers, source-block disclosure positions and verified lettering span IDs. Intended shots/acting/lighting are explicitly separated from measurements; semantic visual claims remain empty/unverified. A mutated accepted image aborts timeline construction instead of silently becoming memory. Focused integration coverage checks image bindings, disclosure metadata, absence of promoted cast claims, and changed-image rejection (22 tests pass). This is a production-wired chapter memory artifact; semantic summarization, arc aggregation and disclosure-filtered cross-chapter retrieval remain unfinished. Do not mistake the artifact alone for complete hierarchical visual memory.

## Integrated local mini-chapter with timeline and resume (2026-12-14)

A real Qwen3:8B/high-quality Klein run completed on the original synthetic smoke fixture at `data/eval/local_review/integrated-timeline-2026-12-14/run-layhzq_w/`: three panels, one generated character sheet, comic and webtoon PNG/CBZ exports, source verification and a hash-validated visual timeline. Rendering sampled peak 5,469 MiB (18 MiB baseline). The smoke harness initially failed only after rendering because it expected exports in CLI stdout; it now reads the authoritative manifest and validates timeline digest/order. Existing assets were inspected without rerendering. A separate guarded resume verified identical panel records, attempts log and rendering GPU sessions; evidence is `resume_validation.json` in the fixture root. This is a mini-chapter workflow test, not representative novel evaluation.

Direct unblinded page inspection fails the broader visual-quality expectation: oversized opening portrait, face/coat variation across panels, weak seed-discovery action. The workflow's completion/source checks do not establish artistic success. Comic page: `novels/smoke-lantern/adaptations/ch1/v1/comic/0001.png` under the fixture. These failures motivate reference/design consistency and framing adherence work; no release-quality or frontier-parity claim follows.

## Contextual opening and sequence-choice correction (2026-12-14)

The prior synthetic mini-chapter exposed fixed cold-open insertion/reshaping and a three-identical-shot repair in `storyboard/validators.py`, plus a two-shot streak repair in `storyboard/critic.py` and expression-streak editing in `storyboard/qa_audits.py`. Production-safe storyboard generation now treats the opening as a contextual choice, reports no mandatory cold-open violations, preserves intentional shot/expression repetition, and uses prompt version `sb-8`. Legacy callers keep their old default behavior for compatibility. Added direct repair tests and exercised the full production-safe builder.

A fresh Qwen3:8B Q4_K_M + FLUX.2 klein 4B preview run on the invented two-paragraph smoke fixture completed, exported both comic and webtoon formats, and passed deterministic resume (`data/eval/local_review/contextual-opening-2026-12-14/run-m9m7cn9b/`). The director made a source-grounded pond/seed cold open, then revealed Mira in the next frame; this was no longer the old invented extreme-close portrait. The generated landscape frame reads as an establishing wide image despite the model's inconsistent `shot=medium` field, so shot-reason/framing agreement remains an open compiler/director issue. The run had four panels including the source-grounded active-subject insertion; the “found seed” action is staged across the landscape and reveal rather than conveyed by a single image. Panel images are real and inspectable, but the harness leaves visual verification `unverified`; no artistic pass is claimed.

Same-run objective trace: Qwen generation 10.517 s, sampled peak 6,168/8,188 MiB (15 MiB baseline); the two renderer sessions peaked at 5,469 and 4,551 MiB; `MemorySwapMax=0`. Qwen selected no design sheets at preview quality, so references were absent. Unblinded inspection finds the first two panels coherent enough as a location-to-character reveal, but Mira's hair changes from a short bob to long hair between later panels. This is direct evidence that contextual opening repair did not solve character consistency, and that preview mode without design references is not a character-continuity demonstration. The generated images and receipts are local synthetic artifacts only.

Focused validation after the fix: 70 storyboard opening/director/context/v2 tests passed, 1 skipped; Ruff passed. The complete core/pipeline suite previously passed 4,140 tests before this latest change, so it is not evidence for all current edits. Next work should address the measured `shot_reason` to actual framing contract and within-chapter identity continuity, then run later-chapter and multi-novel coverage; external blind reviewers and real-novel quality evaluation are still outstanding.

AGY's sanitized independent review also found legacy shot-variety and chapter-framing mutations in `render/panels.py` and `render/storyboard_director.py`. I verified those are separate legacy P1 rendering paths; `adapt_board` compiles its own sequence directly and does not call those functions. This is evidence that P1/P2 consolidation remains incomplete, not evidence that the current P2 run's panel decisions were mutated there. Preserve those callers until their compatibility contracts are mapped, then merge or retire them with regression coverage.

## Design-reference disclosure safeguard (2026-12-14)

The first real high-quality synthetic run with an early `gender-ambiguous` sheet showed the image model rendered it as masculine-presenting and the same reference overrode later source evidence for feminine presentation. That was a concrete failure of the provisional-reference fallback. The generator now scans only the chapter's structured, source-bounded concepts to find whether a character's presentation becomes explicitly known later. If so, it defers the character sheet to the first known disclosure cutoff; earlier panels receive no future-derived reference. If presentation remains unknown throughout the chapter, a gender-ambiguous sheet may be generated and is explicitly marked provisional; its source facts exclude presentation claims and its creative completion remains separate metadata. Reference selection also rejects any registered provisional sheet once that panel's cutoff has a known presentation for the same body, while allowing the sheet at earlier cutoffs.

Verification on a fresh local Qwen3:8B + Klein high-quality synthetic run is in `data/eval/local_review/disclosed-design-reference-2026-12-14/run-nuqckdtx/`. Only the later `known` sheet was generated and used; earlier panels have no reference, while the later panel's receipt confirms exact reference path/hash consumption. The run completed comic/webtoon export and resume validation, with renderer peak 5,469/8,188 MiB and embedding peak 1,009/8,188 MiB. Unblinded inspection shows the later reference-conditioned images consistently feminine-presenting with black hair and blue coat; this remains one synthetic case. No claim is made that identity consistency is solved across novels, outfits, or long chapter sequences.

AGY performed a narrow, synthetic-only check of the previously failing provisional-sheet test; I independently reran the full design/reference/adaptation integration subset after the cutoff filter: 29 passed, Ruff clean. Tests verify the same provisional asset is reusable before disclosure and rejected afterward. Earlier broad core/pipeline run (4,144 passed) predates this design-reference policy change and does not cover it.

## Local image runtime admission (2026-12-15)

Legacy image engines whose only supported path uses CPU model offload now refuse before importing/loading those pipelines. NoobAI text-to-image uses the existing GPU-only worker and retains its measured quality prefix and 35-step/7-guidance recipe; unsupported img2img/IP-Adapter requests fail closed. Production compiled renders run in a short-lived process under `gpu_session`, using a verified zero-swap cgroup or a `systemd-run --user --scope -p MemorySwapMax=0` child. Sampled device peaks and zero-swap status are added to per-image run stats; the 100 ms device monitor is detection, not a hardware VRAM quota. Reference, LoRA, location-plate and control-image paths are no longer silently dropped when missing. No real GPU run was possible in this session (`nvidia-smi` is inaccessible); 63 focused runtime/render tests passed before the final worker-seam fix, and the post-fix subset (21 tests) passed. A broad core/pipeline run reached 3,778 passed but was interrupted at 88%; loopback fixtures also require unsandboxed local sockets. The pre-existing lint ratchet baseline was stale: the parent `eed1d763` measured 243 Ruff and 1,276 mypy findings, matching the post-change counts. Baselines were refreshed to those parent counts and both ratchet checks now pass.

## Roadmap completion & agent review handoff (2026-12-17)

Completed the remaining actionable engineering items from Astra's Codex blueprint (`01a27018-7aef-7f02-a874-0086d5be949f`):
- **CI & optional-dependency guards (`3d0c61ba`):** Fixed all 16 Python CI failures (`SDXLEngine.generate` offload refusal before `import torch`, optional `cv2`/`spacy`/`torch`/`torchaudio`/`huggingface_hub` and missing-DB guards); both Python and Webview GitHub Actions CI are green.
- **`shot_reason` ↔ `shot` reconciliation (`6fe3ef54`):** `storyboard/sequence.py` reconciles explicit framing intent in `shot_reason` with `panel.shot` and logs the change in `decision_trace`.
- **Phase 2.5 deterministic infographics:** `pages/infographics.py` (`extract_structured_graphic`, `render_infographic_card`) wired into `pages/adapt_export.py` for structured `relation_graph`, `timeline`, and `stat_table` cards without fabricating data.
- **Phase 5.1 cross-chapter arc visual memory:** `storyboard/visual_timeline.py` (`build_arc_visual_memory`, `retrieve_visual_history`) enforces strict `(chapter, block)` disclosure filtering and is wired into `adaptation.py`.
- **Phase 4.2/4.6 Klein multi-actor scoped references:** `adaptation.py` (`_klein_scoped_references`, `_klein_references_valid`) scopes multi-actor Klein references to `panel.cast` provenance and verifies hashes.
- **Phase 8A `AudioPerformancePlan`:** `voice/performance_plan.py` (`build_audio_performance_plan`) projects all 10 performance-plan fields and writes `performance_plan.json` in `voice/runner.py::render_novel`.
- **Verified post-final-edit:** `4,233 passed, 3 skipped, 1 xfailed` (`packages/core/tests` + `packages/pipeline/tests`), `34 suites / 274 tests passed` (`webview`), `core` import boundary clean, Ruff/lint ratchet clean. Full decision log and review guide: [`docs/results/PRODUCTION_COMPLETION_HANDOFF.md`](results/PRODUCTION_COMPLETION_HANDOFF.md).

## Production completion review correction (2026-12-17)

The original Astra blueprint was reviewed directly, including its release gates and Phase 0–8A requirements. The earlier completion handoff overstates completion: the four listed human/environment blockers are not the only open acceptance requirements. Current status is **limited draft**, with no newly established frontier parity or full production acceptance.

See `docs/results/PRODUCTION_COMPLETION_REVIEW.md` for concrete defects and fixes, and `docs/results/COMIC_RELEASE_SCORECARD.md` for remaining acceptance evidence. The blueprint's architecture, contract, model matrix, component ledger and quality-ceiling documentation now exist at their specified paths. Real six-chapter and sequential-run evidence, final model/config freeze, independent B1/B2/B3 ballots and once-only unseen evaluation remain open. Optional learned extensions and the failed semantic observer remain unpromoted.

## Externalized reasoning focus and review closure (2026-12-18)

The six findings against `69514b4f` have implementation fixes and targeted regression coverage. Details: `docs/results/PRODUCTION_REVIEW_FIXES_2026-12-18.md`. An original Qwen3 8B + Z-Image mini-chapter completed comic/webtoon export and resume under zero-swap admission (sampled peaks 6,168 / 7,027 MiB). Visual inspection still found source/pixel errors; this is operational evidence, not proof of achieved artistic parity. A same-renderer source-only comparison harness now freezes dispatch and conditioning for honest ablation.

The owner clarified that audio is secondary: prioritize externalized reasoning for image quality. The native Astra 6.3-reviewed plan at `docs/design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md` puts visible-cast/POV, action/prop disambiguation, sequence search and verified feedback ahead of later manga-to-anime animatics, limited animation and at most two admitted I2V trials. No agy or paid cloud generation was used.

## Persistent sets and window continuity (2026-12-18)

Implementation and evidence: `docs/results/CONTINUITY_IMPLEMENTATION_2026-12-18.md`. Adaptation now loads explicit source-scoped set/view contracts, records unconstrained panels, freezes cameras, supports visible-cast subsets, preserves declared background pixels, and audits them before export. Optional cached CPU anime matting removes rectangular scenery patches; checkpoint/runtime bytes are frozen. Fixed Klein reference dispatch incorrectly enabling a Z-Image face anchor, and unified the CLI/render cache identity. Directing calls now have durable validated checkpoints so an interrupted plan can resume exact matching calls.

The original synthetic window experiment lives in `data/eval/local_review/window-continuity-2026-12-18/`: seven new diffusion generations, then three CPU matte composites with no new diffusion. Background preservation passed for all three supported panels. Broad rectangular composites were visually rejected; matting removed those patches, but costume/identity, contact shadows and different camera views remain unresolved. No quality promotion or frontier-parity claim follows.

RI chapter 1 has a complete source-verified 68-panel, 25-page plan and a current local review packet at `data/scratch/full_chapter_acceptance_2026-12-18/current_ri_review_v2/index.html`. Fresh full source builds also completed for LotM and ORV. A LotM plan worker terminated during its bounded retry; it is not a completed plan. No requested novel chapter has finished image generation and no human canon locks were fabricated.

## RI constrained chapter and worker follow-up, 18 December 2026

See docs/results/REVIEWED_STORY_CONSTRAINTS_2026-12-18.md and docs/results/RI_DIRECTING_EXPERIMENTS_2026-12-18.md. The constrained RI board now passes reviewed scene, speaker, concealment and source-coverage checks. A 64-image, 24-page constrained baseline is saved locally. The framing and wardrobe pilots retain both improvements and the rejected outdoor-prayer regression. The combined full trial also completed and produced a separate 24-page PDF. Optional resident-model checks now release their model after a bounded RAM-admission wait. No independent visual acceptance or high-parameter parity has been established.

## 23. Ticket 16 Z-Image composition, colour and world fidelity (2026-12-21)

The paired two-beat ablation removed collages in V1, restored colour in V2 and corrected crowd clothing in V3. Global light-source nouns introduced unrelated props. Z-Image now uses positive layer cues, keeps reviewed clauses and explicit montage, and retries duplicates with a new seed. The adaptation manifest records the novel profile result and source-block provenance. Profile induction uses the shared isolated pinned Qwen3 worker. Each panel receives only disclosed profile evidence, and physical light sources require a whole-phrase match in its first source block.

The CPU and stub checks cover prompt dispatch, fit-size alignment, disclosure, cache invalidation and fallback. The new 768 x 1152 portrait and the live profile are awaiting GPU verification. Compare the same six v69 beats with fixed seeds and conditioning across the shipped baseline, the profile and prompt change at old resolution, and the new resolution. Record executed prompts, template tokens, profile provenance, dimensions and runtime. Apply the 7,680 MiB device-wide ceiling and zero-swap/offload gate before a full chapter. Assess face and appearance gaps separately.

## 24. Ticket 17 Z-Image face identity (2026-12-21)

The RI chapter 1 run applied identity references in 0 of 64 panels. Ticket 17 uses reviewed, disclosure-scoped portraits in high-quality Z-Image adaptation, including eligible wide and medium shots. Indexed receipts record which face used which portrait, the face box, prompt digest, seed, and any reason for abstaining. A two-shot needs explicit distinct blocking and a unique face-to-person assignment for the whole visible cast. The focused CPU suite passed 86 tests, including ticket 16 and the B2 adapter. The full CPU suite ran with the corpus masked and local sockets denied. GPU quality and memory remain open.

The owner approved the RI cast_v2 portrait picks on 2026-12-07. Use `echotales persona refimg-register-cast --novel reverend-insanity --record RECORD.json --selection PICK --approval-ref "Owner decision 2026-12-07"` per reviewed pick. The input is a `VisualAssetRecord` with the exact Self and Persona IDs, story interval, disclosure cutoff, source facts and lineage for what the portrait depicts, plus its image path and full SHA-256. Use a distinct asset ID for each pick or body epoch. The command copies the verified bytes into the novel registry and publishes an approved manifest. The raw research pick list only identifies image paths. Generated sheets require explicit approval before Z-Image can select them.

For GPU verification, register the scoped picks and replay matched ticket 16 / ticket 17 pairs with the same scene prompt and seed. Use wide and medium solos at 768 × 1152, an explicitly blocked two-shot with distinct references, and controls with a bystander, missing blocking, concealment, and a different body epoch. Blind-review recurring identity, left/right assignment, small faces, paste seams, lighting and framing. Record scene and face template tokens, per-face receipts, end-to-end time, and full-device peak including the second face and the encoder-to-renderer transition. Verify a forced retry consumes the expected references with the new seeds and resume preserves valid image hashes. Require peak ≤ 7,680 MiB with zero swap and no offload. Depth and pose remain deferred. The 512 × 768 anchored probe measured 6,965 MiB and the separate ControlNet probe measured 7,327 MiB and cropped the intended full-body framing. Any later combined control run needs its own peak measurement and blind paired improvement.

## 25. Ticket 18b approved Z-Image lead and wardrobe (2026-12-21)

Claude’s same-panel, same-seed, same-face-anchor GPU comparison on real RI ch1 after `591a1271` (stopped run `v7_t18-scene-light`, 7 panels) showed poorer linework and face detail. The splitter read “uniform” as clothing, reduced the approved world sentence to an era keyword, and added default robes over a reviewed continuity clause. The fix preserves the approved wording, moves clearly bounded dress lists, and lets a grounded grade replace explicit palette colours. Wardrobe defaults use the visible cast and account for attire already in the render clauses. Ambiguous approved prose stays verbatim and produces a design diagnostic. The before-and-after prompt checks used synthetic scenes with stub rendering.

## 26. Reader model: scene objects, absent addressees and one scene frame (2026-12-22)

The owner saw v9 RI ch1 and named four defects:
- red backgrounds from a metaphor;
- "praying to the ancestors" drawn as praying to the elders;
- an indoor ceremony rendered outdoors in rain;
- a cloned crowd where the text has 4 distinct accusers.

Claude checked these against the v9 dispatched prompts and the code. The plan came out of a red-vs-blue round with Astra 6.3 as blue and a second Astra session plus Opus as red. It is merged as "Reader model (2026-12-22)" in Claude's plan file: tickets R01a, R01b, R02, R03 and R05-R08, a frozen-seed G1 checkpoint, and a 40-row owner gold sheet.

- **Causes found:**
  - The approved lead ("crimson-and-ink ... Korean dark-fantasy webtoon") opened 11 v9 prompts.
  - A hard-coded keyword table in `story_grounding.py` turned "sunset" into "fiery crimson sunset" and "copper" into "bronze".
  - A one-word ledger match appended "showing Ancestors", which the CFG-free renderer drew as people (one man on the altar in p031).
  - Rain was accumulated across a whole segment, and it outranked an indoor scope.
  - Props were suppressed using later chapters (future knowledge).
  - Every anonymous accuser shared the role `anon:besieging_crowd`.
- **Fixes shipped, on the default path with the old logic deleted:**
  - `9e251d96` (R01a, `storyboard/scene_objects.py`): verbatim scene objects in physical constructions, persisting across one place; prayer and absent addressees removed from all visual text, never negated; the keyword table, future suppression and single-word injection deleted.
  - `210486e9` (R02, `SceneFrame`): one frame per panel (enclosure, opening, weather, lights, facing). Rain only outdoors or through a stated opening, "inside the <place>" for interiors, kneel and bow panels facing the stated altar.
  - On real ch1 the dispatched prompts (captured without rendering) show:
    - the hall panels inside the pavilion, facing the tall black case, with memorial tablets and copper incense;
    - village night shots exterior with rain;
    - 0 of 64 prompts containing "Ancestors", "crimson" or "Korean".
- **Lessons from the real-board probe, not visible in synthetic tests:**
  - The first R01a draft treated every vocative as absent and would have deleted Fang Yuan from the opening panels.
  - The first R02 draft read "memories buried deep inside the heart" as an interior.
  - Probe real data with `project_scene` before trusting a parser rule.
- **Style:** a same-seed replay of 10 v9 panels showed that removing "crimson" removes the red wash with no other change. The owner rejected the ink looks and approved full-colour dramatic manhua (style v2, 2026-12-22, avoiding the word "comic", which made Z-Image draw speech balloons). The ink lead without crimson is to stay available as a preset (style presets ticket, not built).
- **Elders:** `subjects.py` deliberately treats "elder" as rank, not age. The owner asked that the elders read as the Gu Yue clan's elders, so the reviewed RI render facts (`novels/RI/render_facts/ch1.json` in the scratch tree, rule `elders_older`) now say "older Gu Yue clan men, most grey- or white-haired ... every face different". That rule is a Claude-proposed reader prior, pending owner gold.
- **KG gap (owner, 2026-12-22):** the `office` and `office_occupancy` tables (faction-scoped offices with holders over time) are empty for RI. "The elders" in a Gu Yue scene should resolve to the Gu Yue Clan's elder office and its holders. The planned fix is a local-LLM-proposed office/membership pass into the existing graph, evidence-checked, reviewed in the Studio `offices` layer, and read by the director. It is not a straight LLM-built KG.
- **Open:**
  - R01b: prompt survival.
  - R03: 4 distinct accuser slots, varied crowd and elder designs (the repeated faces come from only Fang Yuan having a face reference).
  - Design sheets for the clan head and elders.
  - Style presets.
  - KG offices.
  - The v10 full render `r02-colour-full`, running overnight.
- **Update, 2026-12-22 morning:**
  - **R03 (`7e068e1d`):** performer slots per anonymous spoken span. The scene's crowd description ("not just the experienced elders, but also young and talented heroes ... holding onto their wounds") is dealt out per turn. Demographic defaults are deleted from `minor_cast` and `director`.
  - **v11 `r03-crowd-slots`:** the opening siege now mixes old and young with a distinct speaker per turn. The corridor elders still repeat one face (p038, p040), which needs design sheets.
  - **R10a (`e6754129`):** organisation-owned group clothing comes from the text. It gives RI ch1 no clause, because ch1 never ties "over 10 people ... white ceremonial garments" to the clan; that is correct abstention. It also fixes the `speakers/runner` `retracted_at` crash.
  - Astra's R10 review (kept in `data/scratch/r10_astra_review.md`, a scratch file) found that `OfficeOccupancy` has no disclosure fields (state_of leaks) and that holding an office is not presence. R10b and R10c follow that review.
  - **Test hygiene:** a full suite run filled the 7.7 GB /tmp tmpfs. Run it with `TMPDIR` and `--basetemp` under `data/scratch/pytest_tmp`.
  - **R10c-1 (`f38c09e1`):** `OfficeOccupancy.learned_at_pos` with a migration. `state_of` and the holder queries filter by knowledge position, and `title_holders` stamps the first declaration. This closes the office spoiler leak Astra found. Full suite 4520 passed.
  - **Next for R10:**
    - R10b: office and tenure proposals for ordinary elders go to Studio candidate files, then are promoted after review.
    - R10c-2: a disclosure-filtered reverse lookup (faction, office, holders) read by the director, with named holders' appearance only when they are independently present.
  - **R10b + text wardrobe (`ae8e9d8b`):**
    - All 20 RI ch1 elder panels now carry "the Gu Yue clan elders wear loose white ceremonial garments", derived from block 39 through the copula link and bare-kind resolution. The hand-written `elders_white` rule is removed from the scratch render facts (backup `ch1.pre-text-wardrobe-2026-12-22.json`). The style's default robes are no longer added on top.
    - Office proposals for RI ch1-20 are imported into the Studio as candidate set `office_proposals_ch1-20`: the clan's elders (Gu Yue clan, resolved id) and one ch20 "academy elder". `office_promotion.py` writes owner-approved records into the office tables.
    - Still open:
      - R10c-2: the director reads promoted offices, and named holders' appearance is used only when they are independently present. It produces no visible change until the owner approves offices.
      - Elder design sheets (ticket 09).
      - `elders_older`, a reader prior pending owner gold.
  - **Performer portraits (`977a2ac1`):** each anonymous spoken span gets a disposable seeded portrait, used as a face anchor, plus a dominant-foreground crowd mapping rule (design: Astra, `data/scratch/t09_astra_plan.md`). Unit-tested only; GPU acceptance means the owner judges, blind, face pairs on p038-p042 and p046.
  - **v12 `r10b-text-wardrobe`:** the render was stopped by Claude Code's memory guard at 19 of 64 panels, because a full test suite ran on the CPU at the same time. Never run the suite during a render.
  - **R10c-2 (`f995ceae`):** approved, promoted offices reach the director as organisation-qualified group labels. Holders are not added to crowds without independent presence. RI is unchanged until the owner approves `office_proposals_ch1-20` and `office_promotion.py` is run. The comic-fetch route test is intermittently flaky (it passes on rerun).
  - **Speaker looks (`df9bf28a`) and background cast (2026-12-22, owner ask: every background person distinct):** v13's portraits came back as one man with different beards, because "older" or "young" names no face. Each slot is now dealt a face shape and hair. `performer_slots.assign_group_casts` deals one troupe of six per scene and group, reuses the speakers as its members, and describes 3 to 5 of them in each panel; clothing comes from the text when the text dresses the group.
    - Checked on 11 redrawn RI ch1 panels (Claude's viewing only, the owner has not judged them): crowds and elders are visibly different people, where v12 repeated two elder faces.
    - Describing onlookers pushes a named subject out of the frame (p026 lost Fang Yuan with five described, and again with three), so a silent crowd watching a named person who is missing from the panel's cast gets no descriptions. That p026 fix is unit-tested, not redrawn. Silent kneeling or bowing groups get none either (p032 turned the clan head away from the tablets).
    - Not fixed: one anonymous person who speaks two separate lines still gets two faces.
  - **Page pass and captions:** text-only narration folds into the drawn panels of its scene, punctuation-only narration draws no card, and long lines split into 2-3 balloons with the exact text kept. Grounded captions are on by default in `ri_reviewed_render.py` (`--no-captions` opts out). Unit-tested only; the next full render is the first real check.
  - **LotM ch1 source fixes (2026-12-22, branch `reader-r01`):** two errors in the source pass, both genre-neutral.
    - *Footnotes:* the LotM volume keeps translator notes in plain `<ol><li id>` lists. Ch1's note was the chapter's last story paragraph, and its subject ("Lord Ye") joined the cast. A list item that a `[n]` link points at is now a translator note (checked on the real EPUB). The number itself is not drawn on the page; the stored text keeps it, so gold offsets do not move.
    - *Quoted words:* "a layer of crimson 'veil,'" was dialogue with a speaker and a balloon. Of the shipped databases' dialogue spans, 333 fit the pattern first measured (RI 105, LotM 68, ORV 160); in a sample of 22 RI cases, about 4 were real utterances ("He said 'good' three times"), so a verb of saying or thinking just before the quote keeps it as speech. No precision was measured against gold.
    - `PIPELINE_VERSION` was not bumped, because that would refuse every existing database for real renders. **A database built before this change keeps the old spans until it is rebuilt** (`scripts/eval/local_source_build.py`).
    - `ri_reviewed_plan.py` and `ri_reviewed_render.py` take `--novel RI|LOTM|ORV`; the work folders are `data/scratch/lotm_n5` and `data/scratch/orv_n6`.

## 27. Cast, staging, object close-ups and the face redraw, RI ch1 (2026-12-22, 14 commits `3fcf3eb8`..`4f997a37`)

Pictures were judged by Claude's eye only. No metric was run and the owner has not reviewed the draws after v15.

- **Cast and expression:** crowds are cast as the fighters and factions the scene describes (`3fcf3eb8`); each person
  gets their own expression, reviewed cast faces and fitting dress (`7bc2bfe5`); the feelings a scene actually uses
  are known and close-ups are kept to things the room shows (`c1667311`).
- **Staging:** talking-head panels get something to show and a feeling from the text before they are drawn
  (`24f431db`, `storyboard/staging.py`).
- **Ladders:** rank ladders are learned from the novel's own text, with the chapter that shows each claim
  (`b4ae340c`). Not run with the model on a real novel; nothing reads them yet.
- **Style trial:** one render can take a style without recording it as the owner's approval (`267ce4d7`).
- **Prompt fixes:** an object close-up gets no facial expression and no cut-off last word (`4eebd70f`); "opening
  ceremony" is not read as an opening in a wall (`a4163b20`); an object close-up with nobody in its cast puts the shot
  and subject first and drops clothing, face, wardrobe and other-prop words (`f3dffdc7`), and drops the book's words
  when they name a person (`4f997a37`).
- **Face redraw:** the portrait paste is removed (`1922a1e7`, EVOLUTION 4.212).
- **Removal and docs:** the unused stage-two prompt writer is deleted (`fec6dfa7`); working state and resume pointers
  (`58a9e509`, `b7ac8690`).

Measured:
- Prompt capture without drawing: the five RI ch1 object close-ups (p015i, p031i, p033i, p065i, p070i) start with
  "extreme close-up" and carry no robe, face or wardrobe words and no face anchors.
- 11 panels drawn, all succeeded on the draws that are kept. Peak GPU memory on successful draws 7,097 to 7,326 MiB.
- Two guard stops near 7,742 MiB (limit 7,680) while another process shared the GPU. The other process as the cause is
  inferred, not proven. The guard was not raised; the panels were redrawn one per model load.

Seen in those 11 panels (they were drawn before "adult" was removed from the trial style):
- p038: elders are distinct, but lowered eyes read as black holes, tears as blobs and the red hair as neon.
- p033i drew a sideways sleeping face instead of a forehead knocking; p065i put a lantern street across the forehead.
- p071: Fang Yuan looks about twenty; the text says fifteen (ch3, ch14, ch28).

**Later the same day: the owner chose v3 over trial style B** ("decent but the style for reverend insanity is better in v3 world + anchor. it is good progress nonetheless"). Style B is retired. On `reader-r01`, not yet
merged: every drawn panel is lit (`bible/world_style.py::scene_lighting_map`), a face cue the action hides is left out
(`render/expressions.py::face_seen`), and a lone cast member is stated as one figure. A/B sheets are in
`data/scratch/cast_first/v3ab/`, awaiting judgement. Not measured by any metric.

Cleanup note (2026-12-22): 27 GB of unused models and temporary files were removed (amount as recorded at the time,
not re-measured). Rerunning `scripts/diagnostic/wan_f.py` or the TTS bake-off needs the models downloaded again.
`qwen3.5:9b` is no longer in Ollama but is still named in `knowledge/breakdown/eval.py:35`.
