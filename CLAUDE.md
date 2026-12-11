# EchoTales — working notes for Claude Code

A pipeline that reads a web-novel volume, builds a bitemporal narrative
knowledge graph, and drives a full-cast audiobook plus a manga-style visual
adaptation from it. **The graph is the research contribution; audio and
visual are demonstration surface.** Read [README.md](README.md) first — it
states scope, the "why this is hard" framing, and known limitations more
concisely than anything below.

## Where the real documentation lives

Do not try to hold this project's architecture in your head from this file
alone — read the source doc for the thing you're touching:

- [`docs/design/master_plan.md`](docs/design/master_plan.md) — **active plan (single source of truth; supersedes `v68_plan.md` and `studio_pipeline_plan.md`)**.
- [`docs/design/v68_plan.md`](docs/design/v68_plan.md) — superseded by `docs/design/master_plan.md` (was EchoTales v68 visual adaptation plan, Stages A–G).
- [`docs/design/decisions.md`](docs/design/decisions.md) — **the learn-the-project log**:
  every decision, why, and effect, kept current by the owner. Start here to
  learn the project; Phase A (extraction rewrite) decisions D8/D10 live there.
- [`docs/design/architecture.md`](docs/design/architecture.md) — the bitemporal model, `state_of()`,
  and Section 11's ten non-negotiables (below).
- [`docs/design/community_roadmap.md`](docs/design/community_roadmap.md) — product framing and M0–M5 milestone context (visual stages governed by `docs/design/v68_plan.md`).
- [`docs/design/plans.md`](docs/design/plans.md) — original phase-by-phase specification (architecture reference; superseded as execution plan).
- [`docs/design/details.md`](docs/design/details.md) — per-file design rationale.
- [`docs/HANDOFF.md`](docs/HANDOFF.md) — **current open tasks and v68 Stage status only** (`Pick up here`). Resolved/superseded items move to [`docs/EVOLUTION.md`](docs/EVOLUTION.md) or [`docs/archive/`](docs/archive/).
- [`docs/EVOLUTION.md`](docs/EVOLUTION.md) — append-only log of architecture decisions and reversals with measured reasons.

