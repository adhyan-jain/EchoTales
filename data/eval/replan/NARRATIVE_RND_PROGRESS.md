# Narrative-intelligence replan: progress record

Spec: `docs/research/NARRATIVE_INTELLIGENCE_REPLAN.md` (owner's deep-research report, 2026-12-10).
Traceability: `data/eval/replan/REPLAN_TRACEABILITY.json` (one row per requirement; the final audit is generated from it by `scripts/eval/replan_audit.py`).
Split discipline: P&P dev = ch 1-20 (tuning), P&P test = ch 21-61 (frozen; historically exposed, never tuned on), LitBank = untuned holdout, RI/ORV/LotM = development/challenge material only (never a generalisation claim), PD Gutenberg texts not used in design = behaviour-only holdouts.

## Pre-registered gates (written before each phase is built)

| Phase | Hypothesis | Baseline | Metric | Minimum useful effect | Resource ceiling | Stop / reject condition |
|---|---|---|---|---|---|---|
| A oracle | Some loss stages dominate others | frozen EGIS `balanced` on P&P dev | LEA/CoNLL/merge precision/split/coverage delta per oracle | n/a (measurement) | CPU, < 10 min per oracle | none; it sets priorities |
| B proposals | External systems make errors complementary to EGIS | each system alone | error overlap, precision on agreement vs disagreement, union recall | union recall +5 pts over best single AND precision on agreement > best single | CPU | no ensemble if overlap shows no complementary error |
| B checker | Splitting external clusters with EGIS evidence lowers false merges | BookNLP / Maverick-XL raw | wrong merges per 100 gold, LEA | >= 25% fewer wrong merges with LEA loss <= 3 pts | CPU | reject if either condition fails on dev or on LitBank |
| C events | Mention-bound events can be extracted without identity | none (new) | identity correction needs zero re-extraction (test); events per chapter; trigger recall vs LitBank events | test passes; LitBank trigger recall reported | CPU spaCy | keep as data layer if test passes; event features dropped from ranking if no gain (gate 3) |
| D frames | Generic cues detect non-primary frames | all-PRIMARY | precision on synthetic frame suite; leak of in-frame claims into world truth | 0 leaks on suite; frame precision >= 0.9 on suite | CPU | no default-on segmenter if precision < 0.9 |
| E designations/continuity | Typed designations and continuity edges keep consumers working | current AliasBinding | full suite green, mapping coverage of old rows, transmigration proposer precision on synthetic cases | 100% old rows mapped; 0 consumer regressions | CPU | proposer stays off by default if synthetic precision < 1.0 |
| F channels | Candidate loss is a retrieval problem | current CandidateRetriever | Recall@1/3/5/10 per channel and union on P&P dev, LitBank | union Recall@10 +3 pts | CPU | drop channels that add no recall |
| G scorer | A fitted scorer beats the hand-tuned score | current ScoringModel | dev cross-fitted AUC, Brier, accuracy at fixed coverage; then LEA | +0.03 AUC or -10% wrong at equal coverage | logistic CPU; cross-encoder <= 300M fp16 <= 2 GB VRAM | LLM adjudicator only if cross-encoder beats hand-tuned |
| H collective | Joint decisions reduce catastrophic merges | independent scorer | LEA, wrong merges, repair rate | >= 1 F1 or material catastrophic-merge reduction | components <= 20 nodes, CPU | reject otherwise |
| I hypotheses | Canonical rows can be traced to justifying hypotheses | none | 100% of projected rows have support rows (test) | test passes | CPU | n/a |
| J repair | Dependency repair fixes injected corruption locally | full rerun | repair precision/recall, rows touched, unnecessary changes, time | repair recall >= 0.9, unnecessary changes 0 | CPU | report failures per corruption type |
| K epistemic | Attitudes keep characters, reader and world apart | current observer axis | spoiler/belief leak tests; synthetic observer QA | 0 leaks on suite | CPU | n/a |
| L type/instance | Types and instances can coexist without consumer breakage | TargetKind as-is | suite green; no same-instance inference from surface (test) | tests pass | CPU | n/a |
| M rules | Rules can be stored as defeasible claim-backed support | none | rules never create facts (test) | test passes | CPU | not used in inference if it creates facts |
| O holdouts | Behaviour generalises beyond design novels | n/a | behaviour stats (no gold), LitBank gold | reported only | CPU | no genre claim |
| P downstream | State quality changes generation context quality | baseline context | automatic cast/spoiler/frame-leak checks over 4 conditions | evidence-aware <= current on every automatic leak metric | CPU, no image generation | human scores owner-dependent |

Report capability target table: rows R024-R035 in the traceability file, scored at the end.

## Log

| Date | Item | State | Evidence | Commit |
|---|---|---|---|---|
| 2026-12-10 | Report moved into repo; traceability (117 requirements) and gates written | done | this file, `REPLAN_TRACEABILITY.json` | |
| 2026-12-10 | Ruff ratchet 232 -> 159 (baseline 202); real bug fixed: `engine_registry` missing import in `commands.py` voice path (NameError on GPU TTS) | done | `ruff check packages` | |
| 2026-12-10 | Licences recorded (BOOKCOREF, Maverick, BookNLP, f-coref, LitBank, PDNC) | done | `THIRD_PARTY_LICENSES.md` | |
