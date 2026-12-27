# docs/

Start with `HANDOFF.md` ("Pick up here - 2026-12-12") and `design/master_plan.md`; the goal is D84/D85 in `design/decisions.md`; everything else is grouped by purpose.

| File / folder | Read it when |
|---|---|
| [`HANDOFF.md`](HANDOFF.md) | picking up work: current goal, measured gap to the ChatGPT baseline, failed trials, owner-only items |
| [`EVOLUTION.md`](EVOLUTION.md) | needing historical rationale: the numbered, append-only log of decisions and reversals |
| [`design/`](design/) | changing the system: [`master_plan.md`](design/master_plan.md) (**active plan**; `v68_plan.md` is superseded), [`decisions.md`](design/decisions.md), [`PRD.md`](design/PRD.md) (**what the product must do**), [`architecture.md`](design/architecture.md) (bitemporal model, `state_of()`, ten non-negotiables), [`community_roadmap.md`](design/community_roadmap.md), [`plans.md`](design/plans.md) (original spec reference), [`details.md`](design/details.md), [`VISUAL_RENDERING.md`](design/VISUAL_RENDERING.md), [`video_plan.md`](design/video_plan.md) |
| [`results/`](results/) | citing a number: [`RESULTS_2026-12.md`](results/RESULTS_2026-12.md) (scoreboard), [`INTERSTAGE_LOSS_AUDIT.md`](results/INTERSTAGE_LOSS_AUDIT.md), [`FINAL_EVIDENCE_TABLE.md`](results/FINAL_EVIDENCE_TABLE.md), [`CANONICAL_RUN.md`](results/CANONICAL_RUN.md), [`EXPERIMENT_RESULTS.md`](results/EXPERIMENT_RESULTS.md), [`ABLATIONS.md`](results/ABLATIONS.md), [`GOLD_AND_ANNOTATION.md`](results/GOLD_AND_ANNOTATION.md) |
| [`research/`](research/) | choosing what to research: [`DECISION_LOG.md`](research/DECISION_LOG.md), [`CONVERGENCE.md`](research/CONVERGENCE.md), [`EXPERIMENT_STATUS.md`](research/EXPERIMENT_STATUS.md), [`RESEARCH_ARENA.md`](research/RESEARCH_ARENA.md), [`ENGINEERING_NOTES.md`](research/ENGINEERING_NOTES.md) |
| [`status/`](status/) | checking architecture & readiness: [`CURRENT_ARCHITECTURE.md`](status/CURRENT_ARCHITECTURE.md), [`STATUS.md`](status/STATUS.md) |
| [`paper/`](paper/) | paper / journal materials (`docs/paper/journal/main.tex`, tables, figures, prior art) |
| [`archive/`](archive/) | superseded plans (`agy_implementation_plan.md`, `adaptation_director_plan.md`, `consistency_plan.md`, `COMPLETION_PLAN.md`), validation passes, refactor report, prior handoffs |
| `private/` | gitignored: patent packet (`private/IP/`) and embargoed drafts. Never commit |

Rules keeping `docs/` usable:
- **One place per kind of thing.** Experiment write-ups -> `results/`, system status -> `status/`, measurements -> `data/eval/`, gold sentinels -> `data/gold/sentinels/`.
- **Measured, not asserted.** Every claim cites a `data/eval/` file or image-level gate report. Uncalibrated checks report `UNVERIFIED`.
- **Superseded, not deleted.** Older plans move to `archive/` rather than silently overwriting history.

[Chapter adaptation guide](results/ADAPTATION_GUIDE.md): experimental CLI and Studio workflow, local prerequisites, recovery and measured limits.

2026-12-18: [Review fixes and live reasoning demonstration](results/PRODUCTION_REVIEW_FIXES_2026-12-18.md); [externalized directing and later manga-to-anime plan](design/EXTERNALIZED_DIRECTING_AND_MANGA_ANIME_PLAN.md).

2026-12-18 followup: [Persistent scene continuity implementation and image evidence](results/CONTINUITY_IMPLEMENTATION_2026-12-18.md). Includes rejected rectangular composites, CPU matte refinement, exact background checks and current whole-chapter limits.
