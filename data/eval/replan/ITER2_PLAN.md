# Iteration 1 review and iteration 2 plan (Opus, 2026-12-10)

## What iteration 1 established (evidence in `NARRATIVE_RND_PROGRESS.md`)

| Finding | Strength | Evidence |
|---|---|---|
| Pronoun identity is the dominant loss (+43 LEA oracle). A gold speaker alone is worth +12; attribution plus candidates +20 | measured, dev | `oracle_decomposition_dev.json` |
| External systems make complementary errors (Jaccard 0.18-0.31) | measured, dev | `proposal_overlap_dev.json` |
| **EGIS + f-coref hybrid (runnable) reaches BookNLP's LEA on P&P test with significantly fewer wrong merges**: LEA 36.8 vs 37.0 (n.s.), wrong 18.8 vs 24.7 per 100 gold | frozen, scored once, **exposed** test | `hybrid_test_frozen.json` |
| **On untuned LitBank, raw f-coref (LEA 53.3) beats every EGIS configuration (best 34.1)** | frozen, scored once | `hybrid_litbank.json` |
| Learned speaker: no LEA gain on either split, but LitBank speaker accuracy 28.6 → 45.4 with P&P-only weights | frozen | same |
| Revelation repair: 1.0/1.0 on synthetic worlds **designed by the implementer** (circular) | mechanism only | `repair_benchmark.json` |
| OpenToM 86.5% vs 60% no-state, via **oracle extraction** (structured plot parsed); LLM-drafted stories | reasoning layer only | `opentom_eval.json` |
| Frames P 1.00 / R 0.95 on a 29-case suite frozen in advance; synthetic only | synthetic | `frame_suite` |
| The event-neighbour channel adds ≤ 0.8 points of candidate recall, so it is not wired in | measured, dev | WP4a |
| Continuity proposer flags the LotM original-self → new-body edge on real text (2 PROPOSED edges); precision unmeasured | behaviour | WP4a |

**Root cause of the LitBank failure, and the main iteration 2 target.** The hybrid only attaches a pronoun to a Self that EGIS already created from a name. Chains about unnamed people and descriptions ("the old man", "her sister") are dropped: hybrid coverage is 43.8% against f-coref's 76.1%. On book-length P&P the trade-off reverses, because f-coref is chapter-local (LEA 7.5) and EGIS supplies cross-chapter identity. What we need keeps f-coref's local coverage *and* EGIS's cross-chapter identity. That is the report's NEW_ENTITY / unnamed-recurring-character requirement, which nothing implements yet.

**Implementation issues found in review:**
- `segment/markers.py` vision-exit fix changes default segmentation; it is a correct defect fix (visions never ended), but it must be in the changelog.
- WP2 and WP4a agents exceeded 250k context; briefs must be smaller.
- Several agents mislabelled traceability ids. From now on, every brief lists the exact ids.

## Holdout discipline from here on
- P&P test has now been scored for 4 + 3 + 1 frozen configurations. It stays "exposed".
- LitBank 80 docs (i%5 != 0) have now been scored once and are **exposed from iteration 2 on**.
- **New untouched holdout, declared now:** LitBank's 20 docs with i%5 == 0. Iteration 2 tunes nothing on them. The final frozen configuration of the whole programme is scored on them **once**, at the end. Nobody looks at them before that.

## Iteration 2 work packages (Sonnet; small, sequential where they share files)

### WP5: provisional entities from proposal chains (coref; the main experiment)
- Hypothesis: adopting checker-filtered proposal chains with no EGIS Self as provisional entities closes most of the LitBank gap without losing P&P cross-chapter identity.
- Mechanism:
  - each f-coref cluster that maps to no EGIS Self becomes a `Self` with `status=PROVISIONAL`, via a NEW_ENTITY hypothesis promoted at a dev-chosen threshold;
  - it is chapter-scoped;
  - it is merged across chapters only on name/designation evidence (existing alias firewall), never on surface alone;
  - nominal and description mentions inside the chain link to it;
  - it is reversible; it uses method `PRONOUN_PROPOSAL`/a new `PROPOSAL_CHAIN`;
  - it is off by default.
