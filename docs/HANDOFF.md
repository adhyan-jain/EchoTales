# EchoTales — Handoff (Active State Only)

## Resume block (update every step)
- **Step state:** Steps 0, 1, 2a, 2b done; Step 3 blind hand-label set built (90 frames, 10 sheets, `Gate_label_form.md`, `gate_calibrate.py`), paused per Re-plan 2026-12-06. Re-plan item 1 `style_lock` (`scripts/ceiling/style_lock.py`, env `ECHOTALES_STYLE_LOCK=1`, off by default) wired in `auto_panel_engine.py` with 5 unit tests and GPU A/B render on 14 RI + 7 LotM sentinels x 3 seeds (`OFF` 24.51 s/shot vs `ON` 25.23 s/shot, peak VRAM 5.63 GiB alloc / 7.26 GiB reserved; 14 blind 3x3 sheets + `StyleLock_owner_form.md` + `StyleLock_blind_key.json` pending owner review, section 18). Re-plan item 2 `crowd_variety` (`scripts/ceiling/crowd_variety.py`, env `ECHOTALES_CROWD_VARIETY=1`, unwired), item 3 / B2 `staging_spec` (`scripts/ceiling/staging_spec.py`, env `ECHOTALES_STAGING_SPEC=1`, off by default), and item 4 `body_state` (`scripts/ceiling/body_state.py`, env `ECHOTALES_BODY_STATE=1`, unwired) built with unit tests, unmeasured on rendered frames (sections 15-16). Wan 2.2 TI2V-5B (`21c0ecdc`): fits 8 GB (6.21 GiB reserved), 319/236 s per clip, not adopted over LTX. K1 split run 5 (`ministral-3:8b`, 500 repeat-limit retry + one-shot schema repair): `30/42` parts valid (`0/7` books, section 9). Step 5 fallback ladder (`scripts/ceiling/fallback_ladder.py`, env `ECHOTALES_FALLBACK_LADDER`, off) and Step 8 bible gate (`scripts/ceiling/bible_gate.py`) built with unit tests, unmeasured (section 8). Part B6 local TTS bake-off: `chatterbox_turbo` RAN `30/30` (RTF 0.329, LUFS -26.20, peak>-1dB 1/30, clip 1/30, WER 0.0342 on 25/30, speaker consistency 0.9064, ref sim 0.8623, peak VRAM 3.63 GiB); `cosyvoice3`, `orpheus`, `indextts2` `NOT RUN` (section 9).
- **Re-plan status (2026-12-07):** `ECHOTALES_REPLAN=1` turns on style_lock + staging_spec + body_state + crowd_variety + action_pose. Prompt-fix round merged (`d404af94`): the RI induced style lead had put "torn cloth / painted blood / dying man / sunset" into every prompt, the likely cause of the owner's "bloody after reincarnation" and "tattered for no reason" flags. REPLAN v2 render (63 frames, `scripts/diagnostic/replan_eval.py`) is running; the blind sheet then goes to the owner. Item 6 continuity: `scripts/ceiling/continuity.py` (ContinuityLedger, CCIP + outfit swatch; flag `ECHOTALES_CONTINUITY` off, unwired). **No automatic face judge works on manhua faces:** CCIP rates the owner-flagged G06/G50/G61 0.96-0.98 same (`Continuity_calibration.md`, `9ec38b31`), and OpenCV SFace (Apache-2.0) is no better (`Continuity_calibration_sface.md`, `aadf2c7d`: G06/G50/G61 SAME 3/3; FY vs Bai Ning Bing false-SAME 20%). The Dec 1 teen-FY LoRA set (`data/novels/RI/loras/datasets/fy_present`, 7 images) mixes short and long hair, so it cannot lock a face. Next: identity pool (branch `claude/identity-pool`, `scripts/diagnostic/identity_pool.py`, 12 candidate faces per lead); the owner picks one per (character, epoch); a consistent LoRA set is grown from it; the owner checks same-face on a blind sheet. REPLAN v2 result (`91063eec`): person count OFF 32/60 vs REPLAN 22/60 (RI 19/42 -> 7/42, LotM 13/18 -> 15/18). Root cause of the RI drop: every GROUP's numbered crowd roster was appended to solo and close shots (s04 planned 1 face, got 5-7). Fixed (`d3e08ce5`, merge `d1d1926e`): rosters only on crowd subjects, a close crowd shot gets one member, no named-character costume cues in member lines, no "NOT <colour>" negations. Second defect: Replan prompts were not reproducible (3 runs, 3 md5s) because `replan_eval.py` built the LotM WorldBible with a live ollama call (no seed); it now loads the frozen bible, and grounding drops figurative/must_not_show props such as the ungrounded "velvet-lined crimson veil" (merge `99c28498`, prompts `df46fbfc`, identical md5 under PYTHONHASHSEED 0 and 42). Caveat: the OFF-arm LotM frames were built from a live-LLM draw, so LotM OFF vs REPLAN carries prompt noise; RI does not. REPLAN v3 re-render of the 54 changed frames is next (old frames in `data/scratch/diagnostic/replan/raw/REPLAN_v2/`). Identity-pool prompts fixed (`1da130dd`): clan head black hair + silver sideburns (approved reference), Bai Ning Bing white hair/robes from the source text via `IdentityPool_overrides.json`, single Klein body.
- **Narrator ex11 decision (2026-12-08, D75):** default narrator is now Chatterbox `original` (`voice.model="original"`, `voice.narrator="p360"`, `exaggeration=1.1`, `cfg_weight=0.5`) cloned from VCTK `p360` (`hf://kyutai/tts-voices/vctk/p360_023_enhanced.wav`, CC BY 4.0, 8.60s cut cached at runtime in `data/cache/voices/`, never committed), plus a per-line `openai/whisper-base.en` WER guard (`WER_RETRY_THRESHOLD=0.15`, up to 2 seed retries, keeps best take and logs). Attribution added to `THIRD_PARTY_LICENSES.md` and `NOTICE`.
- **Top priority (owner 2026-12-08/09):** KG extraction, Evidence-Grounded Identity System (EGIS), and inference R&D complete through Phase 0B + Priorities 1–5; owner hand-annotation of Reverend Insanity (RI Annotation Studio running on `http://127.0.0.1:8791/`) and P&P gold probes continue alongside evaluation. Panels (`V7`) merged to `master` (`d693e048`) and paused while KG/EGIS stabilizes.
- **Running agents/jobs (2026-12-09):** RI Annotation Studio server daemon (`http://127.0.0.1:8791/`). Graphify knowledge graph incrementally updated (`22,138` nodes, `50,658` edges, `938` communities in `graphify-out/`).
  - `claude/panels-v7`: completed (`581aaab6`) and merged into `master` (`d693e048`) with RI + LotM `v73_setting-pose-v7` renders, `V7_sheet.png`, `LotM_V7_sheet.png`, and `VERSIONS.md` entries.
  - `claude/kg-rnd` (Phase 0B): loss breakdown (`data/eval/kg_loss_breakdown.json`), precision-tuned E1 (`data/eval/e1_verification.json`), GPU `qwen3:8b` E3 vs E4 runs on P&P (`61` ch) and LotM (`ch 1-20`) (`data/eval/e3_e4_results.json`), literature scan, and `E3`/`E4`/tuned-`E1` code ported into `master` (excluding killed `E2`).
  - EGIS Priorities 1–5 (`master`): core v4 tables/enums (`Office`, `OfficeOccupancy`, `cannot_link`, `deferred_mention_candidate`, `AliasStatus`, `EntityStatus`, `AttributeCertainty`), multi-channel mention detector (`mentions/proposers.py`, `referentiality.py`), Alias Firewall + negative evidence + two-step relational resolution + truth-maintenance cascade (`resolve/negatives.py`, `contradiction.py`), office/provisional speaker hooks (`speakers/runner.py`), unknown-aware dossiers + `SceneGraphContract` + `UncertaintyRepairBudget` (`knowledge/dossier.py`, `persona/build.py`), calibration metrics (`eval/calibrate.py`), 14-case adversarial benchmark (`eval/novel_benchmark.py`), held-out verification (`data/eval/egis_verification.json`), and systematic ablations + PDNC P&P speaker evaluation (`data/eval/egis_ablation.json`).
