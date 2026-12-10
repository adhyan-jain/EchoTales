# Iteration 1 plan (Opus investigation, 2026-12-10)

The loop the owner asked for: Opus investigates and plans, Sonnet implements and measures, Opus reviews, and this repeats until there are measurable improvements. Spec: `docs/research/NARRATIVE_INTELLIGENCE_REPLAN.md`. Gates: `NARRATIVE_RND_PROGRESS.md`. Every requirement row: `REPLAN_TRACEABILITY.json`.

## Bottlenecks already measured (P&P dev ch 1-20, 4,851 gold mentions)

| # | Bottleneck | Evidence | Size |
|---|---|---|---|
| 1 | **Pronoun linking.** Without the linker, 2,635 of 3,393 gold pronouns are left unlinked | `data/eval/egis_dev_decomposition_full.json` | oracle PRON lifts LEA 34.3 to **76.7** (+42) |
| 2 | Speaker and addressee attribution. Links whose speaker is stated are 65-80% right; links inferred from turn alternation are 40-50% right | `pronoun_discourse_tasks_dev.json` | not yet separated from bottleneck 1. The gold-speaker oracle (PDNC) will separate it |
| 3 | Nominals. Kinship is not stated locally | `nominal_bottleneck_dev.json` | +7.0 ceiling |
| 4 | Names | `oracle_ceiling_dev.json` | +3.2 ceiling |
| 5 | Mention detection | 207 of 4,851 gold mentions undetected | small |

BookNLP links about 96% of gold mentions at 24.7 wrong merges per 100 gold. EGIS links 32-68% at 2.7-16.2. The report's best lever is **"repair a strong proposal system rather than out-coreference it"** (ImCoref-CeS, Gate 2).

## Alternatives weighed

| Approach | Expected gain | Cost | Decision |
|---|---|---|---|
| More hand rules in `anaphora/discourse.py` | small; the test score already fell 7-8 points from dev | low | **no** |
| Gold speaker/addressee oracle (PDNC) | tells us whether attribution or linking is the limit | low | **do first** (Gate 1) |
| External proposals plus an EchoTales checker. Pronoun→cluster links from BookNLP, Maverick-XL, longdoc, dualcache and f-coref are mapped onto EGIS name Selves and accepted only if checks pass: gender/number, cannot-link, quote constraints (I/me inside a quote is not the addressee, you is not the speaker), and agreement between sources | high; pronoun recall comes from mature systems and precision from EGIS | medium | **main experiment** |
| Learned pronoun→Self scorer, logistic and cross-fitted. Features: proposal votes per source, discourse route/category/depth, distance, gender agreement, salience, quote role | turns votes into calibrated confidence, giving risk-coverage for the hybrid | low | **main experiment**, after the checker |
| Cross-encoder (deberta-v3-base, 184M, cached locally) | unknown | GPU training | iteration 2, only if the logistic scorer plateaus |
| qwen3:8b adjudicator | unknown | slow | iteration 3+, residue only |

**Production caveat.** Maverick, longdoc and dualcache are CC BY-NC and exist only as precomputed BOOKCOREF predictions, so they are research ceilings only. The runnable proposal sources are f-coref (MIT, already in `data/scratch/fc_site`) and BookNLP (MIT, not installed; an isolated install is optional). Every hybrid result is therefore reported twice:
1. **research**, with all sources;
2. **runnable**, with f-coref plus EGIS only (and BookNLP if installed).

## Independent gold found locally (no owner needed)
- `~/.cache/huggingface/hub/datasets--SeacowX--OpenToM`: human-written narratives with first- and second-order belief questions. It gives an independent gold for observer-knowledge QA (Phase K, target ≥85%). Check its licence before use.
- `datasets--mteb--NovelQA`: long-book QA (retrieval version). It is a candidate for temporal-state QA against RAG; check what the local copy contains.

## Work packages

