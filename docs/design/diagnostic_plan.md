# EchoTales master diagnostic (Parts A-K): plan

## Context
After ~1,200 commits, output is still far below commercial AI comic dramas. The owner's brief asks for a **diagnostic, not a fix**: find where quality is lost (A-D), measure what the stack can do (E-I), make it genre-general (K), and rank a fix plan (J). Hardware: RTX 4060 8 GB, 16 GB RAM, local only, models <=8B (Gemma/Qwen slightly larger). Benchmarks: RI ch1 and LotM ch1 always; public-domain text for other genres; Pepper&Carrot (CC-BY) for manhwa to anime.
Only new code allowed: `scripts/diagnostic/` (new). No pipeline code changes during the run.

Today's experiment (2026-12-05, `data/scratch/ceiling/exp_directors/REPORT.md`) already gives Part C/D seeds: Haiku/Sonnet/Opus text scores are near-identical, and the reborn boy renders in the adult's torn green robe in every arm because `merge_fact_cues` (`scripts/ceiling/auto_panel_engine.py:212`) injects unscoped facts. Reuse it as the C1 starting data; do not redo it.

## Step 0: store the plan (first action after approval)
1. Copy this plan to `docs/design/diagnostic_plan.md` (existing folder, no new top-level doc), plus the owner's full brief verbatim as an appendix there.
2. Commit and push alone (message: `docs(design): master diagnostic plan A-K`; no co-author trailer, no emoji).

## Pending-work check (done, read-only)
- Tree clean, `master == origin/master` (d98c0137): **nothing half-committed or unpushed**. 39 ceiling unit tests pass.
- Left undone from earlier work (must be closed or logged before new work):
  1. `baseline-v3` tag missing. Create at `3baeb3d1` (ControlNet lock + Anchor Face Detailer; `b556f198` is the v3 style commit; confirm with owner only if the sheets differ).
  2. `merge_fact_cues` scene/epoch scoping: diagnosed, NOT fixed (deliberately, diagnostic first).
  3. Planner prompt still gets unscoped facts and props per scene.
  4. LotM ch1 not re-run after `d98c0137`; ORV not re-run since the grounding fixes.
  5. Independent judge pass at old steps 1/4/7 not done.
  6. `docs/HANDOFF.md` has no section for the Dec 5 findings, and its "Active Stage" block is stale (v68 Stage A).
  7. VERSIONS.md entries for the ceiling runs; docs-sync subagent; full core+pipeline test baseline (3,197 passed, 28 skipped) not re-run.
  8. Housekeeping: `/tmp/ri_base` worktree to remove; two old stashes to review (save as patches first).
  9. CI has never run on GitHub (known).

## Run 1: Parts A-D + K1 (do first, finish completely before Run 2)
**Order, one GPU job at a time:**
1. Tag `baseline-v3`; create `scripts/diagnostic/` with `dump_stages.py` (Part A), `provenance.py` (Part B), `sentinel_map.py`.
2. **Part A glass box** for RI ch1 and LotM ch1 into `data/diagnostic/<novel>_ch1/` (files 00-09 as specified). Reuse existing artifacts: `world_facts.json`, breakdown JSONs in `data/gold/breakdowns` and `data/scratch/ceiling/chapter_bd`, suite reports under `data/scratch/ceiling/auto_suite_*`. Compiled prompts come from `compile_autonomous_prompt` via the existing `ECHOTALES_PLAN_DUMP` seam (writes the exact positive string and CLIP/T5 token count; log what `fit_to_budget` dropped). `06_render_args.json` from `zimage_runner` job args. `07_audio_script.md` from the voice stage (read-only). Then `A_data_audit.md`: missing facts (all dialogue, all appearance sentences, every 5th block), wrong facts, stage losses, truncation.
3. **Part B provenance**: per-panel and per-line table (earliest stage, category, evidence), counts stage x category, top 10 failures with images. Visual labelling by VLM yes/no checks plus an independent judge (a different model than the author).
4. **Part C** (Sonnet subagents, identical schema and validators): C1 Sonnet breakdown + bible + storyboard + audio script; C2 score vs gold plus a 20-item checklist per chapter; C3 context-pack vs raw chapter text; C4 compiler vs Sonnet-direct prompts on the 14 sentinels, frozen renderer. Closest <=8B/Qwen/Gemma model to Sonnet reported. Seed: today's Haiku/Sonnet/Opus plans.
5. **Part D**: D1 ceiling (14 sentinels, hand prompts + refs, best-of-8; `data/gold/sentinels/ri_ch1.yaml`, `sentinel-eval`); D2 attribute binding (10 two-person prompts; single prompt vs regional vs per-person detailer); D3 shot reliability (6 shot types x 8 samples); D4 `D_live_features.md` (built / wired / executed / code path). Seed from today's audit: anchor face detailer, ControlNet lock, VLM QA retry are ACTIVE; epoch binding, cast whitelist, CCIP redraw, best-of-N, per-item must_not_show check are NOT in the loop; character LoRAs wired but off.
6. **K1**: induce a genre profile for RI and LotM from the text with evidence (fields per brief); prototype as a JSON schema under `scripts/diagnostic/genre_profile.py`, nothing hardcoded per novel.
**Run 1 exit:** A-D files exist and each metric has a denominator (0/0 = FAIL); commit and push each artifact set; short ADHD status note.