- **RAM lesson (2026-12-08):** an ollama model left loaded, on top of Chrome and VS Code, got an agy run OOM-killed (2.2 GB free). Before any heavy job:
  - run `ollama stop` after each LLM phase;
  - run one python model job at a time;
  - check that `free -g` shows at least 3 GB.
- **GPU handoff files (`data/scratch/diagnostic/GPU_FREE .. GPU_FREE4`):** unverified (0-byte files exist; no definition found in repo scripts/docs).
- **Routing rule:** planning in main, regular tasks `agy:runner`, important work Claude subagents.
- **First 3 actions after a context compact:** 1. read `docs/design/master_plan.md`, 2. read this block, 3. `git log --oneline -15`.

**Archived history:** [`docs/archive/HANDOFF_HISTORY.md`](archive/HANDOFF_HISTORY.md) | **Plan of record:** [`docs/design/master_plan.md`](design/master_plan.md) (supersedes `v68_plan.md` and `studio_pipeline_plan.md`)

## Focus & Frozen Tracks
- **Active focus (2026-12-12):** close the measured gap to the ChatGPT baseline on comic pages (see "Pick up here - 2026-12-12"). Master Plan Part A (Steps 0-9) is paused at Step 2c / Step 3 behind it.
- **Benchmark / generalization:** Reverend Insanity ch1 -> LotM ch1, K3 dev/held-out.
- **Paper track:** `docs/paper/journal/main.tex` passes `journal_numbers.py --check` (`0` missing numbers) with `overleaf_upload.zip` / `supplementary.tex` (`2d2d329`); pending only target journal choice + upload, then frozen.
- **Frozen until Part A-C ship:** `packages/ecrdt`, RunPod workers (removed in D71), `comic fetch`.

