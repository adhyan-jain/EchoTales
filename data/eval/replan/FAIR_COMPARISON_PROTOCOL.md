# Fair-comparison protocol (owner requirement, 2026-12-10)

Owner instruction: "Make sure the comparison isn't biased in any way". This protocol is written **before** any re-scoring. Every headline comparison in the final audit must come from `scripts/eval/fair_compare.py`, implemented by an agent that built none of the compared systems. Earlier numbers stay in the record, labelled "pre-protocol".

## Biases identified in the comparisons made so far

| # | Bias | Affects | Fix |
|---|---|---|---|
| B1 | **Tuning asymmetry.** EGIS configs were tuned on P&P dev, and WP5 tuned on LitBank-80; external systems were never tuned on either | every EGIS vs external comparison on LitBank-80, plus P&P dev | Headline claims come only from data no compared system was tuned on: P&P test (exposed, see B5) and the untouched LitBank-20 holdout. LitBank-80 is reported as "EGIS-tuned, biased in EGIS's favour" |
| B2 | **Training contamination.** BookNLP's coref model (and possibly f-coref/Maverick variants) may have been trained on LitBank | any LitBank comparison | Record each system's training data. A system trained on LitBank is marked "contaminated" on LitBank and excluded from LitBank headline claims. If its training split is known, score it only on documents it never saw |
| B3 | **Mention-scope asymmetry.** BookNLP was scored on person clusters only, Maverick on all clusters, and EGIS on its own entity scope | all P&P comparisons | Each system is filtered with the same rule matching the gold's annotation scope (BOOKCOREF characters = persons; LitBank coref covers all entity types, so evaluate all and person-only separately). The rule is declared per dataset, not per system |
| B4 | **Proxy wrong-merge metric.** The majority-gold proxy undercounts errors in very large clusters, so it favours systems that build big clusters | "fewer wrong merges" claims | Use exact pairwise link precision/recall (MUC-style link counting: a predicted link between mentions of different gold entities is a false merge, and a gold link missing from the prediction is a split), plus LEA/CoNLL. The proxy is kept only as a secondary column |
| B5 | **Multiple comparisons and post-hoc selection.** Many EGIS configs were scored on the same P&P test, and the best is then quoted | P&P test claims | Declare **one primary configuration** before re-scoring. Report all others as secondary, with Holm-Bonferroni correction over the family of configs vs each baseline. P&P test is labelled "exposed" |
| B6 | **Alignment loss.** Each system's spans are mapped onto gold tokens differently | all | Report per system the % of predicted mentions aligned exactly, partially, or lost. Use the same alignment code for every system |
| B7 | **Coverage asymmetry.** Systems link different fractions of mentions; BookNLP exposes no confidence | wrong-merge and precision claims | Always report coverage beside precision. Matched-coverage claims are allowed only between systems that both have a confidence ordering. Otherwise compare full-output metrics only and say so |
| B8 | **Mention detection differences** | all | Report end-to-end scores and a gold-mention-conditioned score (every system restricted to gold mention spans) |
| B9 | **Different model resources** (size, GPU) | runtime claims | Report params, RAM, VRAM and time per system. BookNLP is run locally with the same hardware for timing |
| B10 | **Precomputed vs local runs** | BookNLP | Use the local BookNLP run as the primary BookNLP row. The precomputed BOOKCOREF row is shown for reference, with differences explained |
| B11 | **Unit of resampling** | CIs | Paired half-sampling over chapters (P&P) or documents (LitBank), plus a paired sign-flip permutation test on the same units. The with-replacement chapter bootstrap is not used (biased, see `bootstrap_check_dev.json`) |
| B12 | **Reporting selection** | prose | Every metric is reported for every system, including the ones where EGIS loses. No metric is dropped after seeing results |

## Primary configuration (declared now, before re-scoring)

- **Primary EGIS system:** the current best runnable stack, frozen at the commit that precedes `fair_compare.py`'s first run. That stack is EGIS + discourse experimental + f-coref proposal checker (`hybrid_high_coverage`) + WP5 provisional chains (`wp5_max_coverage` threshold 0.05), BookNLP as an extra proposal source only if WP11 has passed its dev gate by then.
- **Primary baselines:** local BookNLP, raw f-coref, and EGIS without proposals (experimental).
- **Primary metric:** LEA F1. **Co-primary:** exact pairwise false-merge rate per 100 predicted links.
- **Primary dataset for the generalisation claim:** LitBank-20 untouched holdout, scored once. BookNLP is excluded from it if contaminated (B2).
- **Primary dataset for the book-scale claim:** P&P test, labelled exposed.

## Audit deliverable
- `data/eval/replan/fair_comparison.json`, plus a table in the final audit. For every row: system, training data, tuned-on, contamination flag, mention scope, alignment coverage, coverage, LEA/CoNLL/MUC/B3/CEAFe, exact false-merge and split rates, gold-mention-conditioned LEA, CIs, permutation p, and Holm-adjusted p.
- A bias checklist with B1-B12 each marked satisfied or not, with evidence.