## Run 2: Parts E-I + K2/K3 + J
- **E** reference analysis (shot grammar, then RI s1 ~12 shots test: >=70% single-subject CU/MS, soft crowds, OTS two-shots).
- **F** layered keyframes + motion ladder tiers 0-3 on RI s3 and a LotM excerpt (compositor first; Wan 2.2 TI2V-5B only for hero shots, report VRAM/time/CCIP/flicker). Outputs `F_scene3_motion.mp4`, `F_lotm_motion.mp4`.
- **G** audio: G1 audit; G2 bake-off (Chatterbox vs IndexTTS2, a CosyVoice model, one more with non-verbal control; **check and record each license**); 30 test lines; G3 voice design or licensed/consented voices only (no cloning of real actors); G4 emotion/intensity from breakdown tone; G5 room tone/ambience/CC0 SFX/ducking/-16 LUFS; G6 speaker-embedding, emotion recognition, ASR WER, blind listening sheet (the owner runs the human test).
- **H** manhwa to anime on Pepper&Carrot: panel detect, OCR, inpaint, CCIP clustering, outpaint, motion ladder, voices; 30-60 s clip + per-step table.
- **I** manga: 2 pages from RI s1 keyframes, B/W, right-to-left layout engine.
- **K2/K3** genre set (>=4 genres: P&P, Sherlock, Dracula, War of the Worlds, Alice; some held out for final evaluation only); leak metric (out-of-genre terms in prompts and images, target 0); per-genre pass rates; every J fix must show no regression in any genre.
- **J** `J_root_causes_and_plan.md` (<=3 pages): ranked causes with % of failures, layer (data/model/compiler/renderer/audio), never-live features, smallest fix set for >=70% visual and audio failures, per-output feasibility on 8 GB, model table (job, model, params, VRAM, license, keep/replace), per-genre table.

## Constraints to honour throughout
- Freeze renderer and TTS (models, quantization, style block, refs, seeds, steps, detailer) for every comparison; every claim has an openable artifact path.
- No ollama/GPU while the owner says not to; laptop limits (qwen3:14b once only, notify first; ctx 4096; >=90% GPU); heavy models on GPU, never CPU offload into RAM except where unavoidable and flagged.
- Subagents: Opus plans/reviews only; execution goes to Sonnet/Haiku with explicit effort; keep each context under 200k and close finished agents.
- Owner rule: any later fix must improve BOTH RI ch1 and LotM ch1 (and not regress any genre) or be reverted. Fixes are NOT part of this run; they follow in the ranked order after the owner reads J.
- Commits: pushed one at a time, no co-author trailer or generated-with line, no emoji.
- After Run 2 ends: HANDOFF section (measured numbers), VERSIONS.md entries, docs-sync subagent, full test baseline.

## Verification
- `python -m pytest -q -o addopts="" scripts/ceiling/test_ceiling_units.py` (39 pass now) and `packages/core/tests packages/pipeline/tests` (3,197 passed baseline) unchanged, since no pipeline code changes.
- Each deliverable file exists and opens; every table has denominators; the contact sheets (baseline-v3 | local | Haiku | Sonnet | Opus and the C4 comparison) are viewed by eye before reporting.
- `git status` clean and `origin/master` equal to HEAD at the end of each run.

---

# Appendix: owner brief (condensed from the 2026-12-05 message; the plan above is the operative spec)

**Goal.** Local-first novel to manhwa / manga / anime (motion comic, voiced) and manhwa to anime. Diagnostic only: no pipeline code changes, only new scripts under `scripts/diagnostic/`.