If you fix something and it's the kind of finding future sessions need
(a root cause, a measured result, a defect that's only partly fixed), add a
new numbered section to docs/HANDOFF.md rather than leaving it only in a commit
message. That log is what makes a fresh session productive in five minutes
instead of an hour of re-discovery.

## Layout

```
packages/core/       models, store, state_of(), disclosure.py  (imports nothing from pipeline)
packages/pipeline/   ingest -> spans -> mentions -> resolve -> knowledge -> persona ->
                     storyboard -> assets -> render/pages -> voice -> compositor/video -> eval;
                     webview_server.py is also the job / correction HTTP API
packages/research/   research arena (echotales-research): imports core+pipeline, never imported by
                     them (test_import_direction.py).
packages/ecrdt/      standalone research prototype (frozen during Stage A-G)
eval/                Golden evaluation benchmark harness (python -m eval.run_benchmark)
webview/             React review and production UI
scripts/             diagnostic/ (2026-12-05 run; results in data/diagnostic/J_root_causes_and_plan.md), eval/, paper/, review/, maintenance/, reproduce_results.sh, setup.sh
docs/                README.md is the index: HANDOFF (current v68 state), EVOLUTION (history),
                     design/ (incl. v68_plan.md), results/, status/, paper/, archive/
data/                README.md is the map. The parts you touch:
  db/<novel-id>.db     each novel's database (run of record)
  novels/<CODE>/       everything generated for one novel: panels/, video/, audio/, ...
  gold/ eval/          reference sets (incl. gold/sentinels/*.yaml) and measured results
  scratch/             disposable: reruns, test databases, debug output
```

Every default output path comes from `packages/pipeline/src/echotales/pipeline/paths.py`;
nothing else in the code names a folder under `data/`.

Where new files go: a novel's generated media under `data/novels/<CODE>/<kind>/`
(`paths.asset_dir`), an experiment's throwaway database under `data/scratch/`,
a measured result under `data/eval/`, a write-up under `docs/results/`. Never a
new top-level folder in `data/` or a new loose doc in `docs/`.

`packages/core` importing from `packages/pipeline` is a CI failure —
"generation pipelines do not need to understand the novel" is a claim the
project makes structurally, not just in prose.

Pipeline stages run roughly in this order (see `cli.py` subcommands:
`ingest`, `resolve`, `appearance`, `persona`, `voice`, `render`, `eval`,
`query`, `graph`, `export`, `webview`, `reader` (added 2026-10-22, Phase A), plus `ablate`, `observations` and
`annotate` added 2026-09-23 for the evaluation/observer-axis work — see
`docs/EVOLUTION.md` 4.78/4.80/4.81 — and `faithfulness` added 2026-10-18, the
truncate-and-rebuild reader-faithfulness check, 4.104): raw EPUB -> chapters/blocks ->
spans -> mentions (gazetteer + NER) -> identity resolution -> 6b reader (speakers,
appearance facts, validators; `echotales run --skip-reader` omits) -> personas
(bodies/appearance; `persona/canon.py` tables are now empty, text-only) -> world context -> panel direction + image
generation -> voice casting + synthesis -> per-chapter video composite.

## Setup and testing

```bash
source .venv/bin/activate      # uv-managed venv already present at repo root
python3 -m pytest packages/core/tests packages/pipeline/tests   # no GPU needed
```

core+pipeline suite: 3,810 passed, 0 failed, 3 skipped, 1 xfailed (2026-12-10 on master, `ECHOTALES_LLM_MODE=stub`, `-o addopts=""`; ruff 170 vs baseline 202, so `test_lint_ratchet` passes; see HANDOFF 1); webview jest: 258 (29 suites); research: 29 is as of 2026-10-19 and was not re-run. Root `pyproject` testpaths lists only
core and pipeline; pass `packages/research/tests` explicitly (and `-o addopts=""`) to include research.

Everything is stub-first: `ECHOTALES_LLM_MODE=stub` and `--image-engine
stub`/`--engine stub` run the full pipeline deterministically with no GPU
and no network, which is how CI and most iteration works. Real runs use
`ollama` locally (`qwen2.5:7b`, see `config.json` / `.env`) or the Anthropic
API; `config.json`'s `render.direction_first` toggle controls whether panel
direction (LLM) and image generation (local diffusion) run as two decoupled
passes so ollama and a local diffusion pipeline never share the GPU at once.

Running a real render against a novel needs `--db <path> render --novel
<id> ...` — `--db` is a *global* flag before the subcommand, not after it.
`data/scratch/reruns/*.db` are scratch copies used to test extraction fixes against
real data without touching the canonical `data/db/<novel-id>.db`.

## Non-negotiables (docs/design/architecture.md Section 11)

1. ~~No clustering~~ RETIRED by D84 (2026-12-11)
2. Chapter ≠ time — three-axis temporal model
3. Self ≠ persona (continuity of consciousness vs. a body/identity)
4. ~~Generic descriptors never enter the graph~~ RETIRED by D84
5. Retraction ≠ interval end
6. Volume-first processing
7. ~~High-precision automation~~ (retired by D84) with a bounded, measurable review queue —
   escalation rate is a reported metric, not a failure mode
8. The gazetteer compounds (gets cheaper and more accurate deeper into a volume)
9. ~~Precision over recall in local resolution~~ RETIRED by D84
10. Delivery markers override scene sentiment

D84 (2026-12-11): the opponent is now frontier LLMs (measured, never a runtime component) under the 8 GB local runtime (<= 8 GB VRAM, no CPU offload, local models only). Own trained models, ensembles and heavy test-time compute are allowed within 8 GB. Kept: no tuning on test, no novel-specific rules, gold read-only, no novel text to external providers without approval. Retired rules are permitted, not switched on; defaults are unchanged.

## Conventions this codebase actually follows

- **Comments explain why, never what.** Every non-trivial function in this
  repo carries a comment naming the specific bug, measurement, or failure
  mode that shaped it — often with a HANDOFF section reference. Match that
  style: cite the measured failure, not a restatement of the code.
- **"Verified, not asserted."** HANDOFF entries distinguish a fix that was
  run against real data (with numbers) from one that's only "should work."
  Do the same — a real render/query beats reasoning about the code.
- **Versioned output directories, and name them.** Render/voice output goes
  under `data/novels/<CODE>/panels/chN/vN/` etc. (`pipeline/paths.py::next_version`)
  so a rerun never silently overwrites the previous one. `v1`-`v9` had
  descriptive suffixes (`v9_short-clause-scene-restored`); `v10`-`v40`
  didn't, and turned into 31 directories nobody could tell apart without
  re-reading HANDOFF by date. **Every new version gets a short suffix**
  (`next_version` doesn't add one — pass it explicitly, e.g.
  `v44_carry-forward-cast-fix`), and a one-line entry in that novel's
  `data/novels/<CODE>/panels/ch<N>/VERSIONS.md` (what was tried, and an honest
  verdict from a viewer's point of view) **at the same time**, not as a
  follow-up. See `data/novels/RI/panels/ch1/VERSIONS.md` for the format and the
  backfilled history of what v10-v43 actually were (or, for v10-v27,
  weren't — genuinely undocumented, said so rather than guessed).
- **Config split**: `.env` for environment-dependent values (LLM mode,
  hosts), `config.json` for values a human hand-edits directly (gateway
  host/model, render two-phase toggle). Don't add a third mechanism.
  `ECHOTALES_COMPUTE` (`pipeline/compute.py`; `.env`) is the one switch for how
  heavy a run may be: `local-low` (default: director unloaded before the image
  model, memory/GPU guard, 3-scene previews, 4096 director context),
  `local-high` (the old pipeline, 70 scenes); no cloud preset exists (D71). So a bare `render
  --image-engine <real>` makes 3 scenes unless `--tier full`, `--max-panels`
  or `local-high`. `--max-panels` caps scenes, each drawn with 1-3 images.
  `ECHOTALES_LLM_PROVIDER` / `ECHOTALES_IMAGE_PROVIDER` override the preset;
  the hosted paths no longer exist (D71).
- **Source novels are never committed** (`data/raw/`, `*.epub` etc. are
  gitignored) — they're copyrighted texts supplied locally. Never write
  code that assumes they exist in git, and never add one to a commit.
- **CLIP's 77-token budget is a hard constraint** on every image-prompt
  path (`persona/prompt.py::fit_to_budget`) — a prompt field is a priority
  ranking, not reading order, and low-priority clauses are expected to fall
  off the end silently. When editing prompt assembly, check what actually
  survives truncation, not just what was appended.
- Commit conventions are in `.claude/RULES.md` (not shared with the repo,
  local only): push commits individually, never a `Co-Authored-By: Claude`
  trailer, no emoji or `§`-style symbols in commit messages.
- **After a considerable change, invoke the `docs-sync` subagent** (Agent
  tool, `.claude/agents/docs-sync.md`) before ending the turn — a new
  pipeline stage, a call path rerouted, a bug fixed that a doc calls open,
  a new flag/config value. This is how docs/HANDOFF.md and friends stay true
  rather than drifting (see 4.49/4.50: a fix documented as "not yet
  implemented" was actually already half-written and broken). Skip it for
  trivial edits (typos, formatting, comment-only changes).

## Current known issues

Product track (2026-11-22, EVOLUTION 4.168-4.195, decisions D60-D68): reviewer speaker decisions are stored as attribution method `HUMAN` and final everywhere (D29-D32); `voice` defaults to engine `chatterbox`, narrator `hifitts9136` (`config.json` `voice.narrator`); `render --density beat|dense`; one locked identity per character body plus a local vision check (D61); reader stays on `gemma2:9b` (D62: LotM 96.5, RI 96.4, ORV 89.7 on model-drafted silver references); colour webtoon look by default, `--look bw` black-and-white manga look on `render` and `pages` (4.188, unit-tested only); heavy work GPU-first with NVENC video encodes (4.189); `echotales comic fetch <url>` and the Studio's "Paste a chapter link" (4.191); P&P casting fixes: gender, merges, stable voices, first-name prior (4.190, 4.192, 4.193); panel round 8 (4.194, D68); `echotales pages` defaults to `--format webtoon`; single-panel redraw and candidates (4.179); `LICENSE` (Apache-2.0) exists. OPEN and owner-dependent items are in HANDOFF "Pick up here - 2026-11-22": the owner's listen/watch of the showcase in `data/exports/showcase_20261122/`, benchmark references not human-checked, gemma2:9b CPU spill, the deploy needs the owner. CI exists (`.github/workflows/ci.yml`) but has never run on GitHub.

Local models only (2026-12-05, D71): every hosted provider (Anthropic, OpenAI-compatible, Gemini, OpenRouter, RunPod, ElevenLabs) and the `cloud` compute preset were removed, and `packages/pipeline/tests/test_no_api_clients.py` fails if one comes back; the earlier D65 cloud sentence is gone with them. Models are 8B class or smaller (D70) on 8 GB VRAM.

Name extraction (2026-11-27, branch claude/romanized-ner): mention detection is model-backed (`fast` GLiNER or `hybrid` GLiNER + spaCy + qwen3:8b classifier, chosen by `ECHOTALES_COMPUTE`, `run --ner`), D69; size-class model ceiling, D70 addendum; resolve gate no longer force-links titles; EVOLUTION 4.201.

Research track: `docs/research/DECISION_LOG.md` is the state of record (EVOLUTION 4.101).

Current work (2026-10-22): Phase A reader (default `gemma2:9b`) and Phase B
review gate (`review_gate.py`, `bible_lock`, Studio tab `bible`) built
(EVOLUTION 4.123/4.124). Gate A NOT met: best v11 speakers 85% overall (LotM
95.4, RI 76.2, ORV 77.9), appearance 21/31, silver references. Non-stub
renders need a current bible lock; `data/db/` DBs are unstamped (409). See docs/HANDOFF.md and docs/design/decisions.md.

See docs/HANDOFF.md's "Pick up here" section for the actual current state — it
changes every session (the numbered session log itself moved to
docs/EVOLUTION.md, latest section 4.195). The NER-windowing re-run (EVOLUTION
4.76) that an earlier session left unmeasured did run (4.84): the
"`ollama` unreachable" blocker was a misdiagnosis — the daemon was simply
not started — and the fix is now measured on real data (CEAF-e recall
25.2%→48.9%). The current top finding is that the scorer cannot link by
arithmetic (max probability 0.550 vs. the 0.80 threshold, `docs/results/
EXPERIMENT_RESULTS.md`, SCORER_DIAGNOSIS section) and that hard cases are lost at mention detection,
not retrieval (EVOLUTION 4.85/4.86). The render/direction pipeline work
described in 4.51/4.52 is still open but is no longer the top priority;
`.claude/agents/image-gen-debugger.md` is still scoped to it if you're
picking up that thread specifically.
