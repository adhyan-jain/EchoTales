# Comic release scorecard

Reviewed 2026-12-17. **Current classification: limited draft; production release not established.** Historical stub totals in the completion handoff do not substitute for these gates. No new GPU or human quality results are asserted here.

| Blueprint requirement | Current evidence / status | Remaining acceptance |
|---|---|---|
| Protected request and dispatch integrity | Packaged compiler/worker receipts and synthetic coverage tests | Final run audit with no silent protected-field drops and exact dispatch matching. |
| Compatibility and recovery | Existing core/pipeline/web suites; focused regression coverage | Record final-suite results and force interruption at every production stage. |
| Hardware and local operation | Isolated renderer admission probes documented in `ADAPTATION_GUIDE.md` | Full network-disabled generation; verified placement, no swap, no measured device ceiling violation, exclusive residency. |
| Final configuration | Renderer pins exist | Immutable code/config/model freeze and complete installed-model inventory. |
| B1 / B3 | Design and page planning implemented | Independent cast/pose design review, thirty-page flow comparison and diverse storyboard acceptance. |
| B2 | Isolated matched pilot; no independent acceptance | Required 36 paired shots and six sequences, including multi-character reference binding; justified default/routing. |
| Six representative chapters | Not established by completion handoff | Opening and later chapters each for RI, LotM and ORV, with exposition and temporal/viewpoint difficulty. |
| Sequential production | Not established | Uninterrupted three-chapter run with persistent continuity and resumability. |
| Frozen unseen evaluation | Protocol tooling exists | Freeze before ballots, once-only reserved evaluation, publish raw counts and provenance without retuning on holdout. |
| Human review and canon | Explicitly open | Studio canon review/locks, two independent blind judges and owner default-transition approval. |
| Product exports | Synthetic/local smoke artifacts exist | Comic and webtoon from the same accepted full adaptations. |

Use `scripts/eval/production_scorecard.py` for run-integrity auditing and `scripts/eval/adaptation_benchmark.py` for frozen evaluation. Neither script creates independent judgments. Keep novel-derived evidence local.

Blueprint section 15.6 quality percentages are proposed targets, not observed results. Report denominator sizes, confidence and failed categories. Missing evidence is unverified, never a pass. Vercel domain/SSO remains an external deployment task and cannot close comic quality gates.

Engineering review validation (2026-12-17): broad Python run **4,244 passed, 3 skipped, 1 xfailed**; web **34 suites / 274 tests passed** serially. Later source edits received focused regression runs (90 integration/audio/breakdown, 57 memory/graphics/ballot/evaluation, 19 CLI/lint-ratchet tests). See [review details](PRODUCTION_COMPLETION_REVIEW.md). These are compatibility evidence, not human or live-model quality acceptance.
