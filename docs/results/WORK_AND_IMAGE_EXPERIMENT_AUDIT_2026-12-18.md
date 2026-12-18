# Work and generated-image experiment audit — 2026-12-18

**Later update:** [Continuity implementation and image evidence](CONTINUITY_IMPLEMENTATION_2026-12-18.md) supersedes the in-progress source/plan statuses below. RI planning completed at 68 panels / 25 pages; LotM and ORV source rebuilds completed. Seven additional local diffusion generations tested window continuity, followed by three CPU matte composites without additional diffusion. The nine-image count below describes the earlier reasoning experiment only. Artistic parity and full-chapter image acceptance remain unproven.

## Main finding

The implementation/review work and next-step planning have produced working local execution and comparison tools. **The central quality goal has not yet been demonstrated:** we do not have independent evidence that project-supported small models outperform the source-only baseline, and no requested full novel chapter has completed image generation.

Priority is **complete RI chapter 1 → complete LotM chapter 1 → complete ORV chapter 1**. Audio is secondary. Manga-to-anime is a later plan.

## Progress by deliverable

| Deliverable | Verified state |
|---|---|
| Original Astra blueprint audit | Completed; earlier production-completion claims corrected |
| Earlier review fixes | Landed by the owner in `10409aeb`; retain the historical review report |
| Six findings against `69514b4f` | Implemented working-tree fixes and regression coverage |
| Model inventory | Content/version-bound inventory and inference checks implemented; incomplete optional Turbo cache excluded from admitted artifact roles |
| Failure recovery | Interrupted publication tests added; failed source drafts retained; bounded smaller-window source replan implemented |
| Native Astra 6.3 planning/review | Completed; no agy invocation |
| Original-text local miniature | Three panels, comic/webtoon exports, source checks and resume completed |
| Matched image comparison | Three pairs generated, then regenerated with stronger validation; no human ballots |
| RI full chapter source rebuild | Completed through the normal current pipeline, on a fresh scratch DB |
| RI full chapter planning | Running at audit time; confirmed live after daemon restart |
| Requested full-chapter image runs | **0 of 3 complete** |
| Independent artistic acceptance / frontier parity | Not established |
| Manga-to-anime implementation this turn | None; future plan only |

The planning document is [Externalized directing now; manga to anime next](../design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md). It starts with novel-to-manga, then source-grounded action, visibility/POV, sequence choices and image feedback. The later stages are an animatic, limited animation and at most two admitted I2V trials. It is not a claim those improvements have already shipped.

## Code changes since the latest owner update

- Embodiment uses the existing core resolver with reader disclosure, timeline and certain-interval rules. Ambiguous story ranges remain unresolved.
- Unmatched multi-actor B2 runs are capability probes, excluded from matched comparisons. Sequence evidence requires complete matched groups with at least two shots; absent sequence labels no longer bypass shortfall flags.
- B3 pairs complete equal-content spans at common page boundaries. Every panel and tail page is retained.
- Failed disk verification cannot replace the existing model lock or report successful creation. Model artifacts include checkpoint hashes, required weight files, installed versions and active-path checks.
- Production image, director, TTS, ASR and embedding paths gained relevant lock checks. Optional incomplete artifacts are not treated as usable checkpoints.
- Recovery tests exercise design, storyboard, sequence, manifest, spatial, lettering and timeline publication failures.
- Explicit pronunciation decisions reach synthesis; source text is retained. No live audio experiment was performed.
- Added a guarded full source-build runner using the existing provider override and normal CLI build. It refuses existing/canonical database targets and retains resource traces.
- Added source-only image ablation tooling with preflight, original execution-digest checks, conditioning hashes, output dimensions, immutable inputs and sealed swapped-order sheets.

No changes were committed during this work. Existing unrelated user edits were preserved.

## Exactly which generated-image experiments ran

All cases below used original miniature text, not private novel material. No Higgsfield generation, paid API, hosted runtime model or new model download was used.

| Experiment | Images generated | What changed | What was observed |
|---|---:|---|---|
| Integrated miniature | 3 | Qwen3 8B planning → project sequence/compilation → Z-Image | Three source-linked panels and both exports completed; resume reused accepted renders |
| Exploratory source-only ablation | 3 | Replace compiled visual instructions with the full short source text | Matched final seeds, dimensions, references and controls; validation review exposed missing checks |
| Strengthened source-only ablation | 3 | Same baseline after adding model preflight, original digest/conditioning and PNG dimension checks | Three valid comparison pairs; independent visual ballots still missing |
| Resume test | 0 new images | Repeat completed miniature with resume | Accepted images/hashes reused |
| Initial run outside zero-swap scope | 0 | Incorrect launch context | Admission refused it; rerun used `MemorySwapMax=0` |

