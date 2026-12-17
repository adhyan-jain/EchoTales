# Adaptation contract

Reviewed 2026-12-17. Implementation references below describe current contracts, not proof of successful production evaluation.

| Layer | Implementation | Required invariant |
|---|---|---|
| Source and disclosure | Core state/knowledge queries; `storyboard/schema.py` | Preserve source links, temporal/embodiment scope and audience disclosure. |
| Intended sequence | `storyboard/sequence.py` | Preserve panel order and source-linked lettering; distinguish hypotheses and protected facts. |
| Prompt protection | `render/coverage.py`, `render/semantic_compiler.py` | Reject missing protected information before dispatch; receipts describe actual requests. |
| Worker boundary | `workers_contract.py`, `render/engine.py` | Explicit backend, seed, dimensions, references and consumed prompt; no silent request changes. |
| Realized memory | `storyboard/visual_timeline.py` | Bind observations to image hashes; keep intention separate from measurements and unverified claims. |
| Exports | `pages/adapt_export.py` | Retain source-linked text, readable lettering, and both comic/webtoon outputs. |
| Audio projection | `voice/performance_plan.py`, `voice/runner.py` | Distinguish projected performance intent from measured audio behavior. |

Storyboard and generation records are not interchangeable: a successful render receipt proves dispatch/artifact integrity, not communicated meaning. `render/contract.py` retains typed visual-plan/attempt vocabulary for compatibility; it is not evidence that all historical render paths are consolidated.

Bounded history retrieval must exclude future or unknown disclosure positions. References must bind the intended actor, approved asset and verified bytes; mere list order is not reliable identity provenance. Source canon review remains a human responsibility. Exact source information must fall back to faithful captions when a structured graphic cannot preserve it.

`scripts/eval/production_scorecard.py` audits integrity and coverage and requires independent source evidence for verified status. Human visual fidelity, design and flow need separate evaluation. Existing source assets must be preserved; atomic writes/resume and selective invalidation require production recovery evidence.