### WP1: measurement (Sonnet; scripts/eval and data/eval/replan only, no core edits)
1. `scripts/eval/oracle_decomposition.py` covers Phase A and Gate 1. Using the frozen dev spans (`data/scratch/final/dev_*.json` and `dev.db`), measure each oracle separately:
   - gold mentions;
   - gold speaker;
   - gold addressee (both from PDNC `quotation_info.csv` byte spans, mapped to tokens);
   - gold candidate set (gold entity injected into the top-K);
   - gold identity per mention type.

   For each, report LEA, CoNLL, merge precision, split errors, coverage, wrong per 100 gold and linked.
2. `scripts/eval/proposal_overlap.py` covers Phase B:
   - for every gold mention in dev, record whether each system (EGIS at each operating point, BookNLP, Maverick-XL, longdoc, dualcache, and f-coref on the dev text if feasible on CPU) links it correctly, wrongly, or not at all;
   - report error overlap, precision when sources agree vs disagree, and oracle-union recall;
   - report per mention type and per pronoun category.
3. `scripts/eval/challenge_catalogue.py` covers Gate 6 and the catalogue:
   - a cue scan over `data/raw` EPUBs for RI, ORV and LotM, chapter-indexed across all 17 categories;
   - output is counts and offsets only, no passages;
   - every entry is labelled `narrative_risk`.
4. Pre-check the licences of OpenToM and NovelQA (read their dataset cards). Write a loader that only reports their structure.

Outputs go in `data/eval/replan/`. Update the progress log and traceability (`scripts/eval/trace.py`).

### WP2: hybrid pronoun linking (Sonnet; after WP1 reports)
- `anaphora/proposal_checker.py` (pipeline):
  - ingests proposal clusters as evidence only, written as hypotheses once WP3 lands;
  - maps them to EGIS Selves by the majority of EGIS-linked names in the cluster;
  - applies checker constraints;
  - writes links with method `PRONOUN_PROPOSAL`;
  - is reversible and off by default.
- A logistic scorer, cross-fitted on dev chapters (odd/even), with operating points chosen on dev only.
- Freeze, then run P&P test once and LitBank (runnable sources only), then the paired permutation test plus half-sampling CIs.
- Gate: Phase B checker row in `NARRATIVE_RND_PROGRESS.md`.

### WP3: core representation (Sonnet; packages/core only, can run in parallel with WP1)
Phases C, D, E, I, K, L, M as specified in the approved plan and the traceability rows:
- new tables in `_SCHEMA`, columns in `_migrate`;
- models and enums, exported in `core/__init__.py`;
- `state_of` frame/claim/epistemic visibility rules;
- an old-schema migration test;
- synthetic tests with no RI, ORV or LotM names.

### WP4: repair and epistemic benchmarks (Sonnet; after WP3)
- Phase J dependency index plus `apply_revelation`.
- The corruption/repair benchmark.
- Phase K OpenToM evaluation (if the licence allows), with the `state_of` observer path vs a no-state baseline.
- The Phase P automatic downstream leak checks.

## Review questions Opus will ask at the end of iteration 1
1. Does the gold-speaker oracle show that attribution is the binding limit? If yes, iteration 2 targets speaker attribution with a learned model (PDNC-trained, cross-fitted).
2. Do the proposal sources make complementary errors? If not, drop the ensemble and keep the best single source with the checker.
3. Does the runnable hybrid beat EGIS-experimental on test at matched coverage, and does it close the LEA gap to BookNLP to within 3 points (target R024)?

## Opus review of WP1 and WP3 (2026-12-10)

WP3 is accepted. The core representation is in place (ledger, frames, claims, designations, continuity, hypotheses, epistemics, type/instance, rules, v4-to-v5 migration test). Nothing in the pipeline writes to it yet, so the next work must wire it in.

WP1 is accepted, with these findings:
- **Attribution is the largest single fixable stage.** A gold speaker alone adds +11.8 LEA on dev (balanced). Speaker plus addressee adds +14.3. Attribution plus a gold candidate set adds +20.1, which takes LEA to about 54. Perfect pronoun identity reaches about 77, so ranking and abstention still lose about 23 points after attribution and candidates are fixed.
- **External systems make complementary errors.** Wrong-set Jaccard is 0.18-0.31.
  - The runnable pair, EGIS-experimental plus f-coref, raises union recall by 11.9. Where both agree, precision is 85.0, against 80.2 for the best single system. Both Gate B conditions pass for the runnable set.
  - The research set of 6 sources fails the precision condition: agreement precision is 84.4, below dualcache alone at 86.1. So no research-only ensemble.
