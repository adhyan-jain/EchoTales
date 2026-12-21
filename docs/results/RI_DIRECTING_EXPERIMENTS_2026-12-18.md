# RI directing experiments and current evidence

## Full constrained chapter

The accepted local Qwen3 8B board covers 86 narrative blocks and 29 protected speech/thought spans. It uses 73 panels, including nine exact-source text cards. Klein generated all 64 image requests. The first constrained PDF has 24 pages and zero exporter overflow warnings. Image receipt hashes were verified after export.

The reviewed source contract removes the old wrong-speaker and absent-character failures. It does not certify rendered identity, wardrobe, background geometry or visual action. The automatic factual vision check held roughly 6 GiB of host RAM and paused below the 2 GiB admission floor. That worker was terminated to release memory. The manifest records the audit as unavailable. No visual acceptance is claimed from that run.

## Matched image experiments

These are small local interventions inspected by the implementing assistant. They have no independent ballots. Baselines and treatments share seeds, dimensions, reference paths and the Klein renderer. Prompts differ only by the documented clauses.

| Experiment | Images | Observed outcome | Remaining problem |
|---|---:|---|---|
| Explicit continuous frame instruction | 5 baseline / 5 treatment | Four baselines had visible internal frame divisions. All four treatments removed those divisions. | One treatment introduced a large floating head. This does not establish overall preference or fidelity. |
| Persistent source clauses, including village weather | 4 baseline / 4 treatment | Green robes and white ceremonial clothing became more explicit. | A shared weather-and-village clause moved the indoor prayer and elders outdoors. Rejected as a combined treatment. |
| Appearance clauses with the environmental clause removed | 4 baseline / 4 treatment | Fang Yuan's sampled robe becomes green. The chief's sampled robe becomes white, with gray hair. The elders remain indoors and in white. | Faces and room details vary. The young Fang Yuan sample is a silhouette and cannot establish facial age or identity. |

The framing directive is available as an explicit per-chapter render-contract option. It preserves an explicitly described montage, split screen, diptych or triptych. The appearance rules are restricted by source key, source evidence, disclosure position, actor visibility and source-block range. A rule for Fang Yuan does not apply to the clan head or the hidden eyes. The rejected environmental clause remains in the first experiment record and is absent from the corrected contract.

## Local artifacts

All paths below are relative to data/scratch/full_chapter_acceptance_2026-12-18/reviewed_planning.

- storyboard.json, storyboard.meta.json and acceptance.json contain the accepted planning result and source checks.
- comparison.json records the original and constrained planning failures and the accepted counts.
- RI_CH1_CONSTRAINED_BASELINE.pdf preserves the 24-page first constrained render.
- novels/RI/adaptations/ch1/v1 retains its images, requests, receipts and manifest.
- single_frame_probe contains the five matched framing pairs and experiment record.
- render_facts_probe retains the failed environmental-clause intervention.
- render_facts_probe_corrected contains the four corrected comparisons.
- render_facts_corrected.json contains the corrected appearance clauses.
- novels/RI/render_facts/ch1.json enables the corrected clauses and frame policy for a full trial.

The combined full trial completed with a 24-page PDF at RI_CH1_CONSTRAINED.pdf and render artifacts under novels/RI/adaptations/ch1/v2. It changes both appearance clauses and framing, and later panel seeds may change through the existing observation history. It is a complete-pipeline comparison, not an isolated causal test of either intervention. Independent blind judgments and a matched larger-model comparator are still missing. High-parameter quality and geometric scene continuity remain unproven.
