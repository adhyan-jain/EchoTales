# Phantasia visual adaptation handoff

**Goal:** Produce a readable, visually coherent full-chapter novel-to-manga adaptation with small local models on an RTX 4060 Laptop GPU (8 GB VRAM, 15 GB host RAM). Test whether explicit narrative state, direction, and continuity constraints close the quality gap with larger-model workflows. Finish Reverend Insanity (RI) chapter 1 first, then Lord of the Mysteries (LotM) chapter 1, then Omniscient Reader’s Viewpoint (ORV) chapter 1. Full chapters and reviewable PDFs are the deliverable. Manga-to-anime follows a credible manga result. Audio is secondary.

## Status 2026-12-21 evening: shipped path back at the v69 bar on the protagonist

**Result:** the shipped runner (`ri_reviewed_render.py --backend zimage --quality high`) now matches v69 on beats s03 and s04: colour dark-donghua look, period robes, single frames, the same Fang Yuan face, hair and torn green robes across panels. The run is `v6_t17c-full` under `data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning/novels/RI/adaptations/ch1/`. The verdict for each run is in `data/novels/RI/panels/ch1/VERSIONS.md`.

**What caused the bad output.** A same-seed ablation found each cause by changing one thing at a time:
- The negated `single_frame` clause produced 2-3 sub-panel collages. Z-Image runs without classifier-free guidance, so negated nouns prime the thing they forbid.
- A neutral lead with no palette gave sepia images.
- No era or dress in the prompt gave modern clothes.
- Fictional design-sheet labels ("silhouette: tall tapered outline, palette: blue silver charcoal") drew a giant shadow figure and grey scenes.

**Commits:**

| Commit | Change |
| --- | --- |
| `357b7955` | Ticket 16: Z-Image prompt without negations, per-novel world profile, 768x1152 |
| `69b228a2` | Ticket 16b: per-claim validation, partial profile |
| `e83aa527` | 16c: owner-approved per-novel style lead (`echotales bible style`) before induction |
| `9a0b6ea8`, `c33b7c6c` | Ticket 17: face anchors on wide, medium and multi-person panels from approved portraits (`persona refimg-register-cast`); the design rebuild keeps anchors |
| `161a255d` | 17b: a stale body pin resolves from the story position |
| `709c5c08` | 17c: fictional design labels stay out of scene prompts |
| `6052f5d6` | Ticket 06: captions and story positions wired in |
| `6d4695da` | Re-export from saved art |

**Data setup in the RI ch1 render DB.** Backup: `reverend-insanity-ch1.pre-t17-2026-12-21.db`.
- Personas rebuilt with ticket 07 (Fang Yuan body1/body2, split at the rebirth).
- Bible lock v2 (machine-reviewed diagnostic, like v1).
- Approved style lead v1.
- cast_v2 faces registered for both bodies.
- Face registration: `scripts/eval/ri_ch1_identity_setup.py`.

**Decision (owner 2026-12-21):** local qwen3:8b cannot induce a novel's look. It returned abstractions, then "monochrome" with unrelated evidence. So the owner-approved per-novel lead comes first, and induction is only the fallback.

**Open:**
- s01 draws Fang Yuan in a crowd instead of the accusing elder (storyboard).
- Every Fang Yuan panel wears a jade crown (the dress phrase in the lead).
- The palette is one-note crimson (no lighting curve yet).
- Teen panels before the body2 disclosure (blocks 80-82) get no face, by design.
- LotM and ORV have no owner scene gold or story contract, and no approved style lead or cast picks yet.
- Owner annotation in the Studio is still pending.

## Status 2026-12-21: regression found, finish-line plan in progress

**Regression (owner, confirmed by Claude side by side):** the 2026-12-18 chapter below (`RI_CH1_CONSTRAINED.pdf`, v2) is far worse than the 2026-12-02 v3 sentinels (`data/novels/RI/panels/ch1/v69_v3-world-anchor/`). Sheet: v69 vs v2 on the same six beats. Fang Yuan's face changes in every panel, the opening crowd looks modern, and the style is generic western comic, not dark donghua.
- **Cause:** `scripts/eval/ri_reviewed_render.py` rendered with `backend='klein', quality='preview'` and a stub style line ("painterly comic artwork..."). It dropped the v3 world style lead, the cast-pick face detailer and ControlNet; preview made no design sheets, so 0 of 64 panels had a face reference.
- **Why nobody caught it:**
  - The 12-12 frontier comparison scored ChatGPT against two newer pipelines and never included v69.
  - The v3 recipe lived only in `scripts/ceiling`.
  - No run had to beat v69 before it became "current".