- Dev only: P&P dev plus LitBank **dev slice = the 80 exposed docs**, cross-fitted by doc.
- Freeze, then score P&P test once and the 80-doc LitBank once (both exposed). Untouched 20-doc holdout: **not yet**.
- Gate:
  - LitBank (80) LEA within 5 points of raw f-coref, with wrong per 100 linked ≤ f-coref's;
  - P&P test LEA ≥ hybrid_high_coverage − 1 and wrong merges not higher.

### WP6: candidate recall and an independent repair benchmark
- **Phase F.** Measure Recall@1/3/5/10 per channel and in union on P&P dev (R025: ≥ 97% names, ≥ 93% overall), with the existing retriever channels plus designation, recent-discourse, persona/timeline and external-proposal channels. Add a channel only if it adds recall.
- **Black-box adversarial repair benchmark.** A fresh agent that does **not** read `resolve/revelation.py` writes 60 new corruption cases from the replan text only (generic names). It includes hard cases:
  - two corruptions interacting;
  - a corrective clue that itself is a false claim;
  - a revelation inside a non-PRIMARY frame (it must not repair world truth);
  - a title transfer with overlapping intervals;
  - a reveal that affects an observer belief which must stay historical.

  It runs them against `apply_revelation` and reports per type (R026). The earlier 1.0 / 1.0 is not reused as the headline.
- **R031 wrong canonical promotion:** measure on P&P dev the % of promoted (canonical) links that are wrong at each operating point's high-confidence slice.
- **R033 review queue:** size per chapter of deferred / UNRESOLVED items at each point.
- **R034 runtime:** RAM / VRAM / time for every new stage (`/usr/bin/time -v`, `nvidia-smi`).

### WP7: end-to-end state QA (GPU, one model; R027, R028)
- On OpenToM (research only; LLM-drafted), compare three systems:
  - (a) unstructured RAG: a small cached embedder plus qwen3:8b over the story text;
  - (b) a flat KG: qwen3:8b extracts triples with no time or observer, then answers;
  - (c) EchoTales: qwen3:8b extracts mention-bound events into the ledger, plus epistemic rows, and answers via `beliefs_of`/`state_of`.
- **All three read text**: no oracle structure. Use the same model and the same prompt budget. Use a fixed random sample of 600 questions, stratified by type.
- Report a paired permutation test.
- Run `ollama stop` after; keep context ≤ 4096.
- This makes R027 measurable. R028 still needs human gold, so it is reported as "LLM-drafted proxy".

### WP8: annotation layers and holdouts
- **Phase N:** challenge layers in the read-only Studio adapter and validator (frame, event participants, designation/revelation, claim source, observer knowledge, temporal state). Add a stratified 250-400 item sampling sheet from `challenge_catalogue.json`, plus easy and negative cases. Eval entrypoints refuse to run below a minimum gold count.
- **Phase O:** behaviour runs on local public-domain texts not used in design (pick by genre from `data/raw/pd_gutenberg*`: detective, first-person, SF), reporting link rate, frames, continuity proposals and leak checks. Behaviour only, no accuracy claim.
- GOLEMcoref: record that it is not available locally (no download without a licence check).

### After WP5: WP9, a cross-encoder and collective inference (only if WP5 passes)
- **Cross-encoder:** deberta-v3-base (cached, 184M, fp16), fine-tuned on dev pronoun→entity pairs, cross-fitted. It must beat the logistic scorer before the LLM adjudicator is considered (R033 path).
- **Phase H:** greedy vs beam over components of ≤ 20 nodes. Reject if the gain is under 1 F1 and there is no catastrophic-merge or repair gain.

## Review questions for iteration 2
1. Does WP5 close the LitBank gap? If not, is the remaining loss in chain mapping, checker rejections, or provisional-entity threshold?
2. Does the black-box repair benchmark still show ≥ 0.9 repair recall?
3. Does the end-to-end state path beat RAG and flat-KG on OpenToM?

## Opus review of WP5 and WP6 (2026-12-10)

