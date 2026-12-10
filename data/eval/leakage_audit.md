# Leakage and exposure audit, coref recovery (2026-12-10)

Scope: P&P BookCoref (dev ch 1-20, test ch 21-61), LitBank (80 docs, `i % 5 != 0`), RI Studio gold. Checked by reading
the code paths named below, not by assumption. "Exposure" = the split influenced a decision; "leak" = information from
a held-out source reached a prediction.

## Findings

1. **P&P test ch 21-61 is NOT a clean holdout.** Earlier sessions scored EGIS on the whole book (`egis_verify.py`
   ingests all chapters; `data/eval/egis_verification.json`), tuned E1 (precision tuning, `e1_verification.json`) on
   runs that included it, and compared against BookNLP/Maverick-XL on it. Test results are therefore reported as
   "historically exposed". Nothing in this work (discourse linker, gates, calibration) was fitted on ch >= 21.
2. **Dev runs are prefix-only.** `scripts/eval/egis_spans.py --max-chapter 20` ingests chapters 1..20 only, so no
   later chapter can reach a chapter-local decision (NN1). Verified by the run itself (5,368 spans, chapters <= 20).
3. **Cached `gazetteer` detector spans are whole-book** (built from the full novel: a later chapter's name list reaches
   earlier chapters). Dev runs replay only the `fast` detector by default (`--detectors fast`); the `gazetteer`
   channel is excluded from every dev number. The earlier `tuned_e1`/`egis_full` whole-book numbers that used it are
   labelled as such.
4. **Gold is read only to score.** `discourse.py` receives no gold. `scripts/eval/discourse_tasks.py` reads gold to compute
   *link accuracy and the calibration table*; the table (`anaphora/discourse_calibration.json`) is therefore a function of
   P&P dev gold labels (ch 1-20). It is a fitted artefact shipped in `packages/`: honest reading = "calibrated on P&P dev",
   so any P&P number computed with it on ch 1-20 is in-sample. The reported risk-coverage curve avoids this by cross-fitting
   (odd/even chapters). LitBank (never fitted) and ch 21-61 results are out-of-sample for the table.
5. **Aliases, caches, rules.** No production module contains a P&P name list; comments in `normalize.py`, `ner.py`,
   `alias_type.py` cite P&P as the observation behind honorific+surname handling (so those rules were shaped by P&P: an
   exposure, not a leak; they are genre-neutral patterns, with the same behaviour on LitBank/RI). The discourse linker's
   honorific lists (`_MALE_HON`, `_FEMALE_HON`) are generic English titles. Speech-verb list is generic.
6. **fastcoref (`biu-nlp/f-coref`)** is trained on OntoNotes (not on P&P). BookNLP and Maverick-XL checkpoints are used as
   shipped; BookCoref gold was used only for scoring them.
7. **Design choices seen on dev.** Each discourse rule, the `subject_bonus` default, route blocking, speaker-syntax and
   gates were chosen from dev ch 1-20 results. Reported dev numbers are tuned numbers.
8. **LitBank**: earlier E1 tuning used LitBank's `i % 5 == 0` docs ("dev"); `litbank_discourse.py` scores only
   `i % 5 != 0`. EGIS E1 itself was previously evaluated on those 80 docs, so they are an independent holdout for the
   discourse linker only, not for E1.
9. **RI Studio gold** is not read by any system. The adapter is read-only and the RI dev/test split is the owner's fixed list.

## Not done / residual risk
- ch 21-61 contamination through E1/NER choices cannot be removed; claims on it carry that label.
- The calibration table was fitted before the speaker-syntax change in part; refit on 2026-12-10 after it.
