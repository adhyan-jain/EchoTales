# Phantasia visual adaptation handoff

**Goal:** Produce a readable, visually coherent full-chapter novel-to-manga adaptation with small local models on an RTX 4060 Laptop GPU (8 GB VRAM, 15 GB host RAM). Test whether explicit narrative state, direction, and continuity constraints close the quality gap with larger-model workflows. Finish Reverend Insanity (RI) chapter 1 first, then Lord of the Mysteries (LotM) chapter 1, then Omniscient Reader’s Viewpoint (ORV) chapter 1. Full chapters and reviewable PDFs are the deliverable. Manga-to-anime follows a credible manga result. Audio is secondary.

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
