# EchoTales — File-Level Details

What every file does, why it exists, and the non-obvious decisions inside it.
For the high-level picture see [`docs/design/architecture.md`](architecture.md).

Kept current as modules land. Files not yet written are marked **(pending)**.

---

## Root

### `pyproject.toml`
uv workspace root, `package = false` — the root is a virtual project, not a
buildable one. Members are `packages/*`.

Pinned to **Python 3.12** (`>=3.12,<3.13`) even though the machine runs 3.14:
ML wheels (sentence-transformers, torch) lag the newest interpreter.
`uv sync --python 3.12`
fetches it.

Holds shared tool config so it lives in one place: ruff (line length 100, `E W
F I B UP N SIM RUF`), mypy (`strict`, pydantic plugin), and pytest markers —
`slow` (loads ML models), `corpus` (needs the EPUBs), `net` (needs ollama or
network). The markers exist so CI can run `-m "not slow and not corpus and not
net"` on a bare checkout.

### `README.md`
Orientation for a new contributor: what the project is, why the naming problem
is hard, layout, setup, and the data-handling rule (novels not committed;
`data/gold/` holds offsets, not text).

### `docs/design/architecture.md`, `docs/design/details.md`
This documentation pair. Architecture is the conceptual model; details is the
per-file map.

### `docs/design/plans.md`
The original design document. Treated as the specification — section numbers
are cited throughout the code (`docs/design/plans.md Section 4.3`, non-negotiable #5, etc.) so any
reader can trace a line of code back to the decision that motivated it.

---

## `packages/core/` — the graph

Imports **nothing** from the pipeline. Enforced in CI, because "generation
pipelines do not need to understand the novel" is a claim the paper makes.

### `src/echotales/core/enums.py`
Every controlled vocabulary. Deliberately not bare strings — several carry
behaviour that would otherwise be duplicated at call sites.

| Enum | Purpose | Notable members / properties |
|---|---|---|
| `TargetKind` | `SELF` vs `PERSONA` | decides where an attribute routes |
| `AliasType` | the Section 4.1 typology | `.enters_graph` is `False` only for `GENERIC_DESCRIPTOR`; `.is_transfer_eligible`; `.is_speaker_relative` |
| `SpanType` | the 8 span kinds | `.is_renderable_visually` excludes `NARRATION_EXPOSITION` — kept in audio, skipped in panels |
| `ReferenceMode` | is the mention physically present? | `.is_physically_present` gates panel casting |
| `TruthStatus` | `TRUE`/`CLAIMED`/`CONTESTED`/`FALSE`/`UNKNOWN`/`FABRICATED`/`INFERRED` | `FABRICATED` = invented wholesale, not impersonating a real person |
| `AssertedBy` | provenance of a claim | narrator / character / rumour / system window / inference |
| `SegmentType`, `NarrativeLayer`, `Canonicity` | segmentation vocabulary | `VOIDED` keeps facts queryable, just off-canon |
| `BlockType` | Phase 0 output | `.is_story_content` filters out author/translator notes and nav junk |
| `EventType` | the append-only log vocabulary | **`RETRACT` and `CLOSE_INTERVAL` are separate members on purpose** |
| `Decision` | `LINK`/`NEW`/`DEFER` | the three-way gate |
| `Prominence` | `PRINCIPAL`/`RECURRING`/`INCIDENTAL` | generation budget per entity |
| `Provenance` | `MACHINE`/`HUMAN_VERIFIED`/`HUMAN_AUTHORED` | keeps silver and gold distinguishable |
| `AttributionMethod`, `ResolutionMethod` | which tier produced an answer | feeds the escalation-ladder metric |

Also defines `OBSERVER_READER` and `OBSERVER_SYSTEM`.

### `src/echotales/core/interval.py`
The fuzzy temporal interval and its three-valued algebra. Small file, and the
one most worth reading closely.

- `Certainty` — `CERTAIN` / `PLAUSIBLE` / `EXCLUDED`. `__and__` combines
  independent constraints and takes the *weaker* value, so a story-time check
  AND a knowledge-time check compose correctly. `.is_possible` is "anything but
  excluded".
- `FuzzyInterval` — frozen model of `from_lb/from_ub/to_lb/to_ub`. The
  validator rejects inverted bounds and any interval that could never be
  non-empty.
- Constructors carry the semantics:
  - `point_known(start, end)` — both endpoints attested.
  - `open_ended(start, last_evidence=…)` — **`to_lb` is the last evidence, not
    the start.** This is the decay property: a fact attested once at chapter 20
    is only PLAUSIBLE at chapter 400, because in this genre the title has very
    likely changed hands. Reporting CERTAIN there is the fabricated precision
    the whole model exists to prevent.
  - `since_before(first_evidence)` — start unbounded below. This is the reveal
    shape, and it is what lets a chapter-200 disclosure bind a fact back to
    chapter 1 without contradicting the first-attestation prior.
  - `unbounded()` — no temporal claim at all.
- `with_evidence_through(pos)` — re-attestation grows the certain zone.
  Monotonic; never moves evidence backwards.
- `contains(pos)` / `overlaps(other)` — the three-valued predicates.
  `overlaps` drives the co-presence signal in the resolver.
- `with_end(lb, ub)` — the `close_interval` operation. Explicitly *not*
  retraction; the docstring says so because the two are easy to conflate.

### `src/echotales/core/models.py`
Pydantic v2 models for every table in Section 5.

- `DiscoursePosition` — `(chapter, offset)`, total order, with comparison
  operators and `as_sortable()`/`from_sortable()` for SQL indexing.
- `Block`, `Chapter` — Phase 0 output. `Block.italic_ranges` preserves source
  emphasis (an independent inner-monologue signal that only survives because
  ingestion is EPUB-based); `Block.system_fields` holds parsed
  `SYSTEM_WINDOW` key-values. `Chapter.number` is a `float` so split chapters
  (45.1) are representable.
- `Span` — a classified span with speaker, `co_speaker_self_ids` (joint
  attribution is a first-class outcome) and `delivery_markers`.
- `NarrativeSegment` — the discourse-span → story-span mapping.
- `Self`, `Persona`, `SelfPersonaBinding` — the entity split.
- `TemporalFact` — base class carrying `timeline_id`, `interval`,
  `learned_at_pos`, `observer_id`, `asserted_by`, `truth_status`,
  `retracted_at`, `evidence`, `confidence`. Subclassed by `AliasBinding`,
  `Attribute`, `Relation` so every fact is uniformly time- and
  observer-scoped.
- `AliasBinding` — has a `model_validator` that **raises on
  `GENERIC_DESCRIPTOR`**. Non-negotiable #4 enforced at the type level rather
  than by convention, so no call site can persist one by accident.
- `Mention`, `Observation`, `ResolutionEvent`.
- `EvidenceVector` + `FEATURE_ORDER` (all 10 signals) and **`SCORED_FEATURES`**
  (the 5 actually fed to the model). The other three are hard pre-filters /
  blockers — see `resolve/score.py::prefilter`. Ordering is frozen so weights
  stay aligned across runs.
- `Candidate`, `ResolutionOutcome`, `StateOfResult`.
- `Job` — the Product Orchestration track's HTTP-facing unit of work
  (`kind`, `run_id`, `status`, `params_json`, timestamps, `error_summary`).
  Deliberately a thin layer on top of `PipelineRun`/`StageRun`
  (`pipeline_run.py`), not a replacement: a `Job` is "what did I ask the
  server to do and is it done," `PipelineRun`/`StageRun` stay the
  pipeline-internal provenance record the job's execution writes into.
  `status` reuses `StageStatus` rather than inventing a parallel enum.

### `src/echotales/core/store.py`
SQLite persistence. Schema as a single `executescript` string; WAL mode;
foreign keys on.

Design commitments:
- **The event log is append-only.** `resolution_event` is never updated or
  deleted, so any state is reconstructable by replay and a bad chapter-40
  decision is auditable from chapter 190. `seq` is `UNIQUE`.
- **Facts are closed, never deleted.** `close_alias_interval` moves the end
  bounds; `retract_alias` sets `retracted_at`. Two methods, matching the two
  event types.
- `iter_chapters()` is a **generator**. The machine has ~4.5 GB free RAM and a
  500-chapter novel's parsed blocks will not fit alongside an NER model.
- `normalize_alias()` only casefolds and squashes whitespace. Honorific
  stripping is deliberately *not* done here — that is a scoring concern, and
  normalising it at the index level would silently merge "Elder Wang" and
  "Wang", destroying evidence the scorer needs.
- `find_alias_bindings()` returns **all** holders, unfiltered by time. Alias →
  target is one-to-many; hiding the ambiguity here would defeat the resolver.
- Infinities round-trip through `REAL` columns; noted in a comment because it
  looks like a bug worth "fixing".
- `llm_call` table — every routed call with tier, model, escalation reason,
  tokens, latency. Evaluation data, not telemetry. `escalation_stats()`
  aggregates it. **`escalation_summary()` (EVOLUTION 4.79, 2026-09-23)** is
  the version actually wired to output — printed at the top of every `eval`
  run, read off this table directly rather than a router's in-process
  counter, because `eval` runs in a separate process that makes no LLM calls
  and a router-side counter would truthfully report 0 of 0 and look like a
  working metric. First real reading on RI: 370 calls, **0 escalations,
  0.0%** — the ladder has never escalated on this corpus.
- `observation` table + `add_observation`/`add_observations`/
  `observations_for`/`count_observations`/`observers` (EVOLUTION 4.80,
  2026-09-23) — the observer axis's writer, which did not exist before this
  session; the table was empty on every shipped database. `INSERT OR
  IGNORE`, not `REPLACE`: the earliest witnessing is the true one, and a
  later re-witnessing must not push a character's knowledge later.
- `derived_artifact` + `invalidate_by_facts()` — read-set intersection.
- `ref_image_candidate` / `ref_image_selection_log` (`SCHEMA_VERSION` 3) —
  reference-image review queue, see `persona/refimg.py` below.
  `add_ref_image_candidate`/`log_ref_image_event` were shipped without the
  `self.conn.commit()` every other write method here has; writes were
  silently lost on process exit until a restart-persistence check caught
  it (EVOLUTION 4.53).
- `novel.visual_genre` (nullable, additive migration; EVOLUTION 4.105) is the
  project's chosen image-generation genre (`persona/genre.py`); NULL means
  "not chosen", which detection fills in at render time rather than at
  migration. `set_visual_genre()` writes it. **`add_novel()` is an upsert
  (`ON CONFLICT(id) DO UPDATE`), no longer `INSERT OR REPLACE`**: replacing the
  row reset every column the statement did not name, so a re-ingest would have
  dropped the chosen genre. Any new `novel` column must stay out of the
  upsert's SET list for the same reason.
- `job` table + `add_job`/`update_job`/`get_job`/`list_jobs` (Product
  Orchestration track) — follows the exact `pipeline_run`/`stage_run`
  schema pattern (`store.py:379-419`, `1709-1866`) rather than a new
  parallel persistence style. `list_jobs(novel_id)` is what
  `GET /api/projects/<id>/jobs` reads.

### `src/echotales/core/readset.py`
Read-set tracking for incremental invalidation.

- `CacheTier` — `TEXT` / `GRAPH` / `RENDER`, with
  `.invalidated_by_graph_events` false only for `TEXT`.
- `fact_ref()` and friends build **string** references rather than integer row
  ids, so read sets survive a database rebuild in which autoincrement ids would
  shift.
- `hash_read_set()` sorts before hashing (blake2b, 16 bytes), so two artifacts
  that read the same facts in different orders share a digest.
- `ReadSetRecorder` — context manager threaded through `state_of`.
- `observable_ref(fact)` (EVOLUTION 4.80, 2026-09-23) — a stable id per
  temporal fact for the observer axis, derived from the fact's content, never
  a row id, so the same assertion re-derived by a re-resolve lands on the
  same ref and a character's recorded knowledge doesn't silently reset on
  every pipeline run. Deliberately excludes interval, learned-at position and
  truth status — those are *when and how* a fact is held, not whether someone
  witnessed it.

### `src/echotales/core/state.py`
`state_of()` — the central query. Four filters compose:

1. **Story-time containment** — via the fuzzy algebra, scoped to a timeline.
   Mismatched timelines return `EXCLUDED` rather than being compared, because
   cross-timeline ordering is a partial order and comparing would invent an
   ordering the text never gave.
2. **Knowledge time** — `learned_at_pos <= knowledge_pos`. `observer_scope()`
   returns `None` (= all) only for `SYSTEM`; a character observer sees only
   facts recorded for them and **does not inherit reader knowledge**.
   `_visible_to_observer` (EVOLUTION 4.80, 2026-09-23) is the enforcement: a
   character observer may hold a READER-stamped fact only through an
   explicit `observation` row — the one door — and their knowledge time is
   when *they* witnessed it, not when the narrator told the reader. Before
   4.80 this filter was logically correct but vacuous: every fact in every
   shipped database was stamped `READER` and the `observation` table was
   empty, so a character observer matched nothing and got an empty result
   rather than a genuinely smaller one. `StateResolver.default_observer`
   lets a resolver-wide observer be set once (used by `render --observer`)
   rather than threaded per call, so a missed call site can't silently fall
   back to `READER` and reintroduce the spoiler the axis exists to prevent.
3. **Truth status** — with the subtlety that a fact carrying `retracted_at` is
   governed by *position alone*: visible before the reveal, hidden after. The
   standalone `FALSE` filter must not also fire for it, or the observer's past
   belief gets erased. (This was a real bug the tests caught.)
4. **Canonicity** — `VOIDED` timelines excluded.

Other notes:
- `knowledge_pos` defaults to `chapter=int(position)` **only on
  `MAIN_TIMELINE`**, where the default segmentation sets `story_seq = chapter
  index`. Inside a dream that identity does not hold, so the default there is
  "unbounded". (Also a real bug the tests caught.)
- Attributes resolve last-learned-wins per key, so a character described
  black-haired at ch 3 and white-haired at ch 150 renders correctly at each.
- `persona_ids` is a **list** — concurrency is legitimate and is how clones and
  simultaneous disguises are represented.
- **`current_bindings()` (EVOLUTION 4.104, 2026-10-18)**: persona bindings are
  passed through it before use (`state_of`, `co_present_personas`, and in
  `persona/split.py` `persona_at`/`bodies_of`). A body change is confirmed only
  by later chapters, so the prefix-causal persona build writes the old body
  twice -- open-ended (learned at its start) and closed at the change (learned
  at the confirmation). `current_bindings` keeps, per (persona, timeline,
  observer, `from_lb`), the later-learned row. Filter by knowledge time
  *first* and pass the result in, so a reader before the confirmation still
  sees the open row. A persona worn in two separate stints starts twice and
  keeps both rows. A store with one binding per persona is returned unchanged.
- `resolve_alias()` returns *all* temporally valid holders with their
  certainty. A candidate-set filter, never a resolver.
- `concurrent_personas()` supports suppressing the co-presence penalty for
  clones.

### `tests/test_interval.py`
34 tests. Hypothesis strategies generate well-formed intervals; properties
cover totality, that `CERTAIN` implies containment in the widest extent, that
widening bounds never strengthens certainty, and that overlap is symmetric.
Named cases cover the decay property, re-attestation, and fuzzy-end transfer.

### `tests/test_state.py`
40 tests organised as **one class per row of the Section 3 case table**: ordinary
character, reincarnation, body swap, clone/avatar, possession, sustained
disguise, dream persona. Plus transferable titles, retraction-vs-interval-end,
knowledge time, voided spans, attribute routing, certainty propagation, and
store mechanics (event log, invalidation, read sets).

The headline test is
`TestSustainedDisguise::test_the_two_views_differ` — one query, differing only
in observer, returning different alias sets. As of EVOLUTION 4.80
(2026-09-23) this is also confirmed on real data, not only the unit test:
RI's Bai Ning Bing at chapter 200 returns 2 aliases for `READER`, 1 (a strict
subset) for a witness present at her reveal, and 0 for a non-witness — the
first time `docs/design/architecture.md`'s own acceptance test has returned a differing
result on real data in the project's life. `packages/core/tests/
test_observer_axis.py` (10 tests) now pins the subset property itself, plus
that a witness does not know *before* they witnessed it and that `SYSTEM` is
unaffected as the evaluation oracle.

---

## `packages/pipeline/` — ingest, resolve, evaluate

### `src/echotales/pipeline/cli.py`
`argparse` entry point exposing `run`, `ingest`, `resolve`, `review`,
`query state-of`, `eval`, `export`, `webview`, `webview-server`, and
`faithfulness` (2026-10-18: `--novel`, `--cuts`, `--whole-volume-personas`,
`--work-dir`, `--out`; exit 1 on divergence, 2 on bad input; implemented in
`eval/faithfulness.py`, EVOLUTION 4.104). Kept
importable with **no optional dependencies installed** so `--help` works on
a bare checkout; the heavy import happens inside `main()`.

`webview` takes `--format {static,react}` (default `static`) and repeated
`--source DB_PATH:NOVEL_ID[:LABEL]`. `webview-server` takes the same
`--source` shape (optional since 2026-10-31; projects are discovered from `data/projects/`) plus `--host`/`--port` (default `127.0.0.1:8787`) and has
no format flag — it only ever serves the live, correctable payload.

`render` (EVOLUTION 4.106): `--image-engine` and `--max-panels` default to
None and are resolved from `compute.policy()` in `cmd_render` (so the default
render is a 3-scene preview under `local-low`); new `--tier preview|full`,
`--ignore-resource-guard`, `--version-suffix NAME`, and `runpod` as an engine
name. `--max-panels` caps scenes, each drawn with one to three images.

### `src/echotales/pipeline/commands.py`
Dispatch layer behind the CLI, one function per verb.

`cmd_run` builds a single `ModelClient` for the whole run
(`_build_client`) and threads it into every stage that can use one, rather
than each stage constructing its own — preflighted once before the first
chapter, so a missing/oversized model fails immediately instead of at
chapter 140. Returns `None` on the `stub` backend rather than a stub
client: a stub client would make a stage take the model-backed code path
and get canned answers, which would print as a working LLM run without
being one.

`cmd_webview`/`cmd_webview_server` parse the repeated `--source` flag
(`DB_PATH:NOVEL_ID[:LABEL]`, split on `:` with `maxsplit=2` so a Windows
drive-letter path would still break — not hit yet on this project's
platforms) and hand a list of `NovelSource` to `webview.py`/
`webview_server.py`.

`cmd_render` (EVOLUTION 4.106) resolves the engine, scene count and two-phase
flag from `compute.policy()`, prints one `compute:` line, and returns exit 2
with the numbers when `compute.resource_refusal` refuses a local render
(`--ignore-resource-guard` skips it). `_build_client(store, tasks=...)` passes
the stage's tasks to `require_ready`; render passes `{Task.PANEL_DIRECTION}`
because the preflight otherwise refused it over `llama3:latest`, which a
render never calls. `--version-suffix` is sanitised to `[A-Za-z0-9-]` and
appended to `next_version`'s name.

### `src/echotales/pipeline/config.py`
`Settings` via pydantic-settings, prefix `ECHOTALES_`, reading `.env`.

`LLMMode` is the switch that matters: `stub` / `local` / `api` / `hybrid`.
Also holds `escalation_confidence_threshold` (0.75),
`max_escalations_per_run` (a hard ceiling so a misconfiguration cannot turn a
600-chapter job into an unbounded API bill), `window_size` (40 chapters per LLM
window) and `conformal_alpha` (0.05).

Compute and provider settings (EVOLUTION 4.106): `compute` (`local-low`
default), `llm_provider`, `image_provider`, `local_image_engine` (`noobai`),
`preview_scenes` (3), `full_scenes` (70), `low_compute_num_ctx` (4096),
`low_compute_director_model` (empty), `low_compute_min_free_ram_mb` (3000), and
empty-by-default hosted variables (`runpod_*`, `openai_*`, `gemini_*`). All are
`ECHOTALES_*`; none reads an existing `OPENAI_*`/`RUNPOD_*`/`GEMINI_*`
variable. `ModelBackend` gained `RUNPOD`, `OPENAI`, `GEMINI`, selected by
`ECHOTALES_LLM_PROVIDER` or the cloud preset, not by `ECHOTALES_MODEL_BACKEND`.

### `src/echotales/pipeline/compute.py`
`ECHOTALES_COMPUTE` as one value, because the pieces only make sense together:
a preview tier without the memory guard is a smaller crash. `policy()` reads
the settings into a frozen view (`mode`, `llm_provider`, `image_provider`,
`scenes_for(tier)`, `director_num_ctx`, `director_model`, `force_sequential`,
`http_engines()`, `llm_missing()`); `resource_refusal(engine, http=)` returns
the reason a render must not start (busy GPU, available RAM under the
threshold, a hosted provider with a variable unset, named by variable never by
value) or None. `local-low` is the default because the 8 GB development
machine ran out of memory mid-render (2026-10-02, and 2026-10-18 with 20 GB of
swap in use). The 4096 context is a measurement: `gemma2:9b` at 8192 was 9.5
GB with 2 GB in system RAM; at 4096, 8.1 GB, 7.4 in VRAM; the longest LotM
chapter 1 director prompt is about 3,400 tokens at a pessimistic 3 chars per
token (an estimate, not gemma's tokenizer). The director's model is not
swapped by default because `qwen2.5:7b` ignored the director's negative rules
in the RI ch1 measurement. `IMAGES_PER_SCENE` (3.3) and `SECONDS_PER_PANEL`
(NoobAI about 45 s per image) feed the Studio's estimate. Tested without a
network in `test_compute_policy.py`; the hosted branches never made a real
request.

`ComputePolicy.context_scale` (EVOLUTION 4.134) widens text windows where the
model has the room: 1 unless the provider is RunPod, then
`max(1, min(cloud_context_scale, runpod_llm_context // llm_local_num_ctx))`
(defaults 4, 32768). Only the reader's speaker windows use it. Beat and scene
limits are deliberately unscaled: they define how much text becomes one image,
not a token budget.

### `src/echotales/pipeline/llm/client.py`, `gateway.py`, `tasks.py`
`ModelClient.backend` consults `compute.policy().llm_provider` first and falls
back to `ECHOTALES_MODEL_BACKEND` (EVOLUTION 4.106). OpenAI, Gemini and RunPod
build a `gateway.GatewayProvider` through `_hosted()` (base URL, key, model per
provider) rather than three clients, since they share the OpenAI chat protocol;
`GatewayProvider.available()` also accepts Gemini's `models/<name>` ids. The
ollama provider cache is keyed `model@num_ctx` and only `Task.PANEL_DIRECTION`
gets the policy's capped context and optional model. `preflight(tasks)` /
`require_ready(tasks)` and `tasks.models_required(backend, tasks)` check only
the models the given tasks use (None = all, as before); a missing hosted
variable fails preflight with its name before any request.

### `src/echotales/pipeline/llm/base.py`
Provider protocol. Every call site requests **structured output validated by a
Pydantic schema**, never free text — an unparseable answer must fail loudly at
one call site rather than silently corrupt a downstream heuristic, and a
validated schema is what makes a 7B local model and an API model genuinely
interchangeable.

Providers never retry or fall back on their own; that is the router's job, so
every escalation is recorded in one place.

`extract_json()` is more forgiving than it first looks, deliberately: it tries
raw text, then a fenced block, then the outermost brace-balanced span (tracking
string state so a `}` inside a string does not terminate it). Small local models
wrap JSON in prose far more often than large ones, and rejecting those would
inflate the escalation rate with purely cosmetic failures — distorting the very
metric the ladder exists to report. Text that already starts with `{` is handed
straight to pydantic, whose error message is better than anything re-derived
here.

### `src/echotales/pipeline/llm/stub.py`
Deterministic canned responses. Makes CI able to exercise Phases 1–6 with no
GPU, no model download and no network, and makes resolver tests independent of
a language model's mood.

`_empty_for_schema()` builds the most conservative instance a schema accepts —
the stub **declines rather than guesses**. If it invented plausible answers, a
"no LLM configured" bug would surface as quietly wrong output instead of as
itself.

### `src/echotales/pipeline/llm/ollama.py`
The bulk tier. Passes the JSON Schema to ollama's `format` parameter
(constrained decoding) *and* renders it into the prompt — constrained decoding
fixes syntax, not comprehension. Long default timeout (180 s) on purpose: a
spurious timeout would escalate an answerable case to the paid tier and skew
the report.

### `src/echotales/pipeline/llm/anthropic.py`
The escalation tier. Imported lazily so a checkout without the optional
`anthropic` extra still runs in `stub` or `local` mode. Prefills an opening
brace in the assistant turn to suppress preamble.

### `src/echotales/pipeline/llm/router.py`
**The escalation ladder — a measurement instrument, not plumbing.**

`EscalationReason` is an enum, not free text, so the report can group by cause:
`LOCAL_UNAVAILABLE`, `LOCAL_PARSE_FAILURE`, `LOW_CONFIDENCE`,
`CALLER_REQUESTED`, `BUDGET_EXHAUSTED`.

Every call is logged including the ones that never escalate — a rate is
meaningless without its denominator — and a *failed* local attempt is logged
before its escalation, so the stats cannot overstate how well the cheap tier
performs.

`force_escalate` is how the resolver says "the conformal gate already returned
DEFER on this one", which is the highest-value use of the expensive tier. If
the API tier fails, a usable local answer is preferred over raising.

### `src/echotales/pipeline/ingest/epub.py`
EPUB container reading over `zipfile` + `lxml` rather than a reader library —
the parts needed (spine order, TOC labels) are a few lines of XPath, and a
reader library would normalise away exactly the per-source quirks the adapters
exist to handle.

**The TOC is the authority on chapter identity, never the filename.** The RI
export names Chapter 1 `page-0.html`. `_find_opf()` falls back to scanning for
a `.opf` when `META-INF/container.xml` is absent, which that same export needs.

`parse_chapter_label()` handles `Chapter 45.1` (split chapters stay floats, so
45.1 never collapses onto 45) and flags side stories / interludes as
unnumbered rather than defaulting them to 0, which would collide them into the
main sequence.

### `src/echotales/pipeline/ingest/classify.py`
Block-level classification. Deterministic and conservative: anything not
clearly special stays `PROSE`, because a false `NON_DIEGETIC` silently deletes
story content while a missed one only adds noise.

`SYSTEM_WINDOW` detection requires a bracket or a system keyword **and** at
least two `Key: Value` lines. Being strict matters — misreading dialogue as a
stat block would inject fabricated attributes at the highest-confidence tier in
the pipeline.

`_APPENDIX_HEADINGS` covers the publisher back matter. These are excluded
because they describe *end-of-volume* state; letting them in would hand the
reader knowledge they do not have yet and defeat the knowledge-time model.

DIALOGUE vs PROSE is deliberately **not** decided here — a paragraph routinely
mixes a spoken line with its narration, so that is a Phase 1 span-level call.

### `src/echotales/pipeline/ingest/adapters/`
- `base.py` — `SourceAdapter` ABC, HTML walking, and `ChapterRange`
  (inclusive at both ends, float-valued so split chapters fall in naturally).
  `extract_block()` flattens an element to text while recording **emphasis
  character ranges**, re-mapped onto the whitespace-normalised string so the
  offsets stay valid against what is actually stored. `<hr>` becomes a `* * *`
  scene-break marker — free evidence for Phase 2.

  Back matter latches only *after* the first real chapter has been seen.
  Several appendix headings ("Table of Contents", "Front Cover") also appear as
  front matter, and latching on those skipped the entire novel — a real bug the
  tests now pin down.
- `lightnovelworld.py` — RI. Narrows to `div.chapter-ugc` and drops the
  repeated bold title paragraph (only within the first two blocks, so a
  mid-chapter cross-reference is not deleted). Left in, that paragraph
  manufactures a context-free mention at offset 0 in every chapter whose title
  names a character.
- `calibre.py` — LOTM. Drops the leading `<h1>` (the TOC already carries the
  title). The `<i class="calibre6">` inner-monologue markup is handled by the
  base extractor.
- `generic.py` — fallback for an unfamiliar EPUB; the intended first step when
  adding a novel.

### `src/echotales/pipeline/ingest/sources.py`
Loads `data/sources.toml` into `SourceConfig`. Registering a novel is a config
block naming an adapter, a path and a chapter range — never a code change.

### `src/echotales/pipeline/ingest/normalize.py`
Romanization normalization and translator-handoff detection.

`normalize_romanization()` folds case, diacritics, internal punctuation and
**all** whitespace, so "Shi-Cheng" / "Shi Cheng" / "ShiCheng" collapse. Removing
spacing entirely is aggressive on purpose — Chinese given names are romanised
with inconsistent word breaks that carry no information — and is therefore
applied per-source rather than globally.

The normalised form is a **matching key, never a display form**. The original
surface string is always what gets stored and shown.

`detect_translator_handoffs()` looks for a batch of surface forms that vanish
and are simultaneously replaced by romanization *variants of themselves* at one
chapter boundary (threshold 20, per docs/design/plans.md). One name changing is noise;
twenty changing together is a new translator — and to an entity resolver that
looks exactly like a cast of new characters arriving at once, which is why it
is detected explicitly. Adjacent detections are collapsed so one handoff is not
reported several times.

### `src/echotales/pipeline/ingest/runner.py`
Phase 0 orchestration. Streams chapter by chapter, committing in batches, so
nothing accumulates a whole novel in memory.

`ingest_config()` honours `config.chapters` unless the caller overrides it —
ignoring it silently ingested all 500 chapters of a novel configured for 199
(another bug the tests caught). `_find_gaps()` reports chapters the range asked
for but ingestion did not produce; a silently skipped chapter is a hole in the
discourse timeline that makes every downstream position subtly wrong rather
than obviously broken.

**Measured on the real corpus:** RI 1–199 → 199 chapters / 16,360 blocks / 499
emphasis blocks in 3.0 s. LOTM 1–213 → 213 chapters / 16,670 blocks / **1,325**
emphasis blocks in 3.2 s. No gaps in either.

### `tests/test_llm.py`
33 tests: JSON extraction from messy model output, stub behaviour, and every
router branch — confident-local-kept, low-confidence escalation, unavailable
and parse-failure escalation, `force_escalate`, API-failure fallback, budget
exhaustion, and the accounting invariants.

### `tests/test_ingest.py`
57 tests. Synthetic EPUBs are built in a temp dir (`build_epub()`) so CI needs
no corpus; tests against the real files are marked `corpus` and skip when
`data/raw/` is empty.

### `src/echotales/pipeline/spans/delivery.py`
Delivery-marker extraction. ~90 markers across six polarities: `FLAT`,
`HEIGHTENED`, `HUSHED`, `COLD`, `WARM`, `HESITANT`.

`dominant_polarity()` gives `FLAT` absolute precedence — non-negotiable #10.
The canonical case is a protagonist described "expressionless" during the most
violent scenes: a scene-level sentiment model reads the carnage and assigns a
dramatic voice, which is exactly wrong, because the contrast between the
flatness and the carnage *is* the characterisation. A majority vote or an
average would let the surrounding drama back in through the side door.

Alternation is ordered longest-first so "in a low voice" is not reduced to
"low".

### `src/echotales/pipeline/spans/classify.py`
Phase 1. Splits blocks into spans and types each one.

Three signals, in decreasing reliability: quotation marks, **source emphasis**,
attribution verbs. Emphasis is trusted above everything else — the translator
marked it explicitly, whereas every other cue is inference.

`split_block()` splits at **both quote and emphasis boundaries**. That emphasis
is a boundary rather than a span attribute was a real bug: translated volumes
put an italicised thought and its trailing narration in one paragraph, so
quote-only splitting yields a single span in which the emphasis covers 13–44%
of the text and fails any coverage threshold — discarding the exact signal that
motivated ingesting EPUB over PDF. Fixing it moved `INNER_MONOLOGUE` from 2.7%
to 14.1% (RI) and 2.1% to 5.6% (LOTM).

`_is_quote_open()` / `_find_closer()` keep a mid-word apostrophe from opening or
closing a quote, and let an unterminated quote run to end-of-block (the normal
shape of a multi-paragraph speech).

`_promote_crowd_runs()` re-types short exclamations only when three or more
appear in a run. One "Impossible!" beside a named speaker is that speaker's
line; three unattributed in a row is a crowd, and forcing a speaker onto each
would invent three attributions from nothing.

Thought verbs include the "said in his heart" calques, which are the
highest-yield members of the set in translated Chinese web fiction.

**Measured:** RI 21,297 spans / 199 ch; LOTM 23,540 / 213 ch (~107–111 per
chapter).

### `src/echotales/pipeline/segment/markers.py`
Rule-based boundary markers: dream entry/exit, flashback entry/exit, vision,
time skip, scene break.

Confidences are deliberately uneven. Dream entry is formulaic **in the one
novel here that uses dreams at all** — it is not a genre feature, and
`MarkerSet` keeps the detector opt-in per novel. Where present, the formula
("his vision changed") and scores 0.85; flashback openers score 0.5 because
"years ago" appears in ordinary dialogue constantly and must never mint a
timeline on its own.

### `src/echotales/pipeline/segment/detect.py`
Builds `NarrativeSegment` rows from markers.

Default is **one chapter → one MAIN segment, `story_seq = chapter index`**,
which reduces the whole temporal apparatus to naive behaviour on a linear
novel. Overrides need `confidence >= 0.7` (`PROMOTION_THRESHOLD`) and a span of
at least `MIN_SEGMENT_BLOCKS` (3) — "he recalled that day" mid-fight is a
sentence, not a flashback.

`_timeline_id()` keys each derived timeline by chapter *and* ordinal, so two
dreams never share one. Sharing would let entities from unrelated dreams be
compared on a coordinate system they never shared.

An unterminated layer runs to end-of-chapter: that is the normal shape for a
dream continuing into the next chapter, and closing it early would strand its
cast on the main timeline.

`find_time_skips()` is separate from segmentation. A skip does not branch the
timeline; it marks a gap of unobserved change, so a character who returns
stronger reads as elapsed time rather than as a contradiction.

### `src/echotales/pipeline/segment/llm_pass.py`
**One call per chapter, and only for chapters the rules found ambiguous.**

`needs_llm_pass()` returns true only when suggestive evidence exists that did
not clear the threshold — a linear chapter gets no call, and a confidently
marked one was already resolved. On the real corpus that gates ~44% of
chapters, ≈2.8 min locally.

`_block_digest()` sends block index plus first/last words per block, **not full
chapter text**: it keeps the prompt inside an 8k context on an 8 GB card and
keeps the model's attention on structure rather than plot.

### `src/echotales/pipeline/segment/runner.py`
Phase 2 orchestration. Rule segments win on overlap with model proposals — the
rules fire on explicit formulae and are higher precision.

Time-skip event ids carry block index *and* ordinal: `Marker.offset` is a
character position within its block, so two skips in different blocks collide
without it (a real `UNIQUE constraint failed` bug).

**Measured:** RI 200 segments / 199 ch (1 dream, 65 time skips); LOTM 217 / 213
(3 dreams, 8 skips). Detection *recall* is unverified — distinguishing a missed
dream from a genuinely rare one needs the gold set.

### `src/echotales/pipeline/mentions/lexicon.py`
Per-novel vocabulary. Different novels use different systems — Sequence vs
Rank, Pathway vs Cultivation Path — so lexicons are per-source, seeded per
genre and **grown while reading** (`learned_names`).

The transferable-title list must ship on day one: it cannot be learned from the
text, because the first holder of a title is textually identical to the second.
Only prior knowledge that a title *is* transferable makes the distinction
available at all.

`is_progressive_rank()` / `strip_rank()` handle the case that is far more
common than true transfer: "Golden Core Elder Wang" → "Nascent Soul Elder Wang"
is one person advancing. Reading it as a transfer splits one character in two.

### `src/echotales/pipeline/mentions/gazetteer.py`
**The compound-interest mechanism.** Aho-Corasick over confirmed aliases,
rebuilt at window boundaries. Aho-Corasick specifically because the alias set
reaches thousands of entries and every chapter is scanned against all of them —
it matches every pattern in one pass regardless of pattern count.

`_fold()` casefolds and strips spacing/punctuation while keeping an **offset
map**, so "FangYuan" matches "Fang Yuan" yet the stored span still points at
the surface form the reader sees. Without the map, normalised matching would
make every offset unusable downstream.

`_is_boundary()` checks the *original* text: folding removes spaces, so "Li"
would otherwise match inside "Lian". `_resolve_overlaps()` keeps the longest
match, so "Sect Master Wang" is not reduced to "Wang".

`add()` refuses `GENERIC_DESCRIPTOR` outright — admitting one here would
reintroduce the largest class of false matches through the cheapest,
highest-trust path in the pipeline.

**Measured hit rate by window** (the compounding curve):
RI 55→62→65→64→63%; LOTM 23→28→28→31→35→33%. LOTM is the cleaner
demonstration; RI plateaus, consistent with a cast introduced early.

### `src/echotales/pipeline/mentions/ner.py`
Layer 1. `QwenNerDetector` is the intended path, not GLiNER — the module
docstring explains why: Qwen2.5 is trained on Chinese web-novel content and
its English translations, so it has priors for the compound epithet-plus-name
forms this corpus uses that a Western-trained zero-shot NER model parses as
plain descriptions and misses entirely.

`detect_with_context` sends the model **overlapping windows covering the
whole chapter** (`NER_WINDOW_CHARS=6_000`, `NER_WINDOW_OVERLAP=600`, built by
`_windows()`, which raises on `overlap >= size`) — one `client.complete` call
per window, same system prompt and working-name-list context each time. Until
2026-09-23 (EVOLUTION 4.76) this sent `text[:6000]` once and stopped, which on
this corpus's median ~11,600-char chapter meant **about half of every novel
was never seen by the model** (RI 51.9% of text reaching NER, re-measured from
the shipped DB). Each window's entities are located with the existing
`_locate(entities, FULL_text, confidence)` against the *whole* chapter, so
there is no offset arithmetic to get wrong; results across windows are unioned
and deduped on `(start, end, text)` by `_outranks()` (higher score wins, a tie
prefers the `character` label). `ner_pass_fingerprint()` hashes the system
prompt, user-prompt template, `DEFAULT_LABELS`, and window geometry so
`chapter_ner.py`'s on-disk cache invalidates itself whenever any of those
change instead of silently serving stale results from the old prompt.

`DEFAULT_LABELS` is `("character", "location", "organization", "item")` — a
character-vs-item confusion (the legendary Gu the plot's rebirths hinge on
was typed as a character because `item` was not an offered label at all)
predates the `item` addition and is a genuine cross-model gold annotation
that could not have come from the pipeline agreeing with itself.

`HeuristicDetector` is the fallback when no LLM client is configured, and is
genuinely useful rather than a placeholder — these translations capitalise
personal names consistently. It **trims** leading stopwords rather than
dropping the span, so "Then Fang Yuan" yields "Fang Yuan". Recall is favoured
over precision: layer 2 supplies precision, and a mention never detected can
never be recovered.

`get_detector()` degrades silently — a missing optional dependency should cost
recall, not stop the run.

### `src/echotales/pipeline/mentions/alias_type.py`
Assigns `AliasType` at detection time, which is what makes the resolver
tractable.

**Precedence is load-bearing.** Deictics are decided *before* the generic
branches, because the two overlap textually and only the determiner separates
them: "this old man" is a character referring to themselves; "the old man" is a
scene-local descriptor — same head noun, opposite handling. Likewise a form
used as direct address is relational even when its head is an ordinary role
noun ("Master, I have returned"). Both were real ordering bugs.

`_EPITHET_MARKERS` separates "the Crimson Emperor" (epithet, a specific holder)
from "the innkeeper" (descriptor, scene-local).

### `src/echotales/pipeline/mentions/parenthetical.py`
The three readings of a parenthesised name, each with a different consequence:
translator gloss (one entity, two surface forms), simultaneous-action shorthand
(two entities — merging them destroys a character), and identity disclosure
(one self, two personas, alias marked `FABRICATED`).

Ordering matters: the gloss check runs first because a romanisation variant is
detectable with no world knowledge, while the other two need to know whether
both names are already established separately.

`_close_keys()` tolerates exactly **one** character of difference — translators
differ by a vowel far more often than two distinct characters collide, but the
tolerance has to stop there or genuinely different names merge.
`_shares_surname()` argues *against* disclosure: a shared leading token means
relatives, not one person behind a disguise. `_trim_leading_stopwords()` keeps
"Then Wu Yi Hai" from being captured as a name.

### `src/echotales/pipeline/mentions/runner.py`
Merges the layers with the **gazetteer winning on overlap** — an exact match on
a confirmed alias is higher-precision evidence than a statistical span, and it
carries a target id the NER span lacks.

`_reference_mode()` maps span type onto physical presence. A name spoken inside
dialogue becomes `DIALOGUE_REFERENCE`, not `PRESENT`: without this a chapter
that merely *names* nine characters produces a panel containing nine, most
absent or dead.

**Measured (deterministic, pre-LLM):** RI 28,646 mentions / 199 ch (611-entry
gazetteer, 75 generics dropped); LOTM 31,775 / 213 ch (789 entries, 523
dropped). ~7–9 s per novel.

**Superseded as the default path by `chapter_ner.py`** (below): when a
`client` is passed, layer 1 becomes a two-step pass instead of pure
capitalisation matching. Measured on RI vol 1 with the LLM path:
1,862 → 82 entities, 47% → 20% singleton rate. `detector_name`,
`llm_calls`, `llm_surfaces`, `llm_rejected` on `MentionReport` distinguish
which path a given run actually took — never assume from the code alone
that a run used the model.

### `src/echotales/pipeline/mentions/chapter_ner.py`
Layer 1's LLM path. **Never asks the model where a mention is** — only which
surface forms in the chapter are names, at chapter granularity (a handful of
overlapping windows via `QwenNerDetector.detect_with_context`, not one call
— see `ner.py`'s `NER_WINDOW_CHARS`) — and the returned vocabulary is matched
over every span with the same Aho-Corasick machinery `gazetteer.py` already
uses. Per-span prompting is 34.5h against this corpus by the measured
1.9s/call budget; per-chapter is ~35 min for 199 chapters, and offsets stay
exact instead of being hallucinated back as character positions by the model.
`CHUNK_CHARS` (12,000, paragraph-aligned) is a separate, coarser chunking
kept to bound any detector that doesn't window internally — since 2026-09-23
it is no longer "characters per model call", because `detect_with_context`
windows whatever it's given at the finer `NER_WINDOW_CHARS` (6,000) itself.

`_KEEP_LABELS` gained `"item"` alongside `ner.py` (EVOLUTION 4.76) —
previously a named object was either dropped or typed as `character` (the
literal mechanism behind an independent annotator's note that the Spring
Autumn Cicada is "an item, not a character").

`NameCache` keys on `f"{model}:{ner_pass_fingerprint()}:{text_digest}"`, not
just the model and text digest — `ner_pass_fingerprint()` hashes the system
prompt, prompt template, label set, and window geometry, so any change to
the pass (like the 2026-09-23 windowing fix itself) invalidates every
existing cache entry once instead of silently serving results computed under
the old, truncated prompt. It flushes on the same `commit_every` cadence as
the store commit — it used to flush only once, at the very end, and an
interrupted 199-chapter run lost the whole run's GPU work with nothing
written yet. `plausible_name()` rejects the concrete failure modes actually
observed from a small local model: whole copied sentences, punctuation-
bearing fragments, wholly lowercase returns (this corpus's translations
capitalise names without exception, so a lowercase return is a paraphrased
description).

### `src/echotales/pipeline/mentions/commonness.py`
Separates a capitalised common noun (a role word, an item name, a
power-scale term) from a personal name using **determiner and plural rate**,
measured from the corpus itself — capitalisation alone cannot, since both
run near 0% lowercase in this content. `CommonnessProfile` retains the
casefolded corpus text so a surface the LLM path proposes *after* the
profile was built can still be measured on demand
(`is_common_noun`/`measure`); without this, an LLM-discovered surface (the
seed list never contained it) silently skipped the filter entirely, which
is how "Grandpa" became an entity before possessive pronouns were added to
`_DETERMINERS`.

The determiner list is not applied uniformly: multi-word surfaces measure
against `_DETERMINERS_MULTIWORD`, which drops `this|that|these|those`.
Translated web fiction idiomatically prefixes a full name with a
demonstrative ("this Wang Er was rather intractable"), which is not a class-
noun signal the way "this elder" is — on RI, 5 of Wang Er's 7 determiner hits
were demonstratives, his rate cleared the 8% threshold, and he was filtered
from all 199 chapters despite 10 real NER tags (EVOLUTION 4.90).



`credit_surfaces()` catches translation-group names specifically: a
character occasionally appears near the word "translator", a translation
group's name essentially always does, so a high co-occurrence rate with
credit vocabulary is the signal, not a fixed name list.

### `src/echotales/pipeline/speakers/attribution.py`
Phase 4, four-tier ladder: explicit → proximal → turn-taking → contextual.

**Tier 1** checks the *following* text before the preceding text. `"…," X said`
is far more common than `X said, "…"` in this prose, and checking the wrong
side first picks up the previous line's speaker.

**Tier 2** takes the **last** name before the line, not the first. This is the
split-sentence case docs/design/plans.md names: in "Wu Liao excused himself, but Wu An
hesitated and said softly:" the speaker is Wu An — proximity is measured
outward from the quote.

**Tier 3** applies only when the recent history holds exactly two distinct
speakers. With three or more the alternation assumption is unfounded, and a
confident wrong answer is worse than deferring.

`_known()` matches on the honorific-stripped comparison key, not string
equality. Exact matching rejected "Wang" against a recorded "Elder Wang" and
cost ~13 points of coverage.

Two outcomes are first-class results, not failures: `JOINT` (forcing one
speaker discards the other) and `UNATTRIBUTED_CHORUS` (attributing a crowd to
whoever spoke last invents attributions that propagate into voice casting).

`detect_pov_holder()` uses inner-monologue proximity rather than first-person
pronoun density — this content is overwhelmingly third-person limited, so the
POV holder is whoever the narration reports thoughts *for*, not whoever says
"I".

### `src/echotales/pipeline/speakers/runner.py`
Windows reach into **adjacent blocks**, with in-block narration placed nearest
the quote (it is stronger evidence). ~15% of speech spans occupy a paragraph of
their own with the attribution in the neighbouring block; a block-local window
made those unattributable no matter how explicit the text was.

The name roster **accumulates across the novel** rather than being rebuilt per
chapter — a character introduced in chapter 5 still speaks in chapter 12
whether or not the detector re-fired on them there.

**Own speech tag beats borrowing** (`_windows`, `attribution.has_own_speech_tag`).
Borrowing the neighbouring block is wrong when the quote already carries its own
tag: on P&P ch1 "Mr. Bennet replied that he had not." in the next paragraph was
read as the tag of four Mrs. Bennet lines (EXPLICIT 0.95, wrong speaker). If the
in-block narration directly before/after the quote holds a speech tag, even a
nameless one ("said his lady to him one day,", "returned she;"), both windows use
in-block text only. "returned she/he" is a separate check, not in `_SPEECH_VERBS`,
because "Li Wei returned home" would make a speaker. Deterministic tiers vs silver
references: LotM 91->100/173, RI 45->48/84, ORV 43/145 unchanged; full reader not
re-scored. The freed lines are UNRESOLVED when the speaker is missing from the cast.

`recent_speakers` resets at chapter boundaries **and scene breaks**, and only
`EXPLICIT`/`JOINT` results seed it: seeding alternation from a guess makes the
next guess worse.

**Measured:** RI 54.0% coverage (904 explicit, 624 proximal, 590 turn-taking,
698 POV, 273 chorus); LOTM 74.1% (2134 / 1180 / 961 / 1709 / 332). Both were
~11–14 points lower before the adjacent-block window and accumulated roster.

**Known gap:** 26–46% remain `UNRESOLVED`, well above the 2–5% deferred slice
docs/design/plans.md anticipates. A large share are pronoun subjects ("he said"), which
Phase 5 local anaphora is expected to recover; tier 4 was deliberately not
over-engineered ahead of that feedback.

`_assign_anonymous_slots()` runs after the ladder, over what it left
`UNRESOLVED`, for `DIALOGUE` spans only. Turn-taking alternation between a
small cap of chapter-scoped slots (`_MAX_ANON_SLOTS = 4`) -- never a `Self`
row, deliberately: downstream synthesis needs two different unattributed
lines to sound different far more often than it needs to know who either
of them is, and minting an entity for a background speaker who may never
be named again clutters the reviewed cast for no benefit. New
`AttributionMethod.ANONYMOUS_SLOT` is excluded from `report.attributed`,
which keeps its original meaning ("linked to a known identity"). Measured
on RI vol 1 (post-LLM-layer-1 numbers, chapter counts differ from the
54.0%/74.1% figures above which predate that change): 2,930 lines given a
distinct anonymous voice out of 5,725 total, coverage unaffected
(48.8%, same value with or without the anonymous-slot pass, confirming it
never leaks into the tracked metric).

### `src/echotales/pipeline/anaphora/local.py`
Phase 5. **Not clustering** (non-negotiable #1) — every link is made by a rule
that can be named, and anything without a nearby antecedent is left alone.

`resolve_pronoun()` considers only mentions *before* the pronoun (cataphora is
rare here and admitting it roughly doubles the candidate set), within 600
characters, and only rigid names. It returns `None` rather than guessing when
nothing agrees — precision over recall (#9) in practice. A *unique* agreeing
antecedent scores higher than the nearest of several.

`infer_gender()` is used only to **reject** incompatible antecedents, never to
assert an attribute: a wrong guess should cost a missed link, not a fabricated
fact about a character. Unknown gender is compatible with everything, or recall
collapses.

`present_cast()` filters on `reference_mode`, so a character merely named in
dialogue is not counted as being in the scene. Also takes an optional
`person_ids` set (built by the caller from `Self.kind`, not from
`Mention.target_kind` — that column is written once at linking time and goes
stale when the resolver's typing pass later reclassifies an entity) to
exclude locations and organisations from a cast that is meant to be people.
`person_ids=None` keeps the old unfiltered behaviour for callers with no
store handy.

`present_cast_ids()` (EVOLUTION 4.80, 2026-09-23) — same co-presence logic as
`present_cast()`, but returns entity ids rather than surface strings,
deliberately placed beside it in the same file rather than in a new module:
co-presence is decided in exactly one place. It exists for the observer axis
and `resolve/detect_observations.py`, which need *who* was in the scene, not
what surface form named them — a scoring feature wants a surface, an
observer is a person.

### `src/echotales/pipeline/anaphora/validate.py`
Where precision comes back. A violating group is **split, not repaired** —
guessing which half was right trades a detectable error for a silent one, and
splitting is done by surface form because that was the grouper's only evidence.

`_segment_for()` compares **block indices**. `Mention.offset` is a character
offset within its block, while segment bounds are block indices; comparing the
two made most mentions match no segment, and the resulting empty timeline split
against `MAIN_TIMELINE` produced **2,007 phantom layer-boundary violations on
RI alone**. `Mention.block_index` was added to fix it, and an unsegmented
mention now defaults to `MAIN_TIMELINE` rather than to a distinct unnamed one.

`check_co_presence()` accepts `concurrent_personas` and suppresses the split
for them. Clones, soul avatars and sustained parallel disguises are *expected*
to co-occur — this suppression is exactly why the penalty is defined between
personas and never between selves.

### `src/echotales/pipeline/anaphora/runner.py`
Also feeds pronoun resolutions **back into Phase 4**. Attribution deliberately
leaves "he said" unresolved rather than guessing; once the pronoun has an
antecedent the line becomes attributable, which is why the phases run in
sequence. The recovered confidence is discounted ×0.8 because it is a two-step
inference (pronoun → antecedent → speaker).

**Measured (after the block-index fix):** RI 9,671 groups, 23,139 pronoun
links, **4** splits; LOTM 12,260 groups, 27,558 links, **13** splits. The split
counts now square with segmentation having found 1 and 3 dream segments.

**Feedback into Phase 4 coverage:** RI 54.0% → **73.4%**; LOTM 74.1% → **82.8%**.

### `src/echotales/pipeline/resolve/` — Phase 6

**`retrieve.py`** — `EntityProfile` accumulates aliases, context terms and
speech partners per entity. `BM25Index` is hand-rolled (one short document per
entity; the tuning that matters is tokenisation, not the ranking function).

`retrieve()` scores the **BM25 shortlist plus the most prominent entities**,
not every profile. Scoring all profiles made it O(groups × entities): 7.5
ms/group at 20 chapters rising to 15.3 at 40, timing out before a full volume.
The prominent-entity tail is retained deliberately — a disguise identity shares
no surface form with its holder and would never reach the BM25 shortlist, so
dropping it would make the flagship case unretrievable. Residual growth remains
(the per-group re-sort); cache the ranking at window boundaries.

**`evidence.py`** — builds the evidence vector. `jaro_winkler` is used over
edit distance because romanised variants of one name agree at the prefix and
drift at the end.

**`score.py`** — **five** scored features, not ten:
`surface_similarity`, `context_embedding_similarity`,
`speech_partner_compatibility`, `temporal_validity`,
`first_attested_soft_prior`.

`prefilter()` handles the three that were removed from scoring:

| Signal | Verdict |
|---|---|
| `co_presence_violation` | BLOCK |
| `temporal_validity == 0` | BLOCK |
| `declaration_match` | FORCE_LINK |
| `gazetteer_exact_match` | FORCE_LINK |

Blockers are evaluated before force-links: a co-present pair that also matches a
declaration is more likely a detector error than a real identity.

**This fixed a live blocker.** As a scored feature at weight 2.5,
`gazetteer_exact_match` drove probability to 0.957 unaided; since every link
grows an entity's alias set, each wrong link made the next easier, and 2,753
groups collapsed to **7 entities** over 40 chapters.

`SURFACE_SIMILARITY_FLOOR = 0.80` — below it, similarity contributes nothing.
Measured Jaro-Winkler between unrelated names in this corpus: Klein/Leonard
0.676, Audrey/Alger 0.630, Dunn/Daly 0.550. `DEFAULT_BIAS = -4.0` (was −2.0,
which left unrelated pairs at p≈0.77).

**Honest characterisation: a hand-tuned rule system with a learned tiebreaker
on five dense features.** Not a learned model. The rare high-weight signals are
rules precisely because they would never accumulate enough gold instances to
fit — calling them "learned" would be unearned.

**`gate.py`** — `ConformalGate` plus `DeferredQueue`. Currently *standard*
conformal; **must become Mondrian/class-conditional keyed on `alias_type`**,
because the compounding gazetteer explicitly violates exchangeability.

**`detectors.py`** — transfer / deception / reveal / death / reputation. Each
maps to a distinct event type. Note what is absent: retraction fires only when
a deception is exposed, and is deliberately not the same operation as closing
an interval.

**`wiki.py`** — entity summaries regenerated at window boundaries. The graph is
the source of truth; the summary is a cache and is never read back in.

**`adjudicate.py`** — deferred cases only, `force_escalate=True`. A returned
`target_id` outside the candidate list is treated as hallucination and
downgraded to DEFER rather than trusted.

**`runner.py`** — processes strictly in discourse order, so an entity profile at
chapter 40 contains only what had been read by chapter 40.

**Measured (LOTM, after the pre-filter fix):**

| Chapters | Time | ms/group | Groups | Entities | linked / new / deferred |
|---|---|---|---|---|---|
| 10 | 5.0 s | 7.3 | 688 | 412 | 274 / 412 / 2 |
| 20 | 10.6 s | 7.6 | 1,394 | 673 | 716 / 673 / 5 |
| 40 | 25.0 s | 9.1 | 2,753 | 980 | 1,766 / 980 / 7 |
| 80 | 63.9 s | 11.7 | 5,458 | 1,495 | 3,955 / 1,495 / 8 |

**Superseded by two later findings, both load-bearing for anyone touching
this package next:**

**The scorer cannot reach LINK at all, structurally, independent of
tuning.** `DEFAULT_BIAS = -4.0` and `gate.FALLBACK_LINK_THRESHOLD = 0.80`
were set independently and are mutually unreachable: a maximal plausible
evidence vector (surface_similarity=1.0, context=0.6,
speech_partner=1.0, temporal=1.0) scores p=0.711 through
`ScoringModel.probability()`. So **every link the system has ever made
came from `prefilter()`**, never from the scorer — which is the real
explanation for the over-splitting the table above shows, not merely
untuned thresholds. Not fixed by hand-rebalancing the bias (that is fitting
to nothing without gold); the real fix is `ConformalGate.calibrate()`
against confirmed examples once enough exist.

**Confirmed on real data, not just the theoretical maximum above (EVOLUTION
4.77/4.78, 2026-09-23).** `resolve/runner.py` also hardcoded
`ResolutionMethod.SCORED` at both `_apply_link` call sites regardless of how
a link was actually decided, so `ResolveReport.by_method` reported ~100%
`SCORED` on every run ever made, by construction — the non-negotiable #8
compounding claim had never been read off a true breakdown. Fixed:
`ConformalGate.decide` now returns a `GateDecision` dataclass (`method`,
`decision`, `candidate`, `rationale`) rather than a 3-tuple, and two new
`ResolutionMethod` members (`NAME_CONTAINMENT`, `RELATIONAL_COPRESENCE`) name
the two force-link paths that previously had no home and would otherwise
have been mis-filed under `SCORED`. Real RI resolve, 1,002 groups -> 82
entities, 880 links: `GAZETTEER_EXACT=870, DECLARATION=5, NAME_CONTAINMENT=2,
RELATIONAL_COPRESENCE=3, SCORED=0` (the residual `SCORED=82` in the raw
counter is exactly the count of newly *created* entities, not links).
Re-scoring the full 10,058-pair evidence cache under every ablation
condition (built the same session, see "Ablations" below) shows the scorer's
actual maximum over real pairs is **0.527**, tighter than the 0.711
theoretical bound above and still nowhere near 0.80 — a scored link is not
merely rare on this corpus, it is arithmetically impossible.
`temporal_validity` also blocks zero of the 2,051 real pre-filter blocks;
every one comes from `co_presence_violation`.

**`name_containment` is now a fourth pre-filter row**, added after the
above was diagnosed: one name is the other with a leading house-prefix
token dropped and a shared tail of >=2 tokens (`normalize.py`). Two
guards, both load-bearing: the >=2-token floor stops a bare shared surname
from merging unrelated people ("Elder Wang"/"Xiao Wang" must not merge on
"Wang" alone), and the short form must be a token-*suffix*, not any
substring, so the house name itself ("Gu Yue", also two tokens) doesn't
match every member of the house it prefixes. `co_presence_violation` is
suppressed when `name_containment` holds -- a chapter introducing "Gu Yue
Mo Bei" and calling him "Mo Bei" three lines later puts both surfaces in
one scene, which the raw co-presence check read as two people standing
together, firing *before* the pre-filter that would have merged them ever
got a chance.

**Measured after the LLM layer-1 change (Section mentions/runner.py above) plus
these fixes, full volumes:** RI 199 ch: 1,862 → **82** entities (47% → 20%
singleton rate). Cross-novel: LOTM 730 → 102, ORV 859 → 63 -- same regime
shift on both, i.e. the fix generalises rather than being overfit to RI's
xianxia house-prefix convention. Two known-open gaps found by that
cross-novel check and deliberately not hand-fixed: LOTM ch1 is a
reincarnation opening and ORV's Korean family-name-first convention. **Both
are now addressed, one fully and one partly:**

**ORV's `Kim Dokja`/`Dokja` (fixed).** `name_containment` takes an optional
`ambiguous_tokens` set — name components attested across two or more
entities, computed per call from the retriever's own profiles
(`GlobalResolver._ambiguous_tokens`). A single shared *suffix* token is
accepted as a dropped given name **unless that token is itself ambiguous**,
which is the lexicon question the >=2-token floor could not express: "Dokja"
identifies one person, "Wang" identifies a family. Passing `None` (the
default) keeps the old strictly-2-token behaviour for every other caller.
Verified by re-resolving `data/scratch/db/llm-orv.db`: both surfaces now share one
`target_id`, 63 -> 54 entities on that subset.

**LOTM's transmigration (partly fixed).**
`resolve/evidence.py::detect_identity_continuity` recognises the shape the
flat lexicon phrases structurally cannot — an *existing* identity acquiring
a new name, with arbitrary words between the cue terms ("memories *began*
flooding him"). It feeds the same `declaration_match` pre-filter and
additionally **suppresses the co-presence blocker**, without which it could
never fire: the two names are necessarily in one paragraph, because that
paragraph is where the acquisition is narrated. Three guards, each added in
response to a measured false positive on real text rather than defensively:
word-boundary name matching, a 150-character proximity budget, and a
memory-ownership veto ("his childhood memories came flooding back" is
recollection, not acquisition). The bare noun "transmigration" is
deliberately **not** a pattern — measured on LOTM, whose premise it is, it
fired on three unrelated pairs and merged a country and a faction into the
protagonist. Across all of LOTM it now fires exactly once, on the ch1
sentence, and zero times on ORV. Links 4 of 9 `Klein Moretti` mentions into
Zhou Mingrui's entity; the bulk `Klein` alias remains separate, being a
Western given-name-*prefix* case the suffix rule does not reach.

### `src/echotales/pipeline/persona/` — Phase 7

Closes the gap where `docs/design/architecture.md Section 4`'s self/persona split had no code on
the persona side at all: nothing constructed a `Persona`, so
`SelfPersonaBinding` was a dead table and voice/image work had nothing to
bind to.

**`split.py`** — body changes: when one continuity of consciousness occupies
a second body, and from which position. This is what makes
`docs/design/architecture.md Section 4`'s reincarnation row real rather than aspirational.
`BodyChange.confirmed_at` (EVOLUTION 4.104) is the first chapter whose text
satisfies `find_change_candidates`'s life-after rule; with
`persona.prefix_causal` (default on), `write_epochs` stamps the new body as
learned there and writes the old body as an open row plus a closed row (see
`core/state.py::current_bindings`). `is_split` counts distinct personas, since
one body can now have two binding rows.

**`build.py::_gather_evidence` and the speaker join** (EVOLUTION 4.105).
`Span.speaker_self_id` holds the attributed surface, never an entity id, so
the old `span.speaker_self_id == target_id` test matched nothing and every
persona was profiled from 0 spoken lines (register and extraversion never saw
dialogue). It now also accepts `split.py::_is_speaker(span, _speaker_keys(...))`,
the join voice casting already used, restricted to surfaces mentioned up to
the last sampled chapter. `_speaker_keys(upto=)` and
`voice/runner.py::speaker_index(upto=)` take the same cut so a prefix-causal
caller cannot learn what a surface names from a later chapter. Effect:
extraversion only; it divides by the whole-volume mention count, so it is a
whole-volume input that the unrepaired build leaks (`big_five` 112/289) and the
prefix-causal build does not.

**`genre.py`** (EVOLUTION 4.105) — the style vocabulary image generation uses
when a novel has no hand-tuned entry. Before it, every `attire.py` lookup fell
back to Reverend Insanity's xianxia value, so ORV was drawn with
"hands concealed in long draping sleeves" in modern Seoul and every new
project looked like a Chinese cultivation novel. A `GenreProfile` carries the
whole vocabulary for one genre (style anchor, manga base, reference anchor and
style, hands clause, world setting and context, novel style, culture negative,
mismatch props, scene locales, appearance defaults, detection lexicon); seven
exist (xianxia, victorian_gothic, modern_apocalypse, contemporary,
western_fantasy, science_fiction, generic). The xianxia and Victorian profiles
take RI's and LotM's entries verbatim, so neither novel's prompts changed;
facts true of one book only (RI's Gu, LotM's Beyonder potions) stay in that
novel's `attire.py` entries. `NOVEL_GENRE` pins the three research novels.
`detect_genre` is deterministic and local, with no model: first 20 chapters,
whole-word lexicon (plural allowed, trailing `*` for a stem; prefix matching
for every entry once scored "carriage" and "card" as `car` and put LotM in
contemporary fiction), at least 6 hits per 10k words and a 1.3x lead over the
runner-up, else `generic`. `detect_genre_cached` exists because the project
list polls it. `use_store_genre(store, novel_id)` registers the stored or
detected genre for the process, called by `render_panels` and
`reference_gen.generate_references`, because every `attire.py` lookup takes
only a `novel_id`. `profile("")` stays xianxia. It is a heuristic, and no real
image has been generated from the new profiles (HANDOFF Open defects 15, 16).
The module docstring mentions an `echotales genre` command that does not exist.

**`refimg_search.py`** — automated candidate search & domain quality scoring. `evaluate_candidate_quality()` scores candidate hits against character/novel title token alignment and filters aggregator spam domains (`wallpapercave.com` etc.), preventing mislabeled wallpaper candidates without human intervention.

- **Cues were grepped out of the corpus, not imagined.** RI ch1's "I have
  been reborn, going back to the time of 500 years ago" and LOTM ch1's
  "memories began flooding him" are both in the pattern tables verbatim.
  Section 4.24's combat vocabulary scored literally zero on real chapters for the
  opposite reason, and that lesson drove this.
- **Evidence is narration near the character *or* their own first-person
  line.** Both worked examples needed both halves: the cue blocks contain
  only the pronoun "his" (an unresolved pronoun is not a mention, so a
  same-block presence rule finds neither — Section 10 item 11d again), and the
  clearest statement in each chapter is the character saying it about
  himself. A `speaker_self_id`↔entity join on `comparison_key` is required
  for that, the same Section 4.21 defect voice casting hit.
- **Three guards, each added because the corpus broke the version without
  it.** A passage naming a *different* character is about them (RI ch109's
  "Fang Yuan's rebirth changed his situation" was minting bodies for every
  bystander — 4,833 rejections on RI alone). A cue of a kind already
  accepted is an *echo*, at any distance (Fang Yuan refers back to his
  rebirth in ch2, 19, 71, 105, 135, 145, 187, 198 — a distance window alone
  gave him eight bodies). And alternatives within a chapter are tried in
  order, because keeping only the earliest cue let a veto on the weak one
  throw away the strong one.
- **`Task.PERSONA_SPLIT` vetoes**, one narrow call per candidate — "is this
  the moment, or a reference back to it". Rare enough to be free: 8 calls
  for RI vol 1. Its prompt carries the cue block *and its neighbours*,
  since the matched sentence alone ("In short, it is the ability to be
  reborn") is not judgeable.
- **`persona_at(store, self_id, position)`** is the render-time half and the
  accessor every consumer now uses. Total by construction: a graph with no
  bindings (every database built before this module) returns `:body1`, so
  nothing breaks, it simply does not benefit.

Measured, all three novels, local ollama, free: RI **1 change — Fang Yuan,
chapter 1, rebirth**, which is the correct answer; LOTM 0 (blocked upstream —
resolve still splits Zhou Mingrui from Klein, so there is no one self to
carry two bodies); ORV 1 false positive (Bihyung, from a passage discussing
reincarnation in the abstract). Costs ~0 wall clock on top of Phase 7:
182.7s for the full RI persona stage against Section 4.22's 191.1s.

**`canon.py::CANON_BY_BODY`** — per-body appearance overrides, layered on the
character's entry. Extraction cannot describe a body the prose never
describes, and RI narrates Fang Yuan's death scene and almost nothing after
it, so what the fifteen-year-old looks like is written down by a reader. This
is what makes the split *visible*: the same character at ch1 and ch20 now
renders "gaunt with age and injury" versus "slim adolescent build, not yet
grown", from one query differing only in position.

**`build.py`** — `build_personas()` mints one persona per *body epoch* of
each *character* entity (`kind.is_person`, so Section 10 item 5's typing excludes
places and factions), binds each over its interval, and writes the trait
profile as `Attribute` rows under `TargetKind.PERSONA` — where
`models.Attribute`'s own docstring says appearance/age/voice belong, so
`get_panel_cast` and voice casting read them through the existing accessor.
Also computes prominence from final mention counts. Traits are written to
*every* epoch (demographics and personality belong to the consciousness, not
the body it wears); appearance is the opposite and is filed against the body
attested at each fact's own chapter, which is the whole point of the split.
Bindings are cleared before rewriting — `add_self_persona_binding` is a plain
INSERT because one self legitimately has several, so re-running would
otherwise bind each body twice (`Store.clear_self_persona_bindings`).
`load_trait_profiles()`
rebuilds profiles from those attributes so casting can run as a separate
stage against an already-built graph.

**`traits.py`** — the vocabulary voice and image generation share. Age band,
gender, register, Big Five; `archetype` is `gender:age:register` per `4b`
(Big Five picks a voice *within* a bucket and shapes delivery, it does not
partition). Big Five defaults are **0.5, not 0.0** — an uninformative
profile must sit at the neutral centre, not read as maximally introverted.

The deterministic path is a first-class mode, not a degradation, and
`gender_from_pronouns` is what makes it usable: honorifics alone left **91%
of RI vol 1's cast gender-unknown**, and counting third-person pronouns in
narration around each character's mentions cut that to 49%. **Pronouns
outrank honorifics for gender specifically** — "Lord Yao Ji" is a female Gu
Immortal, and translated xianxia uses "Lord"/"Master" for both genders — but
honorifics keep priority for *age*, where "Granny" is exact and has no
pronoun equivalent. The ratio carries a 6-observation floor and a 70%
majority because those passages are narration *neighbourhoods* containing
other characters' pronouns too.

**`extract.py`** — `Task.CHARACTER_PROFILE`, one call per entity above a
mention floor, never per mention (~80 calls for a 199-chapter novel). Takes
the deterministic profile as its base so any field the model declines or
fluffs keeps a grounded value; off-vocabulary answers are discarded exactly
as `speakers/contextual.py` discards an off-roster speaker.

**`attire.py` / `runner.py`** — the 4-tier visual fallback (explicit →
faction → regional → novel style) and `get_panel_cast`. Faction/regional
tables are static per-novel dicts because `TargetKind` has no member a
faction could attach an `Attribute` to. **Per-novel lookups
(`style_anchor`, `manga_base`, `reference_anchor/style`,
`hands_default_clause`, `world_setting`, `world_context`, `scene_locale`,
`resolve_attire`'s novel style, `resolve_appearance`) now fall back to the
novel's `genre.py` profile instead of RI's value** (EVOLUTION 4.105); a
per-novel table entry still wins. `resolve_appearance` gives a named
non-East-Asian genre no hair/eye default rather than the East Asian fallback.

`get_panel_cast` takes an optional `block_window` (defaulting to just
`block_index`), which scopes "who is present" to that range rather than to
the whole enclosing `NarrativeSegment`. A segment marks story-time
continuity (a dream, a flashback) and a chapter with none of those is
correctly one segment covering every block, so reading segment-wide
presence as "the scene" gave every panel in a chapter the same cast.
Callers pass a beat's own block range, matching the window
`render/panels.py::present_beat_entities` already used for appearance and
reference conditioning. Also filters non-person entities via `store` when
given (see `anaphora/local.py::present_cast` above).

### `src/echotales/pipeline/voice/` — Phase 8

**`bank.py`** — CSTR VCTK 0.92 (110 speakers, CC BY 4.0). Parses
`speaker-info.txt` for stated age/gender/accent, so buckets rest on recorded
facts rather than a classifier's guess. Picks a reference clip per speaker,
preferring `mic1` (head-mounted) over `mic2` (distant, more room tone —
which a 5-second cloning window would bake into every line the character
ever speaks) and skipping the opening utterances, which are the same
elicitation paragraph for every speaker and often start with a breath.
`nearest_bucket` relaxes **age before gender**. `pick_mob_voice` takes an
explicit `Random` so re-rendering a chapter cannot silently recast extras.

**`load_ears` (EVOLUTION 4.85, `--bank-kind ears`)** — EARS (Interspeech
2024): 107 studio speakers at 48 kHz, 22 emotions and 7 reading styles,
where VCTK is read speech with no emotion at all and CREMA-D has six
emotions but no whisper. **Licence: CC BY-NC 4.0 — research only, not a
commercial release.** `_EARS_STYLES` maps `whisper`/`loud` onto real
`rainbow_01_whisper`/`rainbow_01_loud` recordings; `delivery.py`'s HUSHED
polarity now requests `"whisper"` by name instead of the `fear` stand-in it
used before this bank existed. `BankVoice.clip_for` walks a fallback chain
(`_EMOTION_FALLBACK`: `whisper`→`fear`, `loud`→`angry`, `sad`→`neutral`)
before the neutral clip, so a request a bank can't satisfy degrades to the
closest recording it has rather than silently going flat — this is what
lets VCTK/CREMA-D keep producing exactly what they did before whisper
existed, for the same request, while EARS answers it directly. Speakers
with an undisclosed gender or age band are skipped, same discipline as
`load_cremad`.

**`casting.py`** — within-bucket graph colouring per `docs/design/architecture.md Section 8b`,
principals first. Collisions are recorded in the report, not avoided at all
costs, because Section 8b explicitly declines to claim global collision-freedom.

**`delivery.py`** — context → Chatterbox `exaggeration`/`cfg_weight`, moved
together in opposite directions (raising intensity speeds speech; lowering
guidance is the documented compensation). **Non-negotiable #10 is enforced
here**: a `FLAT` marker overrides scene sentiment *and* the speaker's Big
Five baseline. `pace_text` inserts pauses as punctuation only, and only for
em-dash interruptions and long narration runs. As of the EARS bank
(EVOLUTION 4.85), `DeliveryPolarity.HUSHED` requests the emotion clip
`"whisper"` by name rather than the `fear` stand-in every earlier bank was
limited to — `bank.py::BankVoice.clip_for`'s fallback chain means a bank
without a whisper recording still gets `fear`, so this changed nothing for
VCTK/CREMA-D output, only for EARS.

**`engine.py`** — `TTSEngine` protocol, `StubEngine`, `ChatterboxEngine`;
same shape as `llm/` for the same reason. Chatterbox over XTTS-v2 (MIT vs
non-commercial, and it has an emotion dial). The stub writes **real** silent
WAVs of realistic duration so downstream code that opens and measures them
is genuinely exercised. An unknown engine name raises rather than falling
back — a run that quietly produced silence would look successful until
played.

**`runner.py`** — `render_novel()`. Three speaker categories get three
treatments: resolved characters get their cast voice, anonymous slots get a
gender-matched bank voice stable per run, everything else gets the narrator. The narrator is picked first and excluded from character casting (`cast_voices(exclude=)`, 4.134). `ChatterboxEngine` strips wrapping quotes and speaks 300-char sentence chunks joined by 0.25 s silence (`delivery.py::split_for_tts`). An EARS bank with `--m4b` needs `--allow-noncommercial` (`bank.py::noncommercial_refusal`).
Unresolved *dialogue* is counted separately so the number is visible rather
than hidden inside plausible-sounding audio. `speaker_index()` exists
because **`Span.speaker_self_id` does not hold a `Self` id despite the
name** — the attribution ladder writes a surface form there ("Fang Yuan",
and possessives) and resolution never revisits it; the join is on
`comparison_key`.

### `src/echotales/pipeline/resolve/appearance_extract.py` — Phase 7b

What a character physically looks like, which nothing extracted before
(HANDOFF Section 4.24). One `Task.APPEARANCE_EXTRACTION` call per prominent entity
over narration where that entity is `ReferenceMode.PRESENT` — a character
described in someone else's dialogue is not being *looked at*, and scraping
those passages is how a disguise or a rumour gets baked into a reference
sheet.

Written as `INFERRED`/`INFERENCE` `Attribute` rows under
`TargetKind.PERSONA`, **accumulated rather than overwritten**: a novel
describes a character across scattered sentences over dozens of chapters, so
re-running on a wider range adds attestations instead of replacing them.

Two details that came from real data, not design: prominence is **derived
from mention count** rather than read off `Self.prominence` (stale
`INCIDENTAL` for the entire cast in every existing DB — see Section 4.24), and
passages naming the entity are preferred over the rest of their block, with
the prompt explicitly disclaiming bystanders, because an unranked sample
attributed a neighbour's build to Fang Yuan.

### `src/echotales/pipeline/persona/prompt.py`

`build_image_prompt()` and the CLIP token budget every panel prompt has to
fit. **Measured against the last real chapter run: every panel exceeded
CLIP's 77-token limit** (median 154), and Stable Diffusion truncates
silently — so half of every prompt never reached the model, and because
the prompt was written scenery-first, the discarded half was routinely the
character, the framing and the style.

`fit_to_budget()` assembles a prompt as a *priority ranking* rather than a
fixed template: headcount tag, a short style anchor, hand-authored
`directive` staging (`render/beat_canon.py`), the subject's condensed
appearance, framing, the beat's own narration, locale, then the novel's
generic scenery vocabulary last, since that is true of every chapter and
individuates nothing. Parts that do not fit are dropped whole, never cut
mid-phrase — a truncated clause still spends tokens steering toward
whatever the fragment resembles. `negative_for()` budgets the negative
prompt the same way, most-discriminating clause first (a close-up needs a
different negative than a scene shot, and that per-framing clause was the
one silently getting cut).

`negative_for(style, novel_id=None)` and `genre_mismatch_negative` take the
culture clause (`_NEGATIVE_CULTURE`, "modern clothing, school uniform") and the
mismatch props from the novel's genre profile when `novel_id` is given
(EVOLUTION 4.105): forbidding modern clothing is right for a cultivation novel
and exactly wrong for ORV. Without `novel_id` the xianxia clause is kept, which
is what every caller got before.

`condense_clause()` trims a character's full appearance clause to what
identifies them, ranked by feature (hair, eyes, build) rather than by
position in the clause — a positional cut kept "tall and lean" and dropped
"waist-length midnight black hair," losing the one feature that makes a
xianxia character recognisable in silhouette.

### `src/echotales/pipeline/persona/reference_gen.py`

One cached reference sheet per prominent character — the anchor that makes
"the same character across panels" mean anything. Prompt is built from the
stored appearance rows (not re-read from prose), tiered by prominence
(principal → full sheet, recurring → short prompt, incidental → none), and
regeneration is gated on a **digest of the appearance data** so a re-run
only redraws a character whose description actually changed.

`reference_negative(novel_id=None)` (cached per novel) swaps its culture part
for the genre profile's, for the same reason as `negative_for`; it forbade
modern clothing for every novel, ORV's modern cast included. `generate_references`
calls `genre.use_store_genre` first. (Earlier it became a function rather than a
constant so importing `persona` stops loading the CLIP tokenizer, EVOLUTION 4.104.)

Reuses `render/panels.py`'s `PanelImageEngine` protocol rather than adding a
parallel backend abstraction: a reference sheet is one more text-to-image
call, and two abstractions would mean wiring every new checkpoint twice.

### `src/echotales/pipeline/persona/refimg_search.py` + `refimg.py`

A human-review queue for character reference images, kept deliberately
separate from `reference_gen.py`'s generated sheets and from anything that
touches generation. `refimg_search.py` finds candidates
(`DuckDuckGoImageBackend`, no API key, behind a `SearchBackend` Protocol —
same injection pattern as `wiki_canon.py`'s `fetch`) and never writes to
the store; `refimg.py` orchestrates search-and-persist, listing, and
selection (`eligible_characters()` reuses `appearance_extract`'s
PRINCIPAL/RECURRING filter, same as `reference_gen.py`).

`selected=1` is set in exactly one place, `Store.select_ref_image_candidate`
(explicit CLI call only, never by search) — this is the whole point of the
design. Section 4.47 removed IP-Adapter conditioning entirely because an
automatically-picked single reference image bled colour across characters;
this module intentionally stops short of picking anything, so a later
"condition on the selected reference" step starts from a human-reviewed
choice rather than repeating that failure mode. See EVOLUTION 4.53 for the
real-search verification and a known limitation: generic/mislabeled images
(wallpaper aggregator pages, fanfiction covers) genuinely reach the
top-5 candidate list, so a reviewer has to look, not just take result #1.

### `src/echotales/pipeline/world/` — structured world knowledge

The package that stops locations and factions being names with nothing
attached (HANDOFF Section 4.26). On the real RI database, 10 locations and 35
organisations were resolved and entirely undescribed before this existed.

**`schema.py`** — a *closed* fact vocabulary per `TargetKind`: places get
terrain/architecture/atmosphere, factions get colours/territory/hierarchy,
items get powers/owner, people get rank/faction/status/abilities. Closed
because open-ended extraction yields prose that cannot be queried, compared
or rendered into a prompt. Appearance is deliberately absent — that belongs
to the PERSONA via `appearance_extract`, per Section 4's self/persona split.

**`extract.py`** — one call per entity, importing `appearance_extract`'s
retrieval, grounding and dating discipline rather than copying it. Evidence
differs by kind on one axis: people need `ReferenceMode.PRESENT` (someone
discussed in absentia is gossip), places do not.

**`context.py`** — `story_context()`, the retrieval half. Everything
relevant at a position as a compact LLM brief, **filtered by what is known
at that position**, so a chapter-90 fact cannot appear in a chapter-12
brief. Verified end to end: Fang Yuan has no rank at ch1 and
`Rank one initial stage` at ch20, attested ch15. `render/direction.py`
consumes it.

### `src/echotales/pipeline/render/` — Phase 9

Panel images, a reused motion-clip library, and `ffmpeg` video assembly,
timed to Phase 8's already-rendered voice track. Detail and status in
HANDOFF Section 4.23 and the design rationale in `docs/design/architecture.md Section 8c`; this entry
is the file-by-file map.

**`_png.py`** — a raw `zlib`/`struct` PNG writer, no Pillow. Shared by the
two stub image engines below so neither needs the `render` extras installed.

**`runpod.py`** (EVOLUTION 4.106) — `RunPodImageEngine`, a serverless image
engine behind `get_engine("runpod")`: submits `/v2/<endpoint>/run`, polls
`/status/<id>`, decodes one of several base64 response shapes. The worker
contract is in its docstring. Tested only against `httpx.MockTransport`; no
RunPod endpoint exists or was called.

**`panels.py`** — `render_panels()`: one cached image per beat (see
`beats.py`), prompted via `persona/prompt.py::build_image_prompt` against
`persona/runner.py::get_panel_cast`, block-scoped via `block_window`.
`character_looks()` splits a character's appearance into two independent
prompt parts, not one: an identity clause (hair/eyes/build, never
overridden) and a separate condition clause (attire, or a transient
physical state — torn robes, blood — when the beat's own narration states
one via `apply_transient_overrides()`), so `render/direction.py`'s
`fit_to_budget` can drop the condition under token pressure without also
losing identity. Fixed after canon attire was found silently overriding a
beat's stated physical state (HANDOFF Section 4.51); that section also has
the caveat this rationale doesn't resolve on its own — the condition
clause is still frequently the one dropped, and even when it survives the
checkpoint doesn't reliably render it.

Two caches, not one: `image_path.exists()` skips across runs, and a
`generated_by_digest` dict (keyed on the exact prompt string's SHA-256)
skips *within* one run — two blocks whose final prompt is byte-identical
(same cast, environment, framing, truncated beat) produce a byte-identical
image under one fixed seed, so the second is copied from the first rather
than re-run through the model. `PanelImageEngine` protocol,
`StubImageEngine` (real dependency-free PNG), `SDXLEngine` and
`MangaDiffusersEngine` (lazy-loaded `torch`/`diffusers`, same discipline as
`voice/engine.py::ChatterboxEngine`).

`MangaDiffusersEngine` (`--image-engine manga`) is the one that produces the
intended look: `xiaolxl/GuoFeng3` (**the checkpoint carries the style** —
one returning photorealism, or generic anime, is the wrong checkpoint, not
a prompting problem) plus IP-Adapter conditioning at 0.65 on each present
character's reference sheet, capped at two references since the adapter
blends what it is given. A missing sheet degrades to prompt-only *and logs
it*, because silently losing conditioning looks identical to having it.
Colour restraint (`render/palette.py`: colour / ink / accent) is a
post-process, not a prompt request — a checkpoint asked in words for a
discipline it does not have produces the same picture with the words
ignored.

`beat_text()` draws the composition cue from the block's **narration**, not
its raw text: a dialogue block's text is the spoken line, which the audio
already carries and which describes nothing visible.

**`beat_canon.py`** — hand-authored staging for the handful of panels no
amount of extraction reaches, keyed to exact `(novel, chapter, block
range)` entries. The same argument `persona/canon.py` makes about a
character's appearance, one level up: some panels are not "whatever this
block's prose says," they are a specific staging a reader holds in their
head and the prose alone never states. Deliberately non-generic — an entry
covers one exact block range in one novel, never a pattern, so an unseeded
block gets nothing rather than a wrong generic guess. Feeds
`build_image_prompt`'s `directive` parameter, which has its own priority
slot (ahead of both the beat text and the character's generic appearance
clause — both were tried first and lost the token-budget fight, since
each is shorter and a greedy fit tries the shortest-to-fewest-tokens
candidates as they come) and its own truncation budget, sized for
hand-written density rather than noisy scraped prose.

**`motion.py`** — the reused clip library (`docs/design/architecture.md Section 8c`).
`GENERIC_TAGS` is a fixed, short vocabulary; `match_tag()` matches a block's
text against it (keyword vocabulary first, `spans/delivery.py`'s
`DeliveryPolarity` as a lower-precision fallback) rather than defining a
second emotion vocabulary. `build_motion_library()` generates each tag **at
most once**, caching by tag under `data/motion/<novel>/<tag>/`. Clips are
PNG frame sequences, not an encoded video — `ffmpeg`'s `image2` demuxer
reads a frame directory directly, so no video-writing dependency is needed
even for the real `SVDEngine`.

**`director.py`** — `build_shot_plan()`: one `ShotPlan` per block that has
both a rendered panel and audible spans. Pan direction (`zoom_in` on
dialogue, lateral `pan_left`/`pan_right` on pure description, `zoom_out`
otherwise) is flagged in its own docstring as a first-guess rule, not
validated against a real chapter.

Motion clips are placed by **competition, not cadence**: `score_blocks()`
ranks every block in the chapter and `select_clip_blocks()` takes the best
two, never adjacent, or **zero** if nothing clears `MIN_IMPACT_SCORE`. The
score mixes content (combat stems +3, revelation +2) with pacing (+2 for
narration past 6s — the signal that matters most, since a panel held for
eight seconds goes stale however good it is). The combat vocabulary is
corpus-derived: the first, intuition-written list matched **zero** blocks
across RI ch1/8/20 and silently reduced the score to a cast-change
detector (HANDOFF Section 4.24).

**`timeline.py`** — `build_timeline()`: reads each voice line's real WAV
duration (stdlib `wave`) and sums same-block lines into that block's
on-screen time, locking image duration to speech rather than estimating it.
A block with audio but no `ShotPlan` carries the previous shot forward
(`carried_over=True`) rather than leaving a silent gap in the picture —
same "make the gap visible" instinct as `AttributionMethod.ANONYMOUS_SLOT`.

**`compose.py`** — `ComposeEngine` protocol. `concatenate_audio()` joins
WAVs at the sample level via stdlib `wave`, raising on a format mismatch
rather than resampling silently. `StubComposeEngine` does that real
concatenation plus writes a JSON shot manifest, needing no `ffmpeg`.
`StubComposeEngine.speed` (a dataclass field mirroring
`FfmpegComposeEngine.speed`, deliberately inert on the stub path) was
missing entirely until EVOLUTION 4.85: `cmd_render` always passes
`speed=args.speed` to whichever engine `--compose-engine` selected, so the
no-GPU/CI compose path had raised `TypeError: unexpected keyword argument
'speed'` since `speed` was added to the real engine — found and fixed in
the same session as the observer-conditioning and scorer-diagnosis work.
`FfmpegComposeEngine` renders each shot to its own segment (`zoompan` for a
still, a trimmed/looped frame sequence for a clip) at a **portrait 1080x1920
frame** (phone-native; the panel itself is generated 2:3 rather than 9:16,
slightly wider than the output frame, which is what gives a horizontal pan
somewhere to travel), concatenates via the concat demuxer, and muxes against
the real concatenated audio — **verified against a real `ffmpeg` encode** in
`test_render_compose.py`, not just unit logic.

Captions (`captions.py::write_ass`) burn in during the same mux pass rather
than a second encode: one line of the novel's own spoken prose held on
screen, timed off the same WAV durations the picture is timed off, styled
distinctly for dialogue vs narration. `speed` (default 1.25x via CLI) scales
picture and audio together *after* captions are burned, so sync holds at
any speed — `setpts` retimes already-drawn frames rather than re-rendering
them, so a caption shown for framerange N stays attached to the same audio
words once both streams are scaled by the same factor.

**`runner.py`** — `render_videos()`, the orchestrator. Reads the panel and
voice manifests already on disk rather than regenerating either (both are
expensive; this stage only arranges already-paid-for assets). A chapter
with panels but no voice manifest yet is skipped and counted, not an error.

Wired into the CLI as `echotales render`, three independently-skippable
sub-stages mirroring `panels.py`'s own on-disk caching.

### `src/echotales/pipeline/eval/`

**`gold.py`** — `GoldMention`/`GoldSet`, the annotation schema. Every record
carries `Provenance` (`MODEL` vs `HUMAN`) and a `confirmed: bool` — a
model-drafted annotation is a draft, never gold, until a person confirms
it. `GoldSet.confirmed_only` is the only subset any recall/accuracy number
may legitimately be computed from; nothing in this codebase should read a
`provenance=MODEL, confirmed=False` record as ground truth.
`MentionKind.NOT_AN_ENTITY` is a first-class kind, not an absence — a
detector's false positive (a role noun, an item, a translation credit) is
itself something gold needs to be able to say, or precision has no way to
be measured at the entity-existence level, only at the coreference level.
**As of 2026-09-23 (EVOLUTION 4.74)** this schema is enforced, not just
documented: `CIRCULAR_DRAFTERS` (currently `{"gold-auto-builder"}`) names
drafters whose output is read from the pipeline's own tables, and
`__post_init__` raises `CircularGoldError` if such a record is ever marked
confirmed, at any review depth — the failure mode this closes is a real
one, not hypothetical (`reverend-insanity-c1-c50.jsonl`, 6,952 records,
was exactly this, quarantined at `data/gold/_unusable/`). `confirmed=True`
now also requires a non-empty `confirmed_by` (`UnattributedConfirmationError`
otherwise), and a `ReviewDepth{NONE, BULK, PER_RECORD}` enum replaces the
boolean's inability to distinguish a per-record human pass from a bulk
glance-over. `GoldSet.circular` and `coverage()` surface the circular/
review-depth breakdown wherever coverage is printed. **Current corpus
state: zero confirmed records exist anywhere** — every shipped file is
`confirmed=False` (draft, either derived from pipeline output or, for two
small RI files, independent of it but still unreviewed).

**`GoldMention.key`, changed 2026-09-24 (EVOLUTION 4.84).** Was `(novel_id,
chapter, offset)` — position alone, deliberately, since two occurrences of
one name can denote two different people. That was also its bug: two listed
surfaces where one is a word-boundary prefix of the other (e.g. `"Klein"` /
`"Klein Moretti"`, `"Gu Yue"` / `"Gu Yue Chen Bo"`) both start at the same
offset, so under the old key one silently overwrote the other on load,
destroying 55 of `reverend-insanity-c1-c5.toml`'s 343 records (16%) — a
different, independent defect from the one `_prefix_collisions` (EVOLUTION
4.83) was written to catch, though it surfaces the same collisions. The key
now carries the normalised surface as well as the offset, so a prefix and
the longer surface it prefixes coexist as distinct records instead of one
clobbering the other; both RI TOMLs expand to their full record count again.
Prefix collisions are still flagged (they remain evidence the annotation
disagrees with itself about where an entity's mention boundary is), but as
an advisory count, not a fatal overwrite.

**`retriever_eval.py`** — recall@k, the docs/design/plans.md Section 8.2 gate: recall@10 on
`TRANSFERABLE_TITLE` below 80% means candidate retrieval is the research
problem and scorer tuning is premature. `SELF_RETRIEVAL` mode needs no
annotations and is a smoke test only (proves there's no indexing/
tokenisation bug); `GOLD` mode is the real measurement and needs
`GoldSet.confirmed_only` data that does not exist yet at any scale.

**Measured for the first time 2026-09-24 (EVOLUTION 4.84)**, against
`hardcases.jsonl` silver (draft, not confirmed — see the corpus-state note
above; this is a first measurement, not a passed gate): overall recall@10
77.8%; `RIGID_NAME` 83.9%; `TRANSFERABLE_TITLE` **77.8%, below the 80%
gate**; `RELATIONAL_DEICTIC` 25.0%. This overturns EVOLUTION 4.69's claim
that the `TRANSFERABLE_TITLE` gate "cannot produce a number on this novel no
matter how much more gets annotated" — it can, from hand-drafted gold; what
had actually blocked it was that `cmd_eval` had no `--gold` flag and the
gold file was gitignored, not a structural property of the novel. `eval
--gold <file>` (new 2026-09-24) is the flag that was missing. *(Superseded 2026-09-25: 88.9% with production-exact retriever context, gate passes by one case at n=9 -- EVOLUTION 4.86.)*

**`coref_score.py`, `draft.py`** — coreference scoring and gold-drafting
support. `data/gold/reverend-insanity-c1-c5.toml` is the first draft this
produced: 26 identities over RI ch1-5, model-drafted (an LLM reading the
source text directly, deliberately *not* reading the pipeline's own output
first, to avoid grading the system against its own guess) and explicitly
not gold until a person reviews it and flips `confirmed`.

**Built 2026-09-23:** MUC, B³ and CEAF-e under their textbook definitions,
plus the CoNLL F1 average (`coref_score.py::muc`/`b_cubed`/`ceafe`/
`conll_f1`, reported by `cmd_eval` beside the existing `score_b3`). These are
pure partition math with no `Store` dependency — `score_b3` went four months
untested because exercising it meant building a novel first, and a scoring bug
does not announce itself. `test_coref_metrics.py` works each expected value out
by hand from the metric's definition rather than capturing it from a run.

Two deliberate differences from `score_b3`, which stays as it is: the standard
metrics treat an unlinked mention as a singleton (what every published scorer
does, and what makes a number comparable to BookNLP/LitBank/LINK-KG), whereas
`score_b3` penalises it in the recall denominator to reflect the resolver's
real behaviour under non-negotiable #9. CEAF-e's assignment step is a
hand-written Jonker-Volgenant rather than `scipy.optimize.linear_sum_assignment`,
because scipy arrives only via the optional `ml`/`render` extras and a metric
whose value depends on which extras are installed is not a metric; it is
cross-checked against scipy on random matrices in the test suite.

**Baseline A ran for the first time 2026-09-24 (EVOLUTION 4.84)**, against
silver (unconfirmed, per the caveat above): 1 call, 24,302 prompt tokens,
146s, and it found 10 mentions where silver gold has 356 (ch1-10) and
EchoTales itself finds 359 — recall 0.2%. The failure mode is the model's
output budget, not comprehension: a single whole-context call cannot emit
hundreds of mentions in one completion, which is itself evidence for this
project's per-chapter/per-window LLM-call design (Section 7 of
`docs/design/architecture.md`) rather than a single-shot extraction call.

**`baseline_b.py`, added 2026-09-24 (EVOLUTION 4.84); DELETED 2026-10-24 (unwired, EVOLUTION 4.125)** — Baseline B, the
dual-LLM memorisation architecture COLING 2025 (LlmLink) and LINK-KG both
build on: one LLM pass builds a running character memory/summary, a second
pass resolves each mention against it. Existed only as a documented gap
before this; `cmd_eval`'s API is `Store.add_mentions` (batched), which an
earlier, uncommitted draft of this file got wrong by calling the
unbatched, nonexistent `add_mention` (fixed same session, see commit
`e9dcdc2`). As with Baseline A, there is still no confirmed gold to compute
a reportable accuracy number against (EVOLUTION 4.74) — this closes the
"not built" gap, not the "no gold" one.

**`validate_gold.py`, added 2026-09-24 (EVOLUTION 4.84)** — automated gold-file
health checks, run via `eval --validate-gold`. `_surface_triviality` fails
any file where grouping mentions by their literal surface string alone
recovers ≥99% of the silver clustering — the check that caught
`reverend-insanity.jsonl`'s silver subset (1,816 mentions, 23 distinct
surfaces, 100% recoverable this way) and `reverend-insanity-c1-c5.jsonl`
(308 scorable, 34 surfaces, also 100%); see README.md's "Known limitations".
The threshold is deliberately not 100%: a file that happens to land at 98%
by chance on a small sample is still not exercising coreference, so the gate
errs toward flagging too much rather than missing a second `docs/EVOLUTION.md`
4.74-shaped result. Runs alongside the existing `_prefix_collisions` check
(EVOLUTION 4.83) under the same subcommand.

**The ablation harness is built (EVOLUTION 4.78, 2026-09-23)** — this section
used to claim the "no additional LLM calls" property as a design intent ahead
of the mechanism that would make it true, which it now is. `eval/
evidence_cache.py`'s `capture_evidence` context manager monkeypatches
`score_evidence` for the duration of a resolve (opt-in via `resolve
--capture-evidence`) and writes every `(mention, candidate)` pair's
`EvidenceVector` to a new `scoring_evidence` table; `eval/ablate.py` re-scores
that cache under each named condition with no re-inference. Run for real on
RI (10,058 captured pairs): the scorer's maximum output across every
condition, including the one where all 10,058 pairs reach it unfiltered, is
**0.527 against the 0.80 `FALLBACK_LINK_THRESHOLD`** — a scored link is
arithmetically impossible on this corpus, not merely rare. Three of the
plan's five named conditions (no alias typing, no Self/Persona split, no
truth status) are not answerable by re-scoring this cache — they change what
entities exist or what `state_of` returns, not the evidence vector — and are
listed in `REQUIRES_RERESOLVE`, printed on every `ablate` run rather than
silently omitted.

**Re-run post-NER-windowing-fix 2026-09-24 (EVOLUTION 4.84):** the cache
grew to 15,796 pairs (+57%, since the fixed mention layer now sees the whole
chapter) and the result is unchanged — the scorer still settles **0** links.
This was a specific, named prediction in `docs/archive/COMPLETION_PLAN.md`
(hypothesis A: the 0-link result was retrieval starvation, and a fuller
mention layer would produce scoreable pairs) and it is **refuted** by this
number, not merely unconfirmed. The gazetteer carries 66% of links in this
run; temporal blocking still fires on zero pairs. The real explanation is
B+C+D (scorer weighting / threshold / feature calibration), not starvation.

### `scripts/eval/scorer_diagnosis.py`, `scripts/eval/scorer_fit_probe.py` (EVOLUTION 4.85)

Where the "starvation hypothesis is closed, what replaces it" question from
the paragraph above actually got answered. `scorer_diagnosis.py` is
read-only: it joins the captured `scoring_evidence` cache to the non-trivial
SILVER hard-case set and asks, per gold mention, whether the correct
candidate was retrieved, ranked first, and scored above threshold — in that
order, so a "the scorer links nothing" result can't be mistaken for a
retrieval failure. Its gold→entity mapping is deliberately **not**
`calibrate._identity_to_target` (that helper votes over the system's own
links, which would be circular for a ranking diagnosis on identities with
only 1-3 hard-case records); instead an identity's base name is mapped by
majority vote across the entire silver corpus, and identities with no silver
support elsewhere are reported unmapped rather than guessed. Real result: the
scorer ranks the correct candidate first 97/103 times (94.2%) — it is not
blind — but `speech_partner_compatibility` is 0 and `temporal_validity` is 1
on every one of 15,796 real pairs and `first_attested_soft_prior` is never
positive, so the best reachable logit is 0.200 and the best reachable
probability is 0.550, below the 0.80 link threshold by construction, not by
mistuning. This narrows (does not contradict) the ablation harness's
0.527-max-observed figure above: 0.527 is what the existing weights actually
produced on the cache, 0.550 is the hard ceiling three dead features impose
regardless of weights.

`scorer_fit_probe.py` asks the follow-up the diagnosis makes possible: would
*fitting* `ScoringModel` (no new architecture, no new features) help? Split
chronologically by chapter — train on the earliest 60% of labelled chapters,
calibrate on the next 20%, evaluate on the final 20% — never randomly,
because a random split would let late-volume evidence about a character
calibrate an early decision about the same one. It writes the fitted model
to `data/eval/scorer/fitted.json` as an ablation artifact only; the default
scorer is untouched. The refit does not help and links nothing, and — the
harder finding — every one of the 103 labelled gold candidates turns out to
be decided by a pre-filter before the scorer ever sees it, so the scorer's
own operating region contains no labels at all: neither a fitted scorer nor
a bounded investigator can be evaluated there, which is why neither was
built past this probe. See `docs/results/EXPERIMENT_RESULTS.md`.

### `scripts/eval/observer_ablation.py`, `eval/litbank.py`, `scripts/review/prepare_human_review.py` (EVOLUTION 4.91, 2026-09-26)

**A1/A2** make the observer axis's `docs/design/architecture.md` acceptance test
causal rather than descriptive: `observer_ablation.py` re-runs the same 228
queries over 3 reveals with the observer collapsed to `READER` (A1) or
knowledge position set to `+inf` (A2), against FULL as the baseline (0
leaks). A1 leaks 194/194; A2 leaks 14 state but 0 render, because
embodiment bindings are reader-scoped and only `state_of` sees the
difference. Pre-registered rules are in the script's own docstring so the
comparison can't be tuned after seeing the result.

**LitBank** (`eval/litbank.py`, `scripts/eval/litbank_eval.py`) is the project's
first score against a human-annotated key rather than the project's own
LLM-drafted silver set — do not call the silver set "gold" and do not
conflate this with it. 100 documents, `qwen2.5:7b` NER, standard CoNLL F1:
15.9 on the full person key, 42.4 restricted to proper-name mentions (the
system did no pronoun/nominal resolution when this was measured, so the full-key number
was expected to be low, not a bug; since 2026-12-10 an opt-in discourse pronoun layer,
`anaphora/discourse.py` behind `settings.discourse_pronouns`, default off, exists and
rescored LitBank untuned LEA F1 17.6 -> 26.8, see HANDOFF and D77; nominals still unresolved). Two scorer bugs were found and fixed
while building this: cluster-name T-lines were overwriting mention types,
and pooled CEAF-e across all 100 documents did not terminate, so matching
is now per-document with pooled numerators/denominators. Not comparable to
the published supervised 68.1 — different task setup, not a claim of parity.

**Human review** (`scripts/review/prepare_human_review.py`) produces a 200-row
stratified sample plus the 88 known hard cases as gitignored CSVs (they
contain chapter text windows, which `data/gold/` policy excludes from git).
**0 rows are labelled and no κ is computed** — this is a prepared package,
not a completed human-validation pass.

### Compute and cost budget

Measured baseline: **1.9 s/call** (`qwen2.5:7b`, steady state, RTX 4060 8 GB).
Batching gives no throughput gain — token generation is the bottleneck.

Scope after the reductions: **RI 199 chapters primary**, LOTM and ORV at 5
chapters each = **209 chapters** of LLM processing.

| Pass | Granularity | Calls | Local wall-clock |
|---|---|---|---|
| Lexicon induction | 12 samples × 3 novels, one-off | 36 | ~1 min |
| Layer 1 NER | per chapter *window* (since 2026-09-23, EVOLUTION 4.76 — was one call per chapter, truncated at `text[:6000]`; median chapter now costs ~3 calls, not 1) | 660, measured 2026-09-24 full-volume RI (EVOLUTION 4.84) | 47 min, 0 escalations |
| Layer 3 gap-fill sweep | per chapter | 209 | ~7 min |
| Segmentation | gated (~44% of chapters) | ~92 | ~3 min |
| Coreference | per *ambiguous paragraph* | ~2,400 | **~76 min** |
| Adjudication | deferred cases only | ~200–1,000 | 6–32 min |
| **Total** | | **~3,150 (pre-4.76; stale — Layer 1's call count above roughly tripled and this row has not been recomputed)** | **≈1.7–2.2 h (pre-4.76)** |

Coreference dominates and is the pass to watch: it is the only stage below
chapter granularity, and its cost scales with how often the deterministic
routes fail.

**Ablations add no LLM cost** — as of 2026-09-23 (EVOLUTION 4.78) this is a
built and measured property, not a design intent: `eval/ablate.py`'s nine
conditions re-score `scoring_evidence`-cached vectors, with prefilter
conditions disabled via `disabled_prefilters` rather than zeroed evidence; no
re-inference for any of them.

Token estimate: ~1,500 tokens/call average (prompt + completion) × ~3,150 calls
≈ **4.7M tokens** per full run. Local: free but ~2 h of GPU. On an API backend
this is the number to price before switching `model_backend`.

**`qwen2.5:14b` is excluded by policy**, not merely unmeasured: ~9 GB of
weights against an 8 GB card guarantees CPU offload, which competes with the
pipeline for the ~4.5 GB of free system RAM it already streams chapters to stay
inside. All local models are 7-8B q4. `ModelClient.preflight()` enforces this
by measured size, so substituting a larger model fails at startup rather than
silently halving throughput mid-run.

**Generation budgets:**
- Panels: 3-chapter showcase ≈ **40 images**, chosen to demonstrate temporal
  reference sheets (one character at two story-time states).
- TTS: primary novel only ≈ **21,000 spans** (199 ch × ~107 spans/ch).

### `src/echotales/pipeline/review.py`
Assembles what a human needs to audit the graph, in three shapes for three
jobs: console table (quick sanity read), HTML (browsable, evidence inline,
for actually auditing entities), JSONL (scripting, or seeding annotation).

`EntityRow.evidence` is capped at `SNIPPET_CHARS = 110` and centred on the
mention -- enough to confirm or reject a decision at a glance, deliberately
far too little to reconstruct the source, matching the `data/gold/`
convention of offsets-plus-snippet rather than chapter text.

`ScriptLine`/`ChapterScript` are the view the entity table cannot give:
not "does Fang Yuan exist as one entity" but "line 40 of chapter 3 is
spoken by Fang Yuan" -- entity-list cleanliness and per-line attribution
coverage are different failure surfaces, and an entity list can look clean
while a third of dialogue has no speaker, invisible until the lines are
read in reading order. Rendered only for `script_chapters` explicitly
passed in, so a top-200-entity review never materialises the whole novel.

### `src/echotales/pipeline/webview.py`
`build_novel_payload()` is the single source of truth both viewer builds
render from -- one function, two consumers, so the static and interactive
builds can never quietly disagree about what a merge or a mention looks
like.

Entity colour is assigned by **mention-count rank**, not a hash of the id,
so the highest-traffic characters get the most visually distinguishable
hues and a long tail of walk-ons doesn't fight for colour; beyond rank 16
(`_COLOURED_RANKS`, the palette length) everything shares a neutral grey.
`_ANON_SPEAKER_RE`/`_anon_slot_label()` recognise the
`{novel_id}:anon:{chapter}:{slot}` id shape `speakers/runner.py` mints and
render "Unknown Speaker N" -- there is deliberately no `Self` row behind
that id for `store.get_self()` to find.

**Speaker join** (EVOLUTION 4.105): `Span.speaker_self_id` is a surface, so
`_speaker_entity()` resolves it through `voice/runner.py::speaker_index` and
each payload span carries `speaker_entity_id` (None for an anonymous slot or an
unresolved name). The `speaks` flag and the viewer's speaker highlighting use
it; before this, 0 of LotM's 1,215 named-speaker spans matched an entity id.
`build_reader_cast` uses `speaker_index(upto=chapter)`.

`build_reader_cast(chapter)` (EVOLUTION 4.104) is the spoiler-safe cast for
the Read page: only entities mentioned in chapters <= `chapter`, with label,
aliases, count, first/last chapter, `speaks` and traits all computed from
those chapters; colour stays the whole-volume rank so highlights are stable.
Label rule: the canonical name if already seen as a surface (ignoring a
leading article, a possessive and a final plural s), else the most frequent
proper name read so far. Chapter-granular, and a display guarantee only --
`build_novel_payload()` still ships the whole volume to the browser.

`write_webview()` emits the dependency-free static build: one HTML shell
plus one `<script src>`-loaded JS data file per novel (not `fetch`,
specifically because `fetch()` of local JSON is blocked by the browser's
same-origin policy on `file://` and `<script src>` is not).
`write_webview_json()` emits the same payload as plain JSON files, originally
for a `public/data/` static-JSON mode the React app could fall back to when
its live-server toggle was off. **The 2026-09-26 redesign (router.js, see
`webview_server.py` below) removed that toggle** — every page now reads
`ProjectContext` fetching the live `webview-server` API unconditionally, so
`write_webview_json()`'s `public/data/` output is no longer consumed by the
React app at all; the function is still callable but has no current caller.

### `src/echotales/pipeline/webview_server.py`
The live backend the React app talks to. Before the 2026-09-26 redesign this
was an opt-in "Live edit" mode toggled against a static `public/data/`
export (`webview.py::write_webview_json()`); the redesign (new
`webview/src/router.js`, `ProjectContext`) removed the toggle, so every page
now always reads this server's API — there is no longer a static-data mode
in the app itself. Also (as of the Product Orchestration track) the
project-lifecycle/job/upload/output HTTP API. Stdlib `http.server` only, single-threaded deliberately: `Store`
opens its sqlite3 connection once in the main thread, and sqlite3 forbids
cross-thread use by default -- `ThreadingHTTPServer` crashed on the first
concurrent request during verification, caught by actually calling the
endpoint rather than by reading the code. The one exception is the new
`JobQueue` worker thread (`jobs.py`), which opens its **own** `Store`
connection rather than sharing the request thread's, for the same
single-thread-per-connection reason.

`GET /api/novels/<id>/reader?chapter=c` (EVOLUTION 4.104) serves
`webview.py::build_reader_cast`; 400 on a bad `chapter`, 404 on an unknown
novel. Used by `webview/src/pages/project/Read.js` via `api.readerCast`.

`POST /api/projects/<id>/genre {"genre": key|null}` (EVOLUTION 4.105) sets
`novel.visual_genre` (400 on an unknown key, null returns to detection);
`GET /api/projects` rows gain `visual_genre`, `detected_genre`,
`effective_genre` (chosen, else the `NOVEL_GENRE` pin, else detected) and
`genres`. `render/generate` and `reference/generate` add `visual_genre` to the
job params (`_with_genre`) so the input digest changes with the style.
`GET /api/gpu` returns `{available, free, name, used_mb, total_mb}` from
`gpu.py`; the same two generate routes return 409 with the memory in use
(`_gpu_refusal`) for any engine except `stub` when the GPU is busy or absent.
`_gpu_refusal` is now a wrapper over `compute.resource_refusal(http=True)`
(EVOLUTION 4.106), so it also covers low available RAM under `local-low` and a
hosted engine with unset variables. `GET /api/compute` (`_compute_status`)
returns mode, providers, enabled engines with a refusal reason each, scenes per
tier, `images_per_scene`, seconds per image, missing variable names, RAM and
GPU; the Studio reads it. The generic job route accepts an engine through
`jobs.http_engine_known`.

**Product Orchestration track routes** (previously this file's scope was
review/correction only -- `docs/status/STATUS.md`'s "Backend API" row used to say
it "cannot upload, trigger ingestion, search references, preview, or
browse output over HTTP"; that is no longer true):
- `GET /api/projects`, `DELETE /api/projects/<id>` -- project lifecycle
  listing and deletion. Delete refuses a `novel_id` present in
  `data/canonical_dbs.json` (`Store.is_canonical`, a `@property` -- two
  call sites here were written as `.is_canonical()` and would have thrown
  `TypeError` the first time this route was actually hit; caught while
  writing the integration test, fixed to `.is_canonical`).
- `POST /api/projects/<id>/source` -- EPUB upload via `_multipart.py`'s
  parser; validates by actually opening the file with `ingest/epub.py`'s
  `Epub()` before accepting, so a bad upload 400s immediately instead of
  surfacing as an ingest-job failure minutes later; writes a per-project
  `sources.toml` (escaped strings). Defaults to the `generic` adapter and `given_first`
  names (query parameters `adapter`, `name_order`); project id must match
  `^[a-z0-9][a-z0-9_-]{0,63}$`; bodies capped at 2 MB JSON / 200 MB EPUB (413).
- `POST /api/projects/<id>/{pipeline,ingest,resolve,appearance,persona,render,voice,
  export_m4b,refimg_search,reference_gen}` -- job triggers, `jobs.py::JOB_KINDS`.
- `GET /api/projects/<id>/jobs`, `.../jobs/<job_id>` -- status/progress,
  the latter including nested `StageRun` detail
  (`store.list_stage_runs(job.run_id)`) for a "what actually happened"
  view, not just a status string.
- `GET /api/novels/<id>/characters/<self_id>/reference/candidates` +
  `POST .../reference/search` + `POST .../reference/upload` -- thin HTTP
  wrappers around the already-real `persona/refimg.py` functions
  (`list_candidates`, `search_and_store` via a job, `register_user_image`).
- `GET /api/novels/<id>/characters/<self_id>/sheets` +
  `POST .../sheets/<persona_id>/approve` + `POST .../sheets/<persona_id>/reject` --
  reference sheet candidate listing with SHA1-digest staleness validation, and
  scoped approval/rejection via `refimg.py` (`approve_sheet`, `reject_sheet`).
- `GET /api/novels/<id>/render/preview` -- wraps
  `render/plan_builder.py::build_render_plan` read-only, no generation.
- `POST /api/novels/<id>/render/generate`, `.../reference/generate` --
  real generation jobs, engine checked against `jobs.py::
  ALLOWED_HTTP_ENGINES` (a 400 on `gemini`/`openrouter`, not a silent
  downgrade to stub -- those stay CLI-only, operated by a human via
  `--image-engine` directly).
- `GET /api/novels/<id>/output`, `.../output/file` -- output library:
  lists/serves `data/novels/<CODE>/{panels,video,audio,references}/` per
  `pipeline/paths.py`'s existing layout, pure filesystem walk (no new
  metadata table). `.../output/file`'s `path` query param is resolved and
  checked to land inside `paths.novel_root(novel_id)` before serving --
  the one route in this file that reads an arbitrary-looking path from
  user input, so it gets the strictest check.

`Registry.__init__` now also scans `data/projects/*.db` at startup (not
just the explicit `--source` list), so a project created via
`POST /api/projects` survives a server restart -- previously it didn't.
`data/canonical_dbs.json` stays a separate, untouched registry (the three
research-canonical novels), never conflated with user-created projects.

### `src/echotales/pipeline/jobs.py`
The job queue backing the Product Orchestration track's HTTP API. One
in-process daemon worker thread (`JobQueue`), strictly sequential across
all projects -- matches the existing GPU-sharing constraint
(`config.json`'s `direction_first` toggle exists for exactly this reason:
ollama and local diffusion must never run at once), so a single worker
thread avoids needing a separate GPU lock. `run_stage()` wraps a stage
call in `pipeline_run.py`'s existing `stage()` context manager (reused,
not reimplemented) for `StageRun`/`StageArtifact` bookkeeping and
skip-on-matching-`SUCCEEDED`-digest resumability -- this is the first
place that skip logic actually runs end-to-end; before this track
`pipeline_run.py` had the mechanism but nothing called it except
`commands.py::cmd_run`'s own closure with `skip_if_succeeded=False`.
`_dispatch()` maps `Job.kind` to the real stage function (`ingest_novel`,
`resolve_novel`, `build_personas`, `extract_appearance`, `render_panels`,
`render_novel`, `refimg.search_batch`, `reference_gen.generate_references`).
A `render` job writes into its own version directory (EVOLUTION 4.105):
`_studio_version` picks one `vN_<engine>-studio` name (highest next version
across the requested chapters) and `_record_studio_version` appends a
`VERSIONS.md` line per chapter, as `commands.py::cmd_render` does. It used to
write into the root of `panels/ch<N>/` and replaced LotM v1's only manifest.
`ALLOWED_HTTP_ENGINES` is the local-only image-engine allowlist
(`stub`/`sdxl`/`illustrious`/`noobai`/`refined`/`manga`), unchanged. A paid
engine cannot be invoked by naming it in a request. EVOLUTION 4.106 adds
`http_engine_known`, which accepts the allowlist plus the ONE hosted engine
(`runpod`, `gemini` or `openrouter`) the operator selected with
`ECHOTALES_IMAGE_PROVIDER` in `.env`; that selection is the opt-in to spend. A
render job re-runs `compute.resource_refusal` at run time (it may have waited
in the queue while memory filled) and takes `tier` / `max_panels`
(scenes, defaulting to the policy's).

### `src/echotales/pipeline/gpu.py`
`gpu_status()` reads the first GPU's memory use from `nvidia-smi` (not a CUDA
binding, so no torch import) and returns `GpuStatus(name, used_mb, total_mb)`,
or None when there is no NVIDIA GPU or it cannot be read. `free` means
`used_mb <= BUSY_ABOVE_MB` (1,500 MiB): above that, ollama or another render is
holding the card. It exists because the owner's rule (2026-10-02: heavy models
on the GPU only after checking it is free, never CPU-offload into RAM) is
checked by the person at the keyboard on the CLI and by nobody for a Studio
job; `webview_server.py` refuses a non-stub render or reference job with 409
while it is busy. Not exercised against a real busy GPU by the docs pass.

### `src/echotales/pipeline/_multipart.py`
Minimal stdlib-only `multipart/form-data` parser, scoped to exactly the
one shape the two upload routes need (a single file part) rather than
pulling in a dependency for it. `parse_single_file()` returns
`(filename, bytes)`; raises `MultipartError` on anything malformed, which
both upload routes turn into a 400.

`_overlay_corrections()` recomputes the full payload fresh on every
request from `corrections.py`'s pending-and-applied log, rather than
tracking deltas incrementally -- with seven correction types now each able
to touch a mention's entity, a span's speaker, and the entity list at
once, one from-scratch walk that rebuilds marks and counts together is far
easier to get right than several deltas that all have to reconcile with
each other. `merge_lines` and `create_mention` are the types this
function does not preview live (`create_mention` mints a `Mention` that
doesn't exist yet, so there's nothing to overlay onto until `apply`) --
their effect is only visible after `apply`.

### `src/echotales/pipeline/corrections.py`
`Correction`/`CorrectionLog`/`apply_pending`. A correction is never fed
back into the resolver as input -- HANDOFF Section 6 already rules that out for
hand-curated alias mappings, and a correction is the same category of
thing: a resolver graded against its own answer key measures nothing.
Instead a correction does two things: preview (`webview_server.py`,
immediate, always live since the 2026-09-26 frontend redesign removed the
static/live toggle) and, on request, a one-time patch to *this run's* store
(rebind, delete an absorbed span, append a `ResolutionEvent`) -- the same
relationship a human copy-editor has to a draft, not a change to how
future runs decide anything.

Six types: `merge_entities`, `reassign_mention`, `reassign_speaker`,
`merge_lines`, `flag`, `reassign_span_type`. `reassign_mention`/
`reassign_speaker` can mint a brand-new entity instead of picking an
existing one (`new_manual_entity_id()` decides the id once, at the moment
the correction is logged, so the live preview and the eventual store
write can never disagree about what "the new character" refers to).
`flag` is excluded from `apply_pending` entirely -- it has no store-side
effect, and sweeping it into "apply pending corrections" would silently
mark a note as dealt with the moment something unrelated gets fixed; a
flag stays open until explicitly removed.

`apply_pending()` wraps each correction's apply in its own try/except and
commits the store after every single item, not once at the end -- a
prior version committed once at the very end after marking every item
applied as it went, so a later item raising left the log claiming an
earlier correction was applied while its store write sat in an
uncommitted transaction that a crash would silently discard. Found by an
actual crash during verification (a stale-closure frontend bug sending
`chapter: null`), not anticipated in advance.

**Data safety, load-bearing:** `webview-server` must be run against
`data/db/*.db`, copies of the databases every measurement in
this document comes from, never those databases directly. Verified after
a full edit-and-apply pass: originals byte-identical to before, working
copy showing every change.

### `src/echotales/pipeline/reader/` (decisions D11-D18, EVOLUTION 4.122-4.123)

The chapter reader pass: a model reads each chapter with the cast list in view and returns facts that carry their own evidence. It exists because the older stages link names to identities but never *read* facts, so LotM had 0 appearance attributes and speaker accuracy of 34.6%. Runs as `echotales reader` or stage `6b reader` of `echotales run` (`--skip-reader` opts out), and as the `reader` job kind. Model: `Task.READER`, local `gemma2:9b` by default since 2026-10-22 (`ECHOTALES_READER_MODEL`; `ECHOTALES_READER_RECONCILE=0` disables the role pass; EVOLUTION 4.124).

- `quotes.py` -- the one definition of a quoted line (`QUOTE`, `quote_starts`, `tag_block`). A line is addressed `block.q`; curly and straight quotes both count, and a multi-paragraph speech runs to the end of the block. Shared with `eval/reader_gold.py` so the scorer and the stage can never disagree on what "quote 3 of block 10" is.
- `speakers_pass.py` -- windows of ~2,600 characters (times `policy().context_scale`: 10,400 on RunPod defaults, unmeasured for accuracy) with every quote tagged; builds the chapter cast (people already attested whose name occurs in the text); asks for exactly one answer per tag and shows a slot for every pending tag in the answer template (a single-entry example made the model answer one tag per call); re-asks for omissions; names resolve through `NameIndex`. Writes the speaker onto the covering span, retypes a mistyped crowd reaction to dialogue, mints a person the cast lacks but never a place, clears the old ladder's non-explicit guess when the model says UNKNOWN, gives an unnamed speaker with a role one stable slot (`UNKNOWN: academy elder`), treats dated written entries and NONE answers as narration, and tells the model who the first-person narrator is (the character addressed in quotes but rarely named in narration).
- `facts_pass.py` -- appearance (own focused call over body/clothing cue sentences, one worked example), ages and new names. A claim is stored only if its evidence quote is real passage text (a paraphrase is repaired to the passage sentence that states the value, never kept as the model's words) and the value fits its key (makeup is a mark not an eye colour; `height_build` needs a build word; an age must be written in the quote). Appearance lands as dated `PERSONA` attributes open-ended from the stating chapter; a new name as an alias binding on the character.
- `runner.py` -- chapters in order, speakers then facts (a minted speaker is in the cast for the facts pass), totalled in `ReaderReport`.

Measured with `scripts/eval/score_reader_gold.py` against model-drafted silver references in `data/gold/reader/` (never called gold): see `docs/design/decisions.md` D11-D18 for each experiment. Gate A is not yet met for speakers or appearance.

### `src/echotales/pipeline/review_gate.py` (Phase B, EVOLUTION 4.124)

The human gate between extraction and rendering. It ranks the speaker-attribution queue (`GET review/lines`, so review effort goes where the reader is weakest: non-negotiable 7, a bounded and measurable queue), builds a per-character look timeline (`GET characters/<id>/timeline`), assembles the bible (`GET bible`) and records a versioned lock (`POST bible/lock`, `bible_lock` table in `core/store.py`). The lock is the reason it exists: non-stub render routes refuse to run without a current lock, so a render cannot silently use a bible nobody looked at. Webview side: Studio tab `bible`, component `webview/src/components/BibleReview.js`. Cast-board merge stays on the existing Review page; voice and places/props screens and per-episode lock linkage are not built.

### `tests/test_anaphora.py`
33 tests, weighted toward what the resolver must decline to do: no cataphora,
no distant antecedents, no gender-mismatched links, no split when personas are
known to be concurrent, and no split from mentions that fall outside every
segment (the phantom-violation regression).

### `tests/test_speakers.py`
25 tests covering each tier in isolation, the ladder's precedence, the
split-sentence case, cross-block attribution, scene-break reset, and the two
first-class non-speaker outcomes.

### `tests/test_mentions.py`
53 tests: lexicon loading and rank stripping, gazetteer offset integrity and
word-boundary rejection, alias-type precedence, the three parenthetical
readings, and runner-level guarantees (generics never reach the store, dialogue
mentions are never marked present).

### `tests/test_spans.py`
67 tests: quote splitting (apostrophes, unterminated quotes, CJK brackets),
emphasis-as-boundary, thought-verb detection, narration subtypes, crowd runs,
and the `FLAT`-wins delivery rule.

### `tests/test_segment.py`
38 tests, weighted toward what segmentation must *refuse* to do: a chapter that
merely mentions the past stays MAIN, a short chapter is never split, an empty
LLM response never invents segments, and the LLM fires only on ambiguous
chapters.

### `tests/test_render_panels.py`, `test_render_motion.py`, `test_render_director.py`, `test_render_timeline.py`, `test_render_compose.py`, `test_render_runner.py`
31 tests for Phase 9 (`render/`, HANDOFF Section 4.23), all against stub engines
except one: `TestFfmpegComposeEngineIntegration` (`test_render_compose.py`)
is skipped when `ffmpeg` is not on `PATH` and otherwise runs a real encode —
a pan shot over a still, a cutaway to a 4-frame motion clip, muxed against
real (silent) audio — then checks the output's actual duration via
`ffprobe`. Everything else exercises logic only: `match_tag`'s keyword-then-
polarity fallback, the clip-cutaway minimum-gap rule, timeline duration
math against hand-written WAVs (including the carried-over-shot path), and
`render_videos()` end to end against a hand-seeded `Store` and a hand-built
voice manifest. **None of this exercises a real novel, a real voice bank,
or a real generation model** — same limitation as `test_voice.py`, and for
the same reason (no VCTK download, no GPU in this environment).

### `tests/test_readset_invalidation.py` (EVOLUTION 4.85)

Read-set-derived cache invalidation as a controlled experiment, not a unit
test of one function: it asserts both halves the disclosure's P6 claim
needs — a change to a character **in** a panel's cast changes
`compute_render_cache_key`'s output, and a change to a character **not** in
the cast leaves it alone. The second half is what separates "invalidates
correctly" from "any change busts every cache," which would pass a
one-sided test.

It also pins a real limitation rather than hiding it:
`plan_builder.state_digest` hashes persona ids and attributes but **not**
aliases, so a reveal that only adds a name to an existing persona does not
invalidate a cached panel that was rendered before the reveal.
`test_alias_change_is_not_in_the_read_set` records this as current,
intentional behaviour to be changed deliberately (and the test updated with
it), not silently.

**"and attributes" was not actually true until 2026-09-26.** The A7
cache-key ablation (`scripts/eval/a7_cache_ablation.py`, EVOLUTION 4.91) found
that `state_of` on a Self returns only Self-targeted attributes while every
appearance attribute in the corpus is Persona-targeted, so a drawn
character's hair or attire change never reached the digest: the shipped
key served 23/23 panels stale on each. Fixed in `render/plan_builder.py`,
which now hashes the drawn persona's standing attributes too, with two new
regression tests (`test_an_appearance_change_on_the_drawn_persona_
invalidates`, `..._offstage_persona_does_not`). The fix over-corrects in
the other direction: 274 unnecessary regenerations over 218 panels
(an undrawn concurrent body, a non-visual Self attribute), not yet
tightened.

---

## `tools/` — never built; superseded by a different design

`check_deps.py`/`annotate.py`/`replay.py` as originally planned do not
exist. The human-promotion job `annotate.py` was meant for is now
`corrections.py` + `webview_server.py` + the React app's review UI
(`webview/src/pages/project/Review.js`, `/review` route since the
2026-09-26 redesign; previously the `?review` query-param screen)
-- an interactive tool rather than a batch script, because the actual need
turned out to be "click the wrong mention and fix it while reading," not
"run a promotion pass over a dump." `replay.py`'s job (reconstruct graph
state at any discourse position) is `core/state.py::StateResolver`, already
built and exposed as `echotales query state-of`. `check_deps.py` (fail CI
if `core` imports `pipeline`) is still genuinely unbuilt -- the rule is
enforced by convention only, not by a check.

**A same-named but distinct tool now exists (EVOLUTION 4.81, 2026-09-23):**
`echotales annotate` (`eval/blind_review.py`) is a *different* job than the
`annotate.py` this section retires — it emits blind annotation tasks (surface
+ a ±240-char source window, `FORBIDDEN_TASK_FIELDS` refuses any system field
or pre-filled answer) for a human to confirm gold against, not a bulk
promotion pass over an existing draft. Round-tripped against RI: 3 tasks
emitted, 2 answered, 1 left blank and correctly skipped rather than defaulted.

---

## `data/`

- `raw/` — source EPUBs. **Not committed.**
- `sources.toml` — per-novel adapter config; adding a novel is a TOML block,
  not a code change.
- `gold/` — annotations as character offsets plus short evidence snippets,
  never chapter text. Same convention as CoNLL/OntoNotes, so the directory can
  be shared with collaborators without redistributing the novels.
  `reverend-insanity-c1-c5.toml` is tracked (a human-editable draft source);
  the `.jsonl` it expands to via `eval/draft.py` is git-ignored (derived,
  regenerable, and would duplicate the toml's content under source control
  for no benefit).
- `lexicons/` — per-novel honorifics, ranks, transferable titles. Seeded per
  genre and grown during processing. `*-ner-cache.json` (chapter-NER results,
  keyed by a hash of chapter text) is git-ignored -- pure cache, regenerates
  on the next LLM-backed run, same philosophy as the induced lexicon TOMLs.
- `webview/` — the static viewer's build output (`echotales webview`).
  Git-ignored, regenerate on demand.
- `webview-working/` — copies of the run-of-record `.db` files, edited by
  `webview-server` so a correction can never mutate the databases this
  document's numbers are measured from. Git-ignored; re-copy from the
  originals to reset. See `webview_server.py` above.
- `corrections/` — one JSONL per novel, the human-correction log
  (`corrections.py::CorrectionLog`). **Not** git-ignored, deliberately --
  unlike `webview/` and `webview-working/` this is irreplaceable human
  review, not a regenerable build artifact, and it contains no source text
  (only target ids and notes), so there is no copyright reason to exclude
  it either.
