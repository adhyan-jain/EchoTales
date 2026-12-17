# Production completion review — 2026-12-17

## Scope and verdict

Reviewed the completion work in `32145cf5..787d4734`, related production trust boundaries, and the original Astra blueprint (session `01a27018-7aef-7f02-a874-0086d5be949f`, sections 15, 18, 23 and 24). The implementation review and requirements review were performed separately. Existing user edits were preserved.

**The blueprint is not production-complete.** The supported classification is a limited draft release. Stub tests and individual real-model probes cannot establish the blueprint's final quality and operational gates.

## Verified defects corrected

| Area | Defect | Correction |
|---|---|---|
| Visual retrieval | Zero history limit returned all records | Zero returns no records |
| Disclosure | Missing/nonfinite chapter positions and incomplete block positions bypassed cutoffs | Bounded queries exclude unknown positions |
| Arc aggregation | Different novels could share memory | Mixed-novel input is rejected |
| Planning integration | Prior memory was summarized only after rendering | Load before planning; expose bounded prior records as unverified creative context |
| Klein identities | Unprovenanced images and positional provenance could condition the wrong actor | Require explicit actor/path/hash mapping; producer emits path |
| Reference receipts | An applied anchor with no expected hashes passed | Incomplete anchor receipts fail |
| Infographic coverage | Partially parsed text discarded unmatched lines | Require complete parsing or preserve source in a screen card |
| Infographic labels | Fixed labels silently truncated | Fall back to fully wrapped source when compact layout cannot fit |
| Numeric graphics | Dates, negative percentages and over-bound ratios became bars | Require an unambiguous valid numeric bound |
| Shot rationale | Negated/ambiguous shot mentions overrode framing | Abstain on those rationales |
| Audio coverage | Plans included spans excluded from audio | Production plans include manifest spans only |
| Audio direction | Resolved intensity was replaced with 1 | Preserve resolved intensity |
| Audio truthfulness | Self identity labeled as body; fabricated pause/overlap defaults | Unknown body and timing remain explicitly unresolved |
| Test guards | Broad KeyError handling hid unrelated gold-data regressions | Check required database existence explicitly |
| Blind ballots | Judges could score disjoint subsets and obtain an eligible result | Require full ID coverage per judge and submitted axis |
| Resume dependencies | Model/compiler changes could reuse old images | Include verified renderer dependencies and source digests in cache identity |
| Cross-version reuse | Weaker receipt validation than same-version reuse | Require complete matching execution receipts |
| Fresh/retry dispatch | A stub or wrong-backend receipt could satisfy prompt checks | Require complete execution metadata and exact expected renderer specification |
| CLI resume | Duplicated run digest omitted new rendering dependencies | Match adaptation cache identity in CLI |
| Release scorecard | Text-only panels incorrectly required diffusion receipts | Recognize source-bound composed text panels |
| Export gate | One format and reordered layouts could pass coverage | Require comic and webtoon, with exact panel order |
| B2 resource evidence | Over-budget device peak could remain eligible | Reject peaks above 7,680 MiB |

The suspected browser ballot-newline defect was a false positive. Executing the generated JavaScript confirmed valid CSV; regression coverage preserves that behavior.

## Blueprint requirements still requiring evidence

| Phase | Assessment |
|---|---|
| 0 | Admission and pinned checks exist; a final immutable configuration/model inventory and complete evaluation freeze remain unverified |
| 1 | Production seams, protected compilation, receipts and resume exist; final complete offline generation and interruption at every stage need evidence |
| 2 | Grounded planning and exact graphics exist; difficult exposition and later-chapter acceptance need real evaluation |
| 3 | Sequence/page planning exists; four-concept B1, thirty-page B3 and independent storyboard acceptance are unverified |
| 4 | Both backends exist; full 36-shot/six-sequence matched comparison is incomplete; current B2 runner supports single-character cases |
| 5 | Image-bound memory and bounded correction exist; full multi-genre chapter runs and semantic observation remain unverified |
| 6 | Optional learned extensions may stay disabled; no unsupported training or calibrated-judge promotion is justified |
| 7 | Six representative chapters, sequential three-chapter production, once-only unseen scorecard, and final release freeze remain incomplete |
| 8A | Audio performance artifact corrected; body resolution, pronunciation, narrator perspective and realized timing are not fully integrated interpretation/beat records |

## Human and external boundaries

LotM/ORV Studio canon review must remain a human decision. Independent human ballots cannot be generated by an agent. Live GPU chapter runs depend on an admitted local runtime and approved canon; no new live quality result is claimed here. Vercel public domain and SSO remain account configuration, not a repository setting.

These boundaries are additional to the incomplete release evidence above. They must not be described as the only remaining work.

## Validation

Validation results are recorded after the final source changes. Initial sandbox HTTP errors were due to blocked socket creation; the suite was rerun with local-server access. Web tests passed serially (34 suites, 274 tests); the simultaneous run had timeout failures. Final Python and focused evaluation results are appended below when complete.

Final focused checks: **90 integration/audio/breakdown tests passed**, **57 memory/graphics/ballot/evaluation tests passed**. The last CLI import-order correction was followed by **19 passing lint-ratchet and CLI tests**. These focused runs validate edits made while the broad Python run was in progress; the broad result alone is not represented as a post-final-edit run.

Broad Python run: **4,244 passed, 3 skipped, 1 xfailed** in 399.92 seconds, with two dependency deprecation warnings. Web: **34 suites, 274 passed** in the serial run. Final changed-path checks: **90 integration/audio/breakdown**, **57 memory/graphics/ballot/evaluation**, and **19 CLI/lint-ratchet** tests passed. `git diff --check` and targeted Ruff passed; the repository lint baseline was not raised. No live GPU chapter, human ballot or Vercel configuration result is claimed.