**Total: nine new experimental images.** The two baseline runs repeat the same three cases; they are not six independent cases. The validated packet is the current comparison artifact.

This is a dispatch/prompt ablation. It preserves reference and spatial support, so it does not isolate the value of retrieval, reference creation or sequence search. The baseline receives the miniature's full chapter text, while supported prompts select/direct individual beats. No numerical preference gain is claimed.

## Image findings and limits

Visual inspection of the supported images found:

- A legible stylized pond/seed establishing view.
- A later image with long hair and a brush-like tool despite source short hair and brushing hair away from clothing.
- Literalization of the lantern flower as a lantern-like object; this also appears in baseline output.

The baseline can preserve short hair better in an inspected image. The supported sequence has differentiated framing, but this sample does not establish overall superiority. Source-link correctness and a protected phrase in a prompt do not prove the corresponding pixels are correct.

Not performed: independent blind voting; a complete six-scene study; identity/costume accuracy scoring; a calibrated semantic-critic experiment; targeted visual correction trials; a fresh renderer tournament; a ControlNet, LoRA or best-of-N ablation; manga-to-anime/I2V experiments. Existing historical repository experiments are not counted as experiments performed in this work.

## Measured local resource results

| Stage | Sampled peak | Device total / ceiling |
|---|---:|---|
| Miniature Qwen3 8B director | 6,168 MiB | 8,188 / 7,680 MiB |
| Supported Z-Image stage | 7,027 MiB | 8,188 / 7,680 MiB |
| Validated source-only Z-Image stage | 7,025 MiB | 8,188 / 7,680 MiB |
| Fresh full RI chapter 1 source build | 6,178 MiB | 8,188 / 7,680 MiB |

Production experiments used zero-swap scopes and offline Hugging Face flags. Samples are observations, not a hardware quota. Existing system-wide swap use is not evidence that these zero-swap inference scopes used swap.

## Full novel chapter work

The initial canonical snapshots had no canon locks and no current successful build stamps. Their old cached boards were not accepted as production-ready. All canonical DBs were left untouched.

A full RI chapter 1 planning attempt on the legacy scratch snapshot failed source coverage before rendering. Rejected drafts are now retained for diagnosis, and one smaller-window replan is permitted without weakening source checks. A later legacy retry was stopped after the current-build prerequisite was identified; it is not a completed chapter run.

The fresh RI build used the actual normal pipeline, not manual stamp assignment:

- One complete ingested chapter: **92 raw blocks**, **86 story blocks**.
- All normal source-build stages completed; pipeline version is current.
- **52 local model calls**, **151.7 seconds** reported stage time.
- Reader examined 29 quoted spans and explicitly retained unresolved cases rather than preserving guesses.
- Current review queue: **14 flagged speaker items**.
- Full storyboard planning against this fresh source is running in `run-p2849850-i2750441.scope` at audit time. After restart it was confirmed active with 6,168 MiB device usage.

Canon review/lock is still absent. The code enforces it through `review_gate.unlocked_reason`; no human approval or lock has been fabricated. Actual image/page acceptance is also outstanding. LotM and ORV remain queued after RI acceptance.

## Validation ledger

- Broad Python/evaluation run: **4,274 passed, 2 failed, 3 skipped, 1 xfailed**. The two failures were obsolete fake TTS fixtures expecting `from_pretrained` after local pinned loading changed to `from_local`.
- Those fixtures were updated; the full hardware module then passed **23 tests**.
- Final hardware/source-production/lint/build-runner checks passed **43 tests**.
- Source planner/director/source-validation/lint checks after the full-chapter recovery change: **89 passed**.
- Earlier affected production/model-lock/recovery/audio/B2/B3 run: **97 passed**.
- Comparison/model-lock/lint focused runs also passed. These counts overlap and must not be added.
- No post-final-edit all-suite green result is claimed. No new web UI code was changed; earlier web results remain historical.

## Evidence locations

- [Validated comparison gallery](/tmp/echotales-reasoning-demo/source-comparison-validated/index.html)
- [Validated comparison report](/tmp/echotales-reasoning-demo/source-comparison-validated/report.json)
- [Frozen comparison inputs](/tmp/echotales-reasoning-demo/source-comparison-validated/freeze.json)
- Miniature run: `/tmp/echotales-reasoning-demo/run-kkecmpts/novels/smoke-lantern/adaptations/ch1/v1`.
- Source rebuild: `data/scratch/full_chapter_acceptance_2026-12-18/current_build/reverend-insanity-ch1.db` and `.build-trace.json`.
- Full RI plan log: `/tmp/echotales-ri-ch1-current-full-plan.log`.
- Queue: `data/scratch/full_chapter_acceptance_2026-12-18/queue.json`.

Temporary paths may not survive machine cleanup. Novel-derived material remains local and is not committed into public documentation.