**Constraints.** Stylized (not photoreal). RTX 4060 8 GB, 16 GB RAM, local. No model above 8B except Gemma/Qwen (list every model with parameter count). Benchmarks RI ch1 and LotM ch1 (always both); Pepper&Carrot (CC-BY) for manhwa to anime. Genre-general: genre comes from an induced profile, never hardcoded. Tag the v3 world+anchor render `baseline-v3` and keep it as a comparison column.

**Rules.** Freeze renderer and TTS; every claim has an artifact path; every metric reports a denominator (0/0 = FAIL). Run 1 = Parts A-D + K1; Run 2 = Parts E-I + K2/K3 + J.

- **A Glass box:** per chapter `data/diagnostic/<novel>_ch1/` with 00_source, 01_kb_entities, 02_scene_breakdowns, 03_world_bible, 04_storyboard, 05_compiled_prompts (exact strings, token count, dropped fields), 06_render_args.json, 07_audio_script, 08_images/, 09_audio/; plus `A_data_audit.md` (missing, wrong, lost-between-stages, truncated).
- **B Provenance:** per panel and per voiced line, failure category and the earliest stage it appears; counts stage x category; top 10 failures. Visual categories: identity, epoch_age, attire_leak, extra_person, missing_person, gender, expression, action_invented, prop_misuse, must_not_show, reveal_spoiled, setting_era, figurative_literal, composition_repetitive, lettering, caption_invented, style_drift, anatomy_artifact. Audio: wrong_speaker_voice, voice_inconsistent, emotion_flat, emotion_wrong, nonverbal_missing, pacing_timing, pronunciation, audio_artifact, mix_balance.
- **C Model vs data:** C1 Sonnet runs text stages with identical inputs/schema/validators; C2 score vs gold + 20-item checklist; C3 context pack vs full raw text; C4 our compiler vs Sonnet-direct prompts on the 14 sentinels. Report closest <=8B/Qwen/Gemma model to Sonnet.
- **D Renderer limits:** D1 ceiling (14 sentinels, hand prompts + refs, best-of-8); D2 attribute binding (10 two-person prompts: single prompt vs regional vs per-person detailer); D3 shot reliability (6 shot types x 8 samples); D4 live-feature table (LoRAs, face detailer, best-of-N, check-and-reroll, epoch binding, attire isolation, must_not_show check, world-bible prefix, style lock, ControlNet, crowd planner, POV discovery, prop ledger).
- **E Shot grammar:** analyse the shared commercial reference; test RI s1 (~12 shots) with >=70% single-subject CU/MS, soft crowds, OTS two-shots.
- **F Layered keyframes + motion ladder** (tier 0 compositor; 1 blinks/lip flaps/sway; 2 in-betweens; 3 Wan 2.2 TI2V-5B for 5-10% hero shots) on RI s3 and a LotM excerpt; report time, VRAM/RAM, CCIP stability, flicker, human score.
- **G Audio:** audit; TTS bake-off (Chatterbox vs IndexTTS2 incl. 2.5/Japanese if available, a CosyVoice model, others with emotion/non-verbal control; record licenses; 30 lines incl. non-verbals); voice casting via voice design / consented / licensed voices, no cloning of real actors; emotion from breakdown tone; room tone, ambience, CC0 SFX, ducking, -16 LUFS; evaluation (speaker embeddings, emotion recognition, ASR WER, timing, blind listening test).
- **H Manhwa to anime** on Pepper&Carrot: panels, OCR, inpaint, CCIP clustering, outpaint, layers, motion ladder, voices; 30-60 s clip + per-step table.
- **I Manga:** RI s1 keyframes to B/W manga, right-to-left layout, 2 pages, human score vs manhwa.
- **K Genre generalization:** K1 induced genre profile (visual style, shot grammar and pacing, lettering/SFX, voice and music, anachronism list); K2 benchmark set (xianxia RI, LotM, Pride and Prejudice, Sherlock Holmes, Dracula, War of the Worlds, Alice in Wonderland, one modern/urban text; held-out genres for final evaluation only); K3 leak metric (target 0), per-genre pass rates, no regression in any genre.
- **J Final report** (`J_root_causes_and_plan.md`, max 3 pages): ranked causes with %, layer, never-live features, smallest fix set for >=70% of visual and audio failures, per-output feasibility, model table (job, model, params, VRAM, license, keep/replace), per-genre table.