- **OpenToM is CC BY-NC and its narratives are LLM-drafted**, not human-written. It is usable only as research-only observer-QA evaluation, never for training, and must be labelled "LLM-drafted stories".
- **NovelQA (local)** has no answers. It is unusable for state QA.

## Iteration 1, second half

### WP2: attribution and hybrid linking (Sonnet)
1. **Learned speaker attribution.**
   - A logistic model over (quote, candidate speaker) features: route, distance, verb adjacency, alternation position, previous speaker, vocatives, paragraph structure, candidate salience.
   - Trained on PDNC gold for dev chapters only (cross-fitted odd/even).
   - Plugged into `discourse.py` behind a config flag, default off.
   - Measure speaker accuracy and LEA on dev. Speaker accuracy on the LitBank quotation layer is the untuned holdout, if LitBank gives speakers.
2. **Runnable hybrid.**
   - f-coref clusters become proposals, recorded as hypotheses (WP3 `hypothesis` table) with `projection_support`.
   - Each cluster maps to the EGIS Self by majority of EGIS-linked names.
   - Checker constraints: gender and number, cannot-link, quote roles, chapter locality.
   - A logistic pronoun→Self scorer with features: f-coref vote, discourse route/category/depth and calibrated confidence, distance, salience, agreement count.
   - Cross-fitted on dev. Operating points (high_precision, balanced) are chosen on dev by risk-coverage.
3. **Optional runnable source: BookNLP.** Isolated pinned install under `data/scratch/booknlp_site`. If it installs and runs on CPU within budget, add it as a second runnable source; otherwise record why not.
4. **Freeze, then score once.** Run the P&P test once per frozen configuration, and LitBank with runnable sources only.
   - Report the paired permutation test plus half-sampling CIs against BookNLP and EGIS-experimental.
   - Report matched-coverage false merges against EGIS's own points (R025).
   - Report the LEA gap to the best local baseline (R024).

### WP4: wiring the representation into the pipeline, plus repair and epistemic benchmarks (Sonnet)
1. **Frame segmenter** (generic cues for letter, document, diary, dream, memory, prediction, system message and nested quotation). It writes `frame_type` on segments, and the pipeline job order gets frame segmentation before mentions and fact projection (R039). Frame precision is measured on a synthetic suite; it stays off by default if precision is below 0.9.
2. **Mention-bound event observations** for the 9 classes: spaCy dependency rules write `ledger_observation` and `ledger_argument` by mention id. There is a test that identity reassignment (`resolve/correction.reassign_surface`) requires no ledger rewrite. Report LitBank event-trigger recall as a proxy. Ownership, possession, transfer and destruction events produce type/instance relation proposals as hypotheses only.
3. **Designation typer** (generic) and a **continuity proposer** (from `detect_reveals` and persona events; generic transmigration cues). It writes `continuity_edge` rows with status PROPOSED only; synthetic tests (R002).
4. **Phase J.** `core/dependency.py` provides the dependency index over `projection_support`, and `resolve/revelation.py` provides `apply_revelation`, with all 6 repair cases.
   - `scripts/eval/repair_benchmark.py` runs synthetic corruptions on generic mini-worlds.
   - Metrics: repair precision and recall, rows touched, incorrect rows remaining, unnecessary changes, time (R041, R049).
5. **Phase K.** OpenToM evaluation (research-only, CC BY-NC): each story becomes epistemic_state rows, and the questions are answered via `beliefs_of`, compared with a no-state baseline. Report by question type.
6. **Phase P.** Automatic downstream checks over 4 context conditions (spoiler leakage, frame leakage, cast vs state), plus human-score sheet templates.
