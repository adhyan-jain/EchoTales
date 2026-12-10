# Prior-art matrix for the narrative-intelligence replan

This matrix is built from the works cited in `NARRATIVE_INTELLIGENCE_REPLAN.md`. Its citation markers are opaque web-retrieval ids, so bibliographic details here go only as far as the report states them. Rows marked "as reported" have **not** been independently checked against the paper in this repository, and nothing below claims that EchoTales is novel or better than these works (replan, acceptance policy).

| Work (as named in the report) | What it shows | What EchoTales takes | Where it lands | Verified locally |
|---|---|---|---|---|
| BookNLP (Bamman et al.) | Conservative literary pipeline; avoids unrestricted common-noun/name linking because it causes conflation | Baseline and external proposal source; same conservatism (NN4, NN9) | Phase B, `scripts/eval/scoreboard.py`, `proposal_overlap.py` | Predictions scored locally (P&P test LEA F1 36.96) |
| Maverick (ACL 2024) | ~500M discriminative coref beats much larger autoregressive systems; supports predefined mentions and speakers | Proposal source only; licence CC BY-NC-SA, so research only | Phase B | Predictions scored locally (LEA F1 31.46) |
| BOOKCOREF (2025) | Book-scale coref evaluation | The P&P gold and the longdoc/dualcache/Maverick predictions | Phases A, B | Used for all P&P numbers |
| GOLEMcoref (2026) | 827K tokens of multilingual fiction, 7 languages, full stories | Wanted as an independent holdout if licence permits | Phase O | As reported; not available locally |
| Full-length French-novel coref (2025) | Long chains expose behaviour short snippets hide | Motivation for book-scale evaluation | Phases A, O | As reported |
| Explicit-semantic coref evaluation (2026) | Aggregate scores hide cluster errors | Merge precision and split errors reported separately | stats, every scoreboard | As reported |
| ImCoref-CeS (2026) | LLM checker/splitter repairs mentions and splits wrong clusters after a light coref pass | Checker/splitter over external clusters with EGIS evidence; a local LLM is used only if cheaper checks fail | Phase B checker | As reported |
| Joint entity-event coreference | Event mentions benefit from entity predicate-argument information and vice versa | Mention-bound events; event features as a candidate channel | Phases C, F | As reported |
| EventRAG | Explicit event structure helps temporal and logical retrieval | Event observations; event-neighbour channel | Phases C, F | As reported |
| E²RAG | Entity-centred KG-RAG collapses evolving context; keeps separate entity and event structures | Observation ledger separate from canonical entities | Phase C | As reported |
| EventSocraticKG | In long books, premature merging erases temporal context while never merging fragments the character; uses an event/entity bipartite structure | Hypothesis overlay plus projection instead of eager merging | Phases C, I | As reported |
| Uncertainty in KG construction (survey) | Uncertainty should be represented throughout construction | Hypotheses with support and contradiction; deferred promotion | Phase I | As reported |
| Pujara et al., collective ER with HL-MRF | Related ER decisions made jointly, with a new-entity option | Bounded components; NEW_ENTITY and UNRESOLVED kept | Phase H | As reported |
| FactTrack | Atomic facts with time-aware validity and contradiction checks; a structured 7B model rivals larger baselines | Claim validity intervals; contradiction-driven repair | Phases J, K | As reported |
| CharToM-QA | Character mental-state reasoning needs broad narrative context | Epistemic attitudes; observer QA | Phase K | As reported |
| NarraBench | Perspective and revelation are under-covered by narrative benchmarks | Observer-knowledge and revelation challenge layers | Phases K, N | As reported |
| LitBank | ~2,000-word samples with coref, entity, event and quote layers | Untuned holdout, not proof of book-scale performance | Phases A, O | Used locally (80 docs) |
| PDNC | Quote speaker and addressee gold for full novels | Gold speaker and addressee oracle for P&P | Phase A | Used locally |