## Pick up here
### Pick up here - 2026-12-13 (adds to 2026-12-12; details in section 22)
- **Frontier baseline fidelity measured** (exploratory, OCR noise uncontrolled): knowledge-block evidence quotes match the EPUB 99% (RI ch1); storyboard dialogue exact 17% / fuzzy 29%; lettered image text closely matches the book for 17.5% of lines in ch1 vs 2.2% in ch2+. Reading: compact prompt and image-text rendering, not chapter load. Plan `docs/research/FRONTIER_PROMPT_V2_PLAN.md` is NOT applied to the live drivers.
- **Q2 klein probe has no verdict.** Q2a and Q2b both aborted on swap, no scored images. Owner item: close Brave and VS Code before the rerun.
- **Q3 partly built:** `epoch_traits.py`, label sheet and clan-head fix exist; NOT wired into `auto_panel_engine.py`.
- **Codex policy:** only gpt-6-luna, gpt-6.1-terra, gpt-6.2-sol/gpt-6.1-sol; never 5.x or astra. Config default is `gpt-5.6-luna`, so always pass `--model`.

### Pick up here - 2026-12-12 (supersedes the focus of the items below; they stay as history)
- **Goal:** D84. Opponent = frontier LLMs (measured baselines only); runtime = 8 GB VRAM, no CPU offload, local models <= 8B (`gemma2:9b` excepted). Target: ChatGPT-level adaptation, comic pages first (webtoon from the same panels), audio next, anime later; state what is unreachable. Owner priority: comic/manhwa pages, then audio.
- **Measured gap:** blind RI ch1-3, ChatGPT 3.87 vs shipped CLI 2.47 vs harness 2.27 (`data/eval/adaptation_analysis/RI/SUMMARY.md`, one judge; section 19). Local defects by share: same face / wrong age or outfit 27%, wrong setting 24%, static staging and invented panels 24%, verbatim text dumps 21%. Scoreboard: `docs/results/RESULTS_2026-12.md`.
- **Trials (`data/eval/rnd2/RND2_PROGRESS.md`):** R2 H-pred REJECTED (AUC 0.650 vs 0.763); T1 short scene-state REJECTED (3/12, 0/12, section 20); T2 identity data path FAILED the frozen gate (4/12 vs bar 8, cast-cue 81.8% vs 90%, extra_faces 20/40 vs 14, section 21). T2's persona-join, `subject_ref` and no-default-"adult" fixes stay (4550b3ef), not claimed as a quality win. Lesson: renderer ceiling (Z-Image two-shots 0/8, establishing 0/8), not prompt wording. Open: `subject_ref` `clan head` still unresolved.
- **Inter-stage loss audit:** `docs/results/INTERSTAGE_LOSS_AUDIT.md`, 15 hops; fixes include `typical_attire` vs `attire`, `_context_for` first-occurrence, `done_reason=length` cutoffs; shared `core/loss_audit.py`. 8 hops await design decisions. The audit's fix counts are the doc's own; not re-run here.
- **Planned, nothing built yet:** (1) QLoRA fine-tune of the 8B reader, then the director, distilled from ChatGPT-drafted references; dev RI ch1-20, frozen test RI ch21-35, plus the owner-verified subset. (2) Continuity guard (StoryTrace-style attribute timelines, check each panel plan against `state_of`; design reference `~/Desktop/StoryTrace/docs/ARCHITECTURE.md`, no code copied). (3) Shot planning that avoids renderer-impossible shots. (4) Merge `scripts/ceiling` into the shipped CLI and delete the old render path, the P2 art path and dead flags in the same change (`docs/results/IMAGE_PIPELINE_MERGE_PLAN.md`, `COMPONENT_LEDGER.md`).
- **Honest caveat:** a general 8B will not match frontier reasoning (CharToM 0.44 vs 0.45 passage-only). The claim is narrow: on speaker, appearance, scene state and spoiler-safe state a fine-tuned reader plus persistent state may reach frontier quality at about $0. Untested.
- **Frontier baseline and gold infrastructure:** `scripts/eval/frontier_chatgpt_driver.py` (ChatGPT Plus via Chrome CDP; RI/LotM/ORV ch1-20; `data/eval/frontier_chatgpt/`; RESULTS reports 10/20 chapters complete, rate-limited after) and `scripts/eval/frontier_gold_driver.py` (extends the cumulative annotation ZIP, each batch verified locally, imported to the Studio as `machine_candidate`; `data/gold/frontier_gpt/PROVENANCE.md`). The Studio is multi-novel. Frontier drafts are NOT truth.
- **Operating state:** agy quota out until about 2026-12-15; main plans, Claude/agy subagents implement and review. Bedrock paid calls paused (owner approval, public-domain text only).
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