**WP5, provisional chain entities.**
- The gate fails on both splits: P&P wrong merges are +0.04 over the hybrid, and the LitBank gap to raw f-coref is 13.1 against a limit of 5.
- It is still a real gain over the hybrid on LitBank (+6.1 LEA, CI [3.8, 8.4]). It is kept, off by default.
- The diagnostic locates the remaining loss in dev gold person mentions:
  - 3,194 sit in chains already mapped to a Self but are never attached (nominals and descriptions);
  - 3,914 are in no f-coref chain at all.
- Next step: attach nominal and description mentions of Self-mapped chains through the checker.

**WP6.**
- **`apply_revelation` defect (black-box, 16/16 failures).** Clues from DREAM, MEMORY, low-reliability or refuted sources rewrite world truth. This violates the replan ("a diary is a document claim", "a memory/prediction/document statement must not automatically project into current-world truth"). It must be fixed. Such clues may update only epistemic state (beliefs) and open hypotheses, never canonical world rows.
- **R025 candidate recall** is met (99.2%) only by excluding first appearances (108 of 4,851), and mostly because the candidate set is bigger.
  - First appearances need NEW_ENTITY, which is not a retrieval failure.
  - Report both numbers.
- **R032 wrong promotion** fails badly: 7-20% wrong against a < 2% target. The majority-gold proxy inflates name errors in huge clusters, but even so this is far off.
  - Iteration 3 adds a dedicated high-confidence promotion tier: only links with agreement across ≥ 2 independent sources plus a checker pass. Measure whether it reaches < 2% at any useful coverage.

## Iteration 3 work packages
- **WP9: fix revelation.** Make repair frame-, reliability- and claim-truth-aware. Clues in non-PRIMARY frames, from unreliable sources, or refuted produce belief updates and hypotheses only. Re-run the committed black-box cases (expected outcomes unchanged) and the original synthetic benchmark.
- **WP10: BookNLP runnable source** (owner request, 2026-12-10).
  - Isolated install, with a Rust toolchain for tokenizers if needed, following the known upstream install workaround.
  - Run on P&P and LitBank-80; add it as a second runnable proposal source.
  - The BookNLP baseline on the final 20-doc holdout is computed only at the final scoring.
- **WP11: chain-nominal attachment plus a multi-source promotion tier.**
  - Nominal and description mentions of Self-mapped chains attach through the checker.
  - A high-confidence tier requires ≥ 2 sources (EGIS discourse, f-coref, BookNLP) to agree.
  - Freeze on dev, then score P&P test and LitBank-80 once each.
- **WP7:** state QA vs RAG on the GPU.
- **WP8:** annotation layers and public-domain holdouts.

## Opus review after the independent fair harness (2026-12-10)

Headline view: shared gold-free person rule, exact pairwise false merges per 100 predicted links (`FAIR_COMPARISON_RESULTS.md`):
- **P&P test (exposed):** EGIS primary 39.5 LEA / 33.2 false merges; BookNLP 40.9 / 37.5; longdoc off-the-shelf 58.1 / 19.5; dual-cache 45.2 / 19.0.
  - EGIS vs BookNLP is parity on both metrics (n.s.). **The earlier "significantly fewer wrong merges" claim came from the biased proxy metric and is withdrawn.**
- **LitBank-80 (EGIS-tuned):** EGIS 43.6 / 29.2 against f-coref 58.6 / 26.4.

**Direction change for coref.**
- The strongest system on both splits, longdoc (Toshniwal et al., Longformer-large, about 435M parameters), is a *model*. Only its BOOKCOREF prediction files are CC BY-NC. If its code and checkpoint licences allow local research use and it fits in 8 GB VRAM, it is a runnable proposal source that dominates f-coref.
- WP11 therefore starts by checking the licence and running longdoc locally on P&P and LitBank-80, reproducing the BOOKCOREF off-the-shelf numbers. Only then does WP11 build chain-nominal attachment and the multi-source tier on the strongest runnable sources.
- Contamination: longdoc's joint training likely includes LitBank. If so, its LitBank scores are contaminated and LitBank claims must exclude it (B2).
