PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS novel (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    source_path TEXT NOT NULL,
    adapter TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapter (
    novel_id TEXT NOT NULL REFERENCES novel(id),
    number REAL NOT NULL,
    title TEXT NOT NULL,
    source_href TEXT NOT NULL,
    blocks_json TEXT NOT NULL,
    PRIMARY KEY (novel_id, number)
);

CREATE TABLE IF NOT EXISTS span (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    block_index INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    span_type TEXT NOT NULL,
    text TEXT NOT NULL,
    speaker_self_id TEXT,
    attribution_method TEXT NOT NULL,
    co_speaker_json TEXT NOT NULL DEFAULT '[]',
    delivery_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_span_chapter ON span(novel_id, chapter, start);
CREATE INDEX IF NOT EXISTS ix_span_speaker ON span(novel_id, speaker_self_id);

CREATE TABLE IF NOT EXISTS narrative_segment (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    chapter_from REAL NOT NULL,
    offset_from INTEGER NOT NULL,
    chapter_to REAL NOT NULL,
    offset_to INTEGER NOT NULL,
    timeline_id TEXT NOT NULL,
    story_seq_from REAL NOT NULL,
    story_seq_to REAL NOT NULL,
    segment_type TEXT NOT NULL,
    narrative_layer TEXT NOT NULL,
    canonicity TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_segment_span
    ON narrative_segment(novel_id, chapter_from, chapter_to);
CREATE INDEX IF NOT EXISTS ix_segment_timeline
    ON narrative_segment(novel_id, timeline_id, story_seq_from);

CREATE TABLE IF NOT EXISTS scene_state (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    crowd_mood TEXT,
    default_severity TEXT NOT NULL DEFAULT '',
    extra_json TEXT NOT NULL DEFAULT '{}',
    set_at_chapter REAL NOT NULL,
    set_at_offset INTEGER NOT NULL,
    closed INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_scene_state_segment ON scene_state(segment_id);
CREATE INDEX IF NOT EXISTS ix_scene_state_novel ON scene_state(novel_id, closed);

CREATE TABLE IF NOT EXISTS self_entity (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    canonical_label TEXT NOT NULL,
    first_chapter INTEGER NOT NULL,
    first_offset INTEGER NOT NULL,
    prominence TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_self_novel ON self_entity(novel_id);

CREATE TABLE IF NOT EXISTS persona (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    body_label TEXT NOT NULL,
    first_chapter INTEGER NOT NULL,
    first_offset INTEGER NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_persona_novel ON persona(novel_id);

CREATE TABLE IF NOT EXISTS self_persona_binding (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    self_id TEXT NOT NULL,
    persona_id TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    observer_id TEXT NOT NULL,
    truth_status TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_spb_self ON self_persona_binding(self_id, timeline_id);
CREATE INDEX IF NOT EXISTS ix_spb_persona ON self_persona_binding(persona_id, timeline_id);

CREATE TABLE IF NOT EXISTS alias_binding (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    alias TEXT NOT NULL,
    alias_norm TEXT NOT NULL,
    alias_type TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    observer_id TEXT NOT NULL,
    asserted_by TEXT NOT NULL,
    truth_status TEXT NOT NULL,
    retracted_chapter INTEGER,
    retracted_offset INTEGER,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_alias_lookup ON alias_binding(novel_id, alias_norm, timeline_id);
CREATE INDEX IF NOT EXISTS ix_alias_target ON alias_binding(target_kind, target_id);

CREATE TABLE IF NOT EXISTS attribute (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    target_id TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    observer_id TEXT NOT NULL,
    asserted_by TEXT NOT NULL,
    truth_status TEXT NOT NULL,
    retracted_chapter INTEGER,
    retracted_offset INTEGER,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_attr_target ON attribute(target_kind, target_id, key);

CREATE TABLE IF NOT EXISTS relation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    src_self TEXT NOT NULL,
    dst_self TEXT NOT NULL,
    type TEXT NOT NULL,
    timeline_id TEXT NOT NULL,
    story_from_lb REAL NOT NULL,
    story_from_ub REAL NOT NULL,
    story_to_lb REAL NOT NULL,
    story_to_ub REAL NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    observer_id TEXT NOT NULL,
    asserted_by TEXT NOT NULL,
    truth_status TEXT NOT NULL,
    retracted_chapter INTEGER,
    retracted_offset INTEGER,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_rel_src ON relation(src_self, type);
CREATE INDEX IF NOT EXISTS ix_rel_dst ON relation(dst_self, type);

CREATE TABLE IF NOT EXISTS mention (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    offset INTEGER NOT NULL,
    text TEXT NOT NULL,
    alias_type TEXT NOT NULL,
    span_type TEXT NOT NULL,
    reference_mode TEXT NOT NULL,
    speaker_self_id TEXT,
    target_kind TEXT,
    target_id TEXT,
    local_group_id TEXT,
    confidence REAL NOT NULL DEFAULT 1.0,
    method TEXT,
    provenance TEXT NOT NULL DEFAULT 'MACHINE',
    block_index INTEGER NOT NULL DEFAULT 0,
    entity_label TEXT,
    end_offset INTEGER,
    search_key TEXT,
    detector TEXT,
    model_id TEXT,
    model_version TEXT,
    ner_score REAL,
    evidence_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_mention_chapter ON mention(novel_id, chapter, offset);
CREATE INDEX IF NOT EXISTS ix_mention_target ON mention(target_kind, target_id);
CREATE INDEX IF NOT EXISTS ix_mention_group ON mention(local_group_id);

CREATE TABLE IF NOT EXISTS resolution_event (
    id TEXT PRIMARY KEY,
    seq INTEGER NOT NULL UNIQUE,
    type TEXT NOT NULL,
    payload TEXT NOT NULL,
    cause_chapter INTEGER NOT NULL,
    cause_offset INTEGER NOT NULL,
    read_set_hash TEXT NOT NULL DEFAULT '',
    method TEXT,
    confidence REAL NOT NULL DEFAULT 1.0
);
CREATE INDEX IF NOT EXISTS ix_event_seq ON resolution_event(seq);
CREATE INDEX IF NOT EXISTS ix_event_cause ON resolution_event(cause_chapter, cause_offset);

CREATE TABLE IF NOT EXISTS observation (
    observer_id TEXT NOT NULL,
    fact_ref TEXT NOT NULL,
    learned_chapter INTEGER NOT NULL,
    learned_offset INTEGER NOT NULL,
    PRIMARY KEY (observer_id, fact_ref)
);

-- Every LLM call routed by the escalation ladder. docs/design/plans.md Section 7 names
-- "% routed to expensive inference vs accuracy gained" as a contribution, so
-- this table is evaluation data, not telemetry.
CREATE TABLE IF NOT EXISTS llm_call (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stage TEXT NOT NULL,
    tier TEXT NOT NULL,
    model TEXT NOT NULL,
    escalated INTEGER NOT NULL DEFAULT 0,
    escalation_reason TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    novel_id TEXT NOT NULL DEFAULT '',
    chapter REAL
);
CREATE INDEX IF NOT EXISTS ix_llm_stage ON llm_call(stage, tier);

-- Read-set tracking for cache invalidation (docs/design/plans.md Section 6 Phase 7).
CREATE TABLE IF NOT EXISTS derived_artifact (
    id TEXT PRIMARY KEY,
    tier TEXT NOT NULL,
    read_set_json TEXT NOT NULL,
    read_set_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    invalidated INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_artifact_tier ON derived_artifact(tier, invalidated);

-- Reference-image search candidates (opt-in, backend-only). Nothing in
-- render/generation reads this table -- see RefImageCandidate's docstring
-- in core/models.py for why auto-conditioning off image search results is
-- deliberately not wired up, and HANDOFF 4.47 for the failure mode
-- (contamination from an auto-selected single reference image) this is
-- built not to repeat.
CREATE TABLE IF NOT EXISTS ref_image_candidate (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    self_id TEXT NOT NULL,
    character_label TEXT NOT NULL,
    source_url TEXT NOT NULL,
    thumbnail_url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    source_page TEXT NOT NULL DEFAULT '',
    query TEXT NOT NULL DEFAULT '',
    backend TEXT NOT NULL DEFAULT '',
    found_at REAL NOT NULL DEFAULT 0,
    user_uploaded INTEGER NOT NULL DEFAULT 0,
    selected INTEGER NOT NULL DEFAULT 0,
    persona_id TEXT,
    quality_score REAL,
    role TEXT
);
CREATE INDEX IF NOT EXISTS ix_refimg_self ON ref_image_candidate(novel_id, self_id);

-- Append-only, same reasoning as resolution_event: a selection made once
-- (auto-search finding it, a user approving or overriding it) stays
-- auditable rather than being silently overwritten.
CREATE TABLE IF NOT EXISTS ref_image_selection_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    self_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_refimg_log_self ON ref_image_selection_log(novel_id, self_id);

-- Pipeline-run / provenance tracking (Core Pipeline Hardening, session 1).
-- `pipeline_run` is one `echotales run` invocation or a manually-chained
-- stage sequence sharing a run_id. Deliberately not using AUTOINCREMENT
-- anywhere in this group -- run_id/stage_run_id/artifact_id are minted by
-- pipeline_run.py as stable, human-legible strings, matching the project's
-- explicit rule that a DB row id must never stand in for semantic identity.
CREATE TABLE IF NOT EXISTS pipeline_run (
    run_id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    pipeline_version TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    model_versions_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'PENDING',
    is_build INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_pipeline_run_novel ON pipeline_run(novel_id);

-- One stage invocation within a pipeline_run. `input_digest` is the
-- resumability/cache-invalidation signal: a stage command checks for an
-- existing SUCCEEDED row with a matching (stage_name, input_digest) before
-- doing any work.
CREATE TABLE IF NOT EXISTS stage_run (
    stage_run_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES pipeline_run(run_id),
    stage_name TEXT NOT NULL,
    input_digest TEXT NOT NULL DEFAULT '',
    output_digest TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    started_at REAL NOT NULL DEFAULT 0,
    finished_at REAL,
    status TEXT NOT NULL DEFAULT 'PENDING',
    error_summary TEXT NOT NULL DEFAULT '',
    parent_stage_run_ids_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS ix_stage_run_run ON stage_run(run_id);
CREATE INDEX IF NOT EXISTS ix_stage_run_lookup ON stage_run(stage_name, input_digest, status);

-- What a stage_run produced -- a pointer (manifest path, image dir, DB
-- row-range descriptor), not a duplicate of the output itself.
CREATE TABLE IF NOT EXISTS stage_artifact (
    artifact_id TEXT PRIMARY KEY,
    stage_run_id TEXT NOT NULL REFERENCES stage_run(stage_run_id),
    kind TEXT NOT NULL,
    path_or_ref TEXT NOT NULL,
    content_digest TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_stage_artifact_stage ON stage_artifact(stage_run_id);

-- HTTP-facing unit of work (Product Orchestration track). Distinct from
-- pipeline_run/stage_run: those stay the internal provenance record a
-- job's execution writes into; this is "what did I ask the server to do,
-- and is it done" for the webview_server job queue.
CREATE TABLE IF NOT EXISTS job (
    job_id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    run_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'PENDING',
    params_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL DEFAULT 0,
    started_at REAL,
    finished_at REAL,
    error_summary TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_job_novel ON job(novel_id, created_at);

-- Every (mention, candidate) evidence vector the resolver scored, captured
-- so an ablation can re-score it instead of re-resolving the volume.
-- `docs/design/details.md` and `docs/design/plans.md` have claimed since the design phase that
-- ablations "cost no additional LLM passes because they re-score cached
-- evidence vectors"; that cache did not exist, `EvidenceVector` lived only
-- in memory inside `resolve_group`, and every ablation was therefore a full
-- re-resolve (EVOLUTION 4.78).
--
-- Written only when a run opts in (`resolve --capture-evidence`): RI alone
-- produces tens of thousands of rows and the default resolve path should not
-- pay for an evaluation artifact nobody asked for.
CREATE TABLE IF NOT EXISTS scoring_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    novel_id TEXT NOT NULL,
    run_tag TEXT NOT NULL DEFAULT '',
    chapter REAL NOT NULL DEFAULT 0,
    mention_id TEXT NOT NULL DEFAULT '',
    surface TEXT NOT NULL DEFAULT '',
    candidate_id TEXT NOT NULL DEFAULT '',
    candidate_label TEXT NOT NULL DEFAULT '',
    features_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_scoring_evidence_novel
    ON scoring_evidence(novel_id, run_tag, chapter);

CREATE TABLE IF NOT EXISTS review_item (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    resolved INTEGER NOT NULL DEFAULT 0,
    resolution TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_review_item_novel ON review_item(novel_id, resolved);

CREATE TABLE IF NOT EXISTS screenplay_episode (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    source_chapters_json TEXT NOT NULL DEFAULT '[]',
    episode_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_screenplay_episode_novel ON screenplay_episode(novel_id);

CREATE TABLE IF NOT EXISTS location_plate (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    location_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    angle TEXT NOT NULL DEFAULT 'establishing',
    time_of_day TEXT NOT NULL DEFAULT 'day',
    selected INTEGER NOT NULL DEFAULT 0,
    is_approved INTEGER NOT NULL DEFAULT 0,
    found_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_location_plate_novel ON location_plate(novel_id, location_id);

-- A locked, versioned bible: the review gate's output (decisions D6). Renders read a lock, never live edits. The
-- per-chapter digests are what let a later lock say exactly which chapters (and so which episodes) an edit touched.
CREATE TABLE IF NOT EXISTS bible_lock (
    novel_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    pipeline_version TEXT NOT NULL DEFAULT '',
    digest TEXT NOT NULL,
    chapter_digests_json TEXT NOT NULL DEFAULT '{}',
    counts_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (novel_id, version)
);

-- How a line is performed, read by the reader's delivery pass. Its own table rather than a span column: the pass
-- writes nothing else, so re-running it cannot disturb the measured speaker attribution on the same rows.
CREATE TABLE IF NOT EXISTS span_emotion (
    novel_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    emotion TEXT NOT NULL,
    intensity INTEGER NOT NULL,
    PRIMARY KEY (novel_id, span_id)
);

-- A reviewer's emotion for one line (correction `set_delivery`). Separate from `span_emotion` because the delivery pass
-- deletes and rewrites a whole chapter of that table on every rerun, which would silently drop a human's decision;
-- `span_emotions()` reads the two together with this one winning.
CREATE TABLE IF NOT EXISTS span_emotion_override (
    novel_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    emotion TEXT NOT NULL,
    intensity INTEGER NOT NULL,
    PRIMARY KEY (novel_id, span_id)
);

CREATE TABLE IF NOT EXISTS persona_version (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    self_id TEXT NOT NULL,
    persona_id TEXT NOT NULL,
    chapter_introduced REAL NOT NULL,
    shift_reason TEXT NOT NULL DEFAULT 'outfit_change',
    turnaround_sheet_path TEXT,
    expression_sheet_path TEXT,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_persona_version_self ON persona_version(novel_id, self_id, chapter_introduced);

CREATE TABLE IF NOT EXISTS voice_profile (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    self_id TEXT NOT NULL,
    speaker_id TEXT NOT NULL,
    gender TEXT NOT NULL DEFAULT 'neutral',
    age_group TEXT NOT NULL DEFAULT 'adult',
    pitch REAL NOT NULL DEFAULT 1.0,
    speed REAL NOT NULL DEFAULT 1.0,
    accent TEXT
);
CREATE INDEX IF NOT EXISTS ix_voice_profile_self ON voice_profile(novel_id, self_id);

CREATE TABLE IF NOT EXISTS office (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    single_holder INTEGER NOT NULL DEFAULT 1,
    faction_id TEXT,
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_office_novel ON office(novel_id, name_norm);

CREATE TABLE IF NOT EXISTS office_occupancy (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    office_id TEXT NOT NULL,
    office_name TEXT NOT NULL DEFAULT '',
    holder_self_id TEXT NOT NULL,
    timeline_id TEXT NOT NULL DEFAULT 'MAIN_TIMELINE',
    valid_from REAL NOT NULL DEFAULT 0.0,
    valid_until REAL,
    evidence TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.9
);
CREATE INDEX IF NOT EXISTS ix_office_occ_office ON office_occupancy(novel_id, office_id, valid_from);
CREATE INDEX IF NOT EXISTS ix_office_occ_holder ON office_occupancy(novel_id, holder_self_id);

CREATE TABLE IF NOT EXISTS cannot_link (
    id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    self_a TEXT NOT NULL,
    self_b TEXT NOT NULL,
    reason TEXT NOT NULL,
    hard INTEGER NOT NULL DEFAULT 1,
    chapter REAL,
    confidence REAL NOT NULL DEFAULT 1.0,
    evidence TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS ix_cannot_link_pair ON cannot_link(novel_id, self_a, self_b);

CREATE TABLE IF NOT EXISTS deferred_mention_candidate (
    mention_id TEXT PRIMARY KEY,
    novel_id TEXT NOT NULL,
    chapter REAL NOT NULL,
    block_index INTEGER NOT NULL DEFAULT 0,
    offset INTEGER NOT NULL DEFAULT 0,
    surface TEXT NOT NULL,
    mention_type TEXT NOT NULL DEFAULT 'unknown',
    candidates_json TEXT NOT NULL DEFAULT '[]',
    unresolved_probability REAL NOT NULL DEFAULT 1.0,
    context_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'provisional',
    resolved_target_id TEXT
);
CREATE INDEX IF NOT EXISTS ix_deferred_cand_novel ON deferred_mention_candidate(novel_id, status, chapter);
