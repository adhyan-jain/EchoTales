# Coref recovery progress record (persistent; newest state at top of each table)

Updated 2026-12-10. Split discipline: P&P dev = ch 1-20, test = ch 21-61 (frozen, historically exposed, not a clean holdout).

| # | Item | State | Evidence |
|---|------|-------|----------|
| 1 | Unified scoreboard (EGIS, BookNLP, Maverick-XL) with chapter bootstrap | done (dev/test run) | data/eval/scoreboard/ |
| 2 | Discourse pronoun linker + ablations + operating points | done on dev, opt-in | data/eval/pronoun_discourse_*_dev.json |
| 3 | Reversible surface reassignment (name-cluster correction mechanism) | done, detector pending | resolve/correction.py |
| 4 | Studio adapter + validator (stable unknown ids, reveals, legacy) | done | eval/studio_adapter.py, tests |
| 5 | Speaker / addressee / pronoun measured as separate tasks | todo | |
| 6 | Per-category gates (1st, 2nd, 3rd, possessive, reflexive), risk-coverage, matched coverage | todo | |
| 7 | Correlated-error control (speaker error must not taint a whole conversation) | todo | |
| 8 | Nominal / relational resolution (4% correct on dev) | todo | |
| 9 | fastcoref env reproducible and isolated | todo | |
| 10 | Gold-label noise log (no label edits) | todo | |
| 11 | Two known test failures investigated | done | paths test was environment-dependent (local data/scratch/kb DB), now hermetic. Ruff 233 vs baseline 202: rise predates this work (202 at 0198a72a, 232 at b28eee5b), mine was +1, fixed; remaining ~151+ not mine and baseline file not edited |
| 12 | Bootstrap dependency analysis | todo | |
| 13 | Freeze configs, one test run | todo | |
| 14 | LitBank / LotM / ORV / RI evaluations | todo | |
| 15 | Requirement audit, V7 prep, handoff docs | todo | |
