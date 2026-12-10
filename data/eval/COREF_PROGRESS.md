# Coref recovery progress record (persistent; newest state at top of each table)

Updated 2026-12-10. Split discipline: P&P dev = ch 1-20, test = ch 21-61 (frozen, historically exposed, not a clean holdout).

| # | Item | State | Evidence |
|---|------|-------|----------|
| 1 | Unified scoreboard (EGIS, BookNLP, Maverick-XL) with chapter bootstrap | done (dev/test run) | data/eval/scoreboard/ |
| 2 | Discourse pronoun linker + ablations + operating points | done on dev, opt-in | data/eval/pronoun_discourse_*_dev.json |
| 3 | Reversible surface reassignment (name-cluster correction mechanism) | done, detector pending | resolve/correction.py |
| 4 | Studio adapter + validator + goldset conversion + eval/recalibrate entrypoint | done | eval/studio_adapter.py, scripts/eval/ri_gold_eval.py, tests; wiring verified, scoring refuses < 150 gold mentions per split |
| 5 | Speaker / addressee / pronoun measured as separate tasks | done (dev) | scripts/eval/discourse_tasks.py, data/eval/pronoun_discourse_tasks_dev.json: speaker verb_adjacent 74%, same_paragraph 77%, two_party 43%, alt_addressee 47%; addressee vocative 50%, alt_prev_speaker 50% |
| 6 | Per-category gates, risk-coverage, matched coverage | done (dev) | cross-fitted calibrated confidence per category x route x depth; points high_precision 0.65, balanced 0.5, experimental 0; matched coverage vs BookNLP not possible (no confidence, 96% coverage), documented |
| 7 | Correlated-error control | done (dev) | chain depth tracked per attribution; depth 2 addressee accuracy 27% vs 78% at depth 1; max_chain_depth gate and depth in evidence_json, default off |
| 8 | Nominal / relational resolution (4% correct on dev) | investigated, negative | data/eval/nominal_bottleneck_dev.json, oracle_ceiling_dev.json: nominals = 7% of gold, ceiling +7.0 LEA F1; recency 8.7%; no explicit kin evidence in text; nothing enabled |
| 9 | fastcoref env reproducible and isolated | done | scripts/eval/fastcoref_env/ (pinned requirements, setup.sh), fastcoref_compat.py, isolation test; load verified offline |
| 10 | Gold-label noise log (no label edits) | done | scripts/eval/gold_noise_suspects.py, data/eval/gold_noise_suspects_pnp.json: no punctuation-split identities; surface ambiguity (Miss Bennet 30/29) and 9 who/whom typed as PRON; labels untouched |
| 11 | Two known test failures investigated | done | paths test was environment-dependent (local data/scratch/kb DB), now hermetic. Ruff 233 vs baseline 202: rise predates this work (202 at 0198a72a, 232 at b28eee5b), mine was +1, fixed; remaining ~151+ not mine and baseline file not edited |
| 12 | Bootstrap dependency analysis | done | data/eval/bootstrap_check_dev.json: with-replacement chapter bootstrap is biased on cross-chapter clusters (LEA F1 +1.9 BookNLP, +5.2 EGIS, paired sign flips). Scoreboard now reports half-sampling paired intervals as primary; earlier paired CIs in pnp_dev/test.json are superseded for sign claims |
| 13 | Freeze configs, one test run | done | frozen at 40630b53; data/eval/scoreboard/pnp_{dev,test}_final_*.json; EGIS test LEA F1 27.1 best vs BookNLP 37.0 (BookNLP ahead, CI excludes 0) |
| 14 | LitBank / LotM / ORV / RI evaluations | LitBank done (scored); LotM/ORV/RI behaviour only (silver or in-progress gold, no accuracy claim): data/eval/discourse_behavior_other_novels.json, link rate ch1-6 balanced LotM 27%, ORV 2.8%, RI 34%, alias_binding untouched | LitBank 80 untuned docs: LEA F1 17.6 (no linker) -> 21.4 / 26.2 / 26.8 (high_precision / balanced / experimental), wrong per 100 gold 1.1 -> 3.7 / 6.4 / 6.9; data/eval/litbank_discourse.json |
| 15 | Requirement audit, V7 prep, handoff docs | audit and V7 prep done; handoff todo | knowledge/contract_check.py (validator + versioned wire form, 2 tests); | data/eval/requirement_audit.json (10 verified, 4 unverified, 5 partial, 1 annotation-dependent) |

## When the owner's RI gold is ready (all read-only on data/gold/ri_studio/, no label is created or changed)

```bash
source .venv/bin/activate
python -m echotales.pipeline.eval.studio_adapter validate --db data/db/reverend-insanity.db   # schema, offsets, unknown ids, reveals
python -m echotales.pipeline.eval.studio_adapter derive --out data/scratch/ri_gold_derived     # versioned manifest + identity view
python scripts/eval/ri_gold_eval.py eval --db data/db/reverend-insanity.db                     # detection + linking per dev/test split
python scripts/eval/ri_gold_eval.py recalibrate --db data/db/reverend-insanity.db              # fit on dev, report on test, candidate model to data/scratch/
```
Each scored split needs >= 150 confirmed mentions, otherwise it is reported as `insufficient_gold`, not as a score.
Promotion of a recalibrated ScoringModel, sign-off and any evidence-driven correction need the owner.
Known annotation findings (not edited): in the current 3-mention workspace, "Fang Yuan" and "Spring Autumn Cicada"
carry no identity, and the item is typed `character`.
