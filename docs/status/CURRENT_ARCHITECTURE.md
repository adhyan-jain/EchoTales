# EchoTales — current architecture

**Reconciled 2026-12-01 (EchoTales v68 Stage A).** This is the architectural map: packages, subpackages, CLI entrypoints, boundaries, and verification commands. See [`docs/design/architecture.md`](../design/architecture.md) for the bitemporal model (`state_of()`, three-axis time, ten non-negotiables) and [`docs/design/v68_plan.md`](../design/v68_plan.md) for the active v68 visual adaptation plan.

## Package map

| Package | Classification | Role |
|---|---|---|
| `packages/core` | **CORE PRODUCTION** | Bitemporal data model (`Self`, `Persona`, `Attribute`, `Relation`, `Observation`, `Store`), `state_of()` / `StateResolver`, and opt-in `disclosure.py` (`use_mdc=False` default). Imports **nothing** from `packages/pipeline`. |
| `packages/pipeline` | **CORE + SUPPORTING PRODUCTION** | Pipeline stages & UI API: `ingest`, `spans`, `mentions`, `segment`, `speakers`, `anaphora`, `resolve`, `knowledge`, `persona`, `storyboard`, `assets`, `render`, `pages`, `keyframes`, `compositor`, `video`, `voice`, `comic`, `eval`, `world`, `llm`, `engines`, `webview_server.py`. |
| `packages/research` | **RESEARCH — arena, one-way dependency** | Pre-registered ablations (`python -m echotales.research list\|run <experiment> [--stub]`) importing `core` + `pipeline`; never imported back (`packages/research/tests/test_import_direction.py`). Verdicts live in `docs/research/DECISION_LOG.md`. |
| `packages/ecrdt` | **RESEARCH — standalone, isolated (frozen)** | Zero dependencies / imports with `core` or `pipeline`; separate `pyproject.toml`. Investigates epistemic non-interference under CRDT merge. |
| `webview/` | **SUPPORTING PRODUCTION** | React review and Studio UI consuming `webview-server`. |
| `eval/` | **BENCHMARK HARNESS** | Golden/public benchmark CLI (`python -m eval.run_benchmark`). |
| `scripts/` | **TOOLING & PAPER** | `eval/`, `paper/`, `review/`, `maintenance/` (`lint_ratchet.py`), `reproduce_results.sh`, `setup.sh`. |
| `data/gold/sentinels/` | **IMAGE-LEVEL GOLD EVAL** | Human-written sentinel specs (`ri_ch1.yaml`, `lotm_ch1.yaml`) used strictly by `pipeline/eval/sentinel_eval.py` (never read by pipeline code). |

## Core / pipeline boundary

`packages/core` never imports from `packages/pipeline` — enforcing the project's structural separation ("generation pipelines do not need to understand the novel"). Verified by import tests (`test_import_direction.py`).

## CLI entrypoints (`cli.py` -> `commands.py`)

Active subcommands:
- Core & graph: `ingest`, `resolve`, `appearance`, `persona`, `knowledge`, `volume`, `reader`, `query`, `graph`, `run`, `review`, `faithfulness`
- Visual adaptation & evaluation (v68): `storyboard`, `pages` (supports `--storyboard`, `--draw zimage|stub`, `--sentinels <yaml|auto>`), `sentinel-eval` (`eval/sentinel_eval.py`), `assets`, `render`, `anime`, `episode`, `comic`
- Voice & delivery: `voice`, `voice-audition`, `audio-qa`, `audit`
- UI, eval & maintenance: `webview`, `webview-server`, `eval`, `ablate`, `benchmark`, `observations`, `annotate`, `export`, `pack`, `relevance`, `engines`, `cloud`, `estimate`

## Verification

```bash
source .venv/bin/activate
make test          # core + pipeline pytest (ECHOTALES_LLM_MODE=stub) + webview jest
make verify        # make test + ruff/mypy lint-ratchet
echotales sentinel-eval --spec data/gold/sentinels/ri_ch1.yaml --run-dir <run> --v66-dir data/novels/RI/panels/ch1/v66_phase1 --out data/eval/<run>
```