- **Rule from now on:** a run becomes current only after it beats v69 on the same beats in a side-by-side sheet.
- **Fixed so far:** `4c87e2a7` ports the genre-neutral v3 lead and era negatives into `bible/world_style.py`, and the runner now defaults to Z-Image at high quality.
- **Still missing vs v3** (Astra 6.3 is planning it):
  - face detailer on wide and medium shots, and on multi-person panels;
  - fallback cast picks;
  - ControlNet depth and pose.
- **Inert:** the negative prompt does nothing on Z-Image, which runs CFG-free.

**Finish-line plan:** `~/.claude/plans/sparkling-moseying-quill-of-26477b94-3346-4e44-a98c-fc23153790a9.md`, refined by Astra 6.3 and agy. Human gold comes before any metric.

| Ticket | What | Commit |
| --- | --- | --- |
| 02 | `Letter.display_text`/`display_omit`, `Segment.story_pos` | `fa806e45` |
| 03 | Speaker-only tails, clear tail paths, 2% font floor, no dropped text | `34198d92` |
| 04 | Letters inside panels, row pages, PDF from exporter, stacked cards removed | `8bfb90de` |
| 05 | Grounded caption pass (at most 12 words, no invented names or numbers), not wired yet | `e6da9d1c` |
| 07 | Same-chapter body changes, exclusive chapter evidence bound | `b8a8deca` |
| 08 | Body picked by segment story position; `no_persona` vs `multiple_personas_unresolved` | `5fda0695` |
| 10/11 | Both silver sets in the Studio, manga-first queue, `speakers` layer, review lock | `36ad8b75` |
| 12 | Shot pacing, reaction close-ups, per-novel style anchor, indoor scenes stay indoor | `024c9484` |
| 15 | v3 world style lead restored, runner defaults Z-Image high | `4c87e2a7` |