- **Frontier dialogue fidelity** (`data/eval/frontier_fidelity/ocr_summary.json`, `ocr_all.json`, `ocr_ri_ch2_ch3.json`, `position_study.json`): knowledge-block evidence quotes match the EPUB 99% (RI ch1). Storyboard dialogue: exact 17%, fuzzy 29%. OCR of lettered image text: ch1 17.5% of lines closely match the book vs 2.2% for ch2+; no decline by chat position 2..7. Reading: the compact prompt and image-text rendering, not chapter load. Exploratory; OCR noise is not controlled. Tools: `scripts/eval/frontier_verify.py`, `frontier_extract_units.py`, `frontier_position_study.py`. Plan: `docs/research/FRONTIER_PROMPT_V2_PLAN.md`, not yet applied; the live drivers sleep about 23 h after the image cap. The gold driver stopped 2026-12-12 19:20 after 5 reopen failures at RI 70 / LotM 65 / ORV 65 chapters and was deliberately not restarted.
- **Q2 klein probe:** weights in `~/.cache/echotales/flux2-klein-4b` (11 GB, pinned revisions, text encoder pre-quantized to 4-bit in `encoder_bnb4/`). Smoke render with 1/2/3 references worked (about 18/27/39 s); the 2-reference image was a clean two-shot (single image, unscored). Full probe Q2a aborted on system swap (no images; `data/eval/rnd2/q2a_aborted`). Amendment A1 changed the rule to per-process swap (+256 MiB) and the probe id to Q2b. Q2b also aborted (process swap 336 MiB; about 15 GB swap already in use, RAM pressure from browser and editor). No Q2 verdict exists. Owner: close Brave and VS Code before the rerun.
- **Q3:** built `packages/core/src/echotales/core/epoch_traits.py` (prefix-causal age band and outfit per story time, with test), `scripts/eval/q3_label_sheet.py`, and the clan-head unique-descriptor fix in `scripts/ceiling/short_scene_prompt.py` (partly closes the `clan head` defect in section 21 for that prompt path). NOT done: wiring into `auto_panel_engine.py` (panels carry a beat index but no story time or persona identity, and the engine resolves traits at scene level, so correct wiring needs both carried per panel), the hop 10 leak fix, and unbound marking of ambiguous descriptors.
- **Q1 lettering condense** (commit `4ea7b6df`): the storyboard-level gate passed; page-level and LotM checks are open.
- **Codex model policy:** only gpt-6-luna, gpt-6.1-terra, gpt-6.2-sol/gpt-6.1-sol; never 5.x or astra. The config default is `gpt-5.6-luna`, so always pass `--model`.