**Open:**
- **Code:** face-detailer parity with v3; tickets 06 (wire captions and story positions into the run), 09 (per-body design sheets), 13 (pilot), 14 (full RI, LotM, ORV chapters).
- **Owner:** annotate in the Studio (http://127.0.0.1:8791, guide `data/eval/finish_line/README.md`); label the 12 frozen panels (`data/eval/finish_line/RI_ch1_owner_panel_labels.csv`).
- **Routing:** Astra plans and reviews only. Codex Sol and agy implement. Claude main plans, reviews, commits and runs GPU jobs.

The sections below describe the 2026-12-18 state.

## Start here

1. In the EchoTales checkout, inspect `git status -sb` and the current manifests. Implementation is on `master`, including `8e9cd6e9` (directing and worker limits), `5c66d79b` (RI trials), and `c7eddb25` (public README). Git uses the EchoTales name and the app uses Phantasia.
2. Open the directed RI chapter PDF and its baseline in order. Read the chapter from the local authorized copy and flag page/panel IDs for wrong action, speaker, time, identity, attire, setting, composition, and continuity. Generated pages and source text are private local artifacts.
3. Use the Claude–Codex plugin of your choice within this checkout. Have one agent own each edit and GPU operation. An independent code or visual review can use a second agent. Keep visual observations and causal claims tied to explicit comparisons. Real independent human ballots remain a separate release requirement.

## Current artifacts

Local root: `data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning/`. This tree is ignored by Git. A remote clone alone needs an authorized transfer of the necessary artifacts or a local rerun.

| Artifact | What to inspect |
| --- | --- |
| `RI_CH1_CONSTRAINED.pdf` | Directed RI chapter 1, 24 pages. This is the current complete draft. |
| `RI_CH1_CONSTRAINED_BASELINE.pdf` | Earlier constrained RI chapter 1, also 24 pages. Preserve it for comparison. |
| `novels/RI/adaptations/ch1/v1/` and `v2/` | Storyboards, panel images, manifests, receipts, and comic page PNGs. Verified 64 image hashes per run, with the same 73 storyboard slots. Nine slots are text cards. |
| `acceptance.json`, `comparison.json`, and `story_contracts/` | Planning evidence for the chapter. The board covers 86 narrative blocks and 29 protected speech/thought spans. |
| `blind_page_review/reviewer/index.html` | Offline exploratory review for the 24 page pairs in both presentation orders. Give reviewers the reviewer folder and authorized chapter context. Keep the sibling sealed directory private. No ballots have been collected. |
| `directed_webtoon_export/` | Webtoon export from the directed chapter’s saved panels. Completed with 25 scroll slices and zero lettering overflow warnings. See `export.json`. |
| `window_scene/` | New synthetic-camera test using the private RI setup. The empty room plate and receipt are present. The implementing assistant approved the plate for the fixed-camera experiment. Action generation is pending. |

The directed render combines appearance and single-frame instructions. Later seeds can change through observation history. Page preference would measure the combined workflow, while the matched pilot pairs are the evidence for individual prompt changes.

## What the experiments established

- Single-frame wording removed the unwanted frame divisions in four of five matched cases. One treatment introduced a floating head.
- Adding a shared village/weather clause to appearance constraints moved an indoor prayer outdoors. Removing that clause kept the corrected sample indoors and improved sampled robe cues. Character identity and age still vary.
- The committed [window continuity experiment](results/CONTINUITY_IMPLEMENTATION_2026-12-18.md) reused a fixed set and preserved declared background pixels for three supported composites. Foreground matting removed broad scenery patches. Identity, contact shadows, and continuity across different camera views remain open.
- The local evaluation directory contains targeted probes, including multiple angles, identity references, and matched treatments. Treat them as diagnostics for the specific claim in their report. A successful individual shot or a pixel check cannot establish chapter-level quality.
- The [directing experiment report](results/RI_DIRECTING_EXPERIMENTS_2026-12-18.md) documents the actual chapter comparisons. The generated chapter’s automatic factual visual audit is unavailable. Source checks establish evidence coverage and disclosure constraints, while rendered content still requires visual review.

## Continue the work

1. **Audit the entire RI draft.** Record blocking panel defects with the relevant source span, required visible cast, camera, set, action, and a clear pass condition. Prioritize recurring locations and defects that break the story. Use the blind review packet to compare versions, then preserve independent ballots before revealing assignments.
2. **Close the window scene.** Use one set, fixed camera, and protected window region while varying foreground actions. For a camera change, define a second approved view with consistent set landmarks, viewer side, and character screen direction. Require both pixel-region checks where applicable and visual checks for the pose, identity, edges, and geography. Reject a bad plate and keep the failed evidence. Promote a constraint only when it survives matched checks and improves the chapter.
3. **Rerender and re-export RI.** Keep the same board and renderer settings for targeted comparisons. Keep receipts, test changes on matched panels, and produce a full new PDF after corrections. Check completeness, lettering, identity, scene transitions, and recurring views. Compare the frozen small-model workflow with a larger-model baseline on equivalent inputs and judge both blind. Do not send private novel text or outputs to a provider without authorization.
4. **Run LotM, then ORV.** Local source builds and canon-review HTML are available one level above the RI artifact root. Studio canon locks require actual review. Keep the source and visual gates intact. Run each complete chapter sequentially on this laptop, save its PDF and receipts, and record failed gates explicitly. Later chapters, a three-chapter sequential run, and the B1/B2/B3 and unseen evaluations remain separate release gates. See the [release scorecard](results/COMIC_RELEASE_SCORECARD.md).
5. **Stage manga-to-anime after novel-to-manga.** Carry forward the approved set, cast, visibility, costume, and timeline. Reframe for the target aspect ratio and plan shot sizes, camera axis, duration, cuts, and screen direction before generating motion. Start with an animatic and one controlled shot sequence. The [directing and manga-to-anime plan](design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md) covers the Higgsfield reference workflows and the 8 GB path. Assess motion and visual identity before expanding.

## Laptop and jobs

- Keep `ECHOTALES_WORKERS` at the default of 2 for this laptop. Run a single GPU stage at a time with a zero-swap user systemd scope and offline model files. The admission guard pauses work under 2 GiB available RAM or at 10% memory PSI some avg10. Record pauses, RSS and PSI with their workload context. The five-image lifecycle replay reduced sampled aggregate RSS from 10,043 to 4,775 MiB with identical PNGs. This was a measured workload, and host PSI varied across runs. See the [worker inventory](results/WORKER_INVENTORY_2026-12-18.md) and [memory report and diff](results/WORKER_MEMORY_2026-12-18.md).
- The sandbox could not see NVIDIA devices. An authorized host-level `nvidia-smi` saw an RTX 4060 Laptop GPU with 8,188 MiB total and 18 MiB in use before the window run.
- The window plate was started under `ri-window-plate.service` with `MemoryMax=8G` and `MemorySwapMax=0`. It paused under memory pressure and then completed. The hash-bound `plate_review.json` records the implementing assistant’s visual check of the empty room, lattice window, and village placement. Use `scripts/eval/ri_window_scene.py --actions` through the same zero-swap host workflow to evaluate the foreground and protected region. The plate review is scoped to this experiment.
- Research regression passed **88 tests**. Webview passed **34 suites / 274 tests**. The latest core and pipeline run writes `/tmp/echotales-current-release-suite.log`. Run research separately from core and pipeline because the default pytest import mode collides on duplicate `test_ledger.py` names.
- Vercel public domain and SSO settings require access to the owner’s Vercel project. They are an external deployment gate.

Keep private inputs, the ballot key, and novel-derived media local. Commit and push code and documentation through the existing repository workflow.
