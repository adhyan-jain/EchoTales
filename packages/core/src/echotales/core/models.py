"""Pydantic models for the narrative knowledge graph (docs/design/plans.md Section 5).

Two ideas shape this module and are worth stating before the code.

**Chapter number is not a time coordinate.** A single chapter may contain
present action, a dream replaying someone else's past, the protagonist's own
past-life memories, and exposition about offscreen politics. So position is
split three ways: `DiscoursePosition` (where in the text -- always a total
order), story time (`timeline_id` + a `FuzzyInterval` -- only a partial order),
and knowledge time (`learned_at_pos` + `observer_id`).

**Self is not persona.** A `Self` is a continuity of consciousness and owns
memory, roles and relationships. A `Persona` is a body and owns appearance,
age and voice timbre. Generation binds to personas; the story binds to selves.
One self with several concurrent personas is a disguise or a clone; two selves
contesting one persona is possession.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from typing import Self as SelfType

from echotales.core.enums import (
    AliasStatus,
    AliasType,
    AssertedBy,
    AttributeCertainty,
    AttributionMethod,
    BlockType,
    Canonicity,
    Decision,
    DesignationType,
    EntityStatus,
    EventType,
    FrameType,
    NarrativeLayer,
    Prominence,
    Provenance,
    ReferenceMode,
    ResolutionMethod,
    SegmentType,
    SpanType,
    TargetKind,
    TruthStatus,
    designation_type_for,
)
from echotales.core.interval import FuzzyInterval, StoryPos
from echotales.core.lifecycle import JobStatus, StageStatus
from pydantic import BaseModel, ConfigDict, Field, model_validator

Confidence = Annotated[float, Field(ge=0.0, le=1.0)]

MAIN_TIMELINE = "MAIN_TIMELINE"


class DiscoursePosition(BaseModel):
    """Where in the text something occurs: `(chapter, paragraph_offset)`.

    Always a total order and never ambiguous -- unlike story time. Used for
    "when did the reader learn X", gazetteer growth ordering, and confidence
    decay.
    """

    model_config = ConfigDict(frozen=True)

    chapter: int
    offset: int = 0

    def __lt__(self, other: DiscoursePosition) -> bool:
        return (self.chapter, self.offset) < (other.chapter, other.offset)

    def __le__(self, other: DiscoursePosition) -> bool:
        return (self.chapter, self.offset) <= (other.chapter, other.offset)

    def __gt__(self, other: DiscoursePosition) -> bool:
        return (self.chapter, self.offset) > (other.chapter, other.offset)

    def __ge__(self, other: DiscoursePosition) -> bool:
        return (self.chapter, self.offset) >= (other.chapter, other.offset)

    def as_sortable(self) -> int:
        """Flatten to a single sortable integer for SQL ORDER BY / indexing."""
        return self.chapter * 1_000_000 + self.offset

    @classmethod
    def from_sortable(cls, value: int) -> DiscoursePosition:
        return cls(chapter=value // 1_000_000, offset=value % 1_000_000)

    def __str__(self) -> str:
        return f"ch{self.chapter}:{self.offset}"


# ---------------------------------------------------------------------------
# Phase 0 ingestion products
# ---------------------------------------------------------------------------


class Block(BaseModel):
    """A classified block of a chapter, before span-level analysis.

    `text` is the extracted plain text. `italic_ranges` records character
    offsets that were emphasised in the source markup -- an independent signal
    for inner monologue that only survives because ingestion is EPUB-based.
    """

    index: int
    block_type: BlockType
    text: str
    italic_ranges: list[tuple[int, int]] = Field(default_factory=list)
    # Populated only for SYSTEM_WINDOW blocks: the parsed key-value payload,
    # which is the highest-precision attribute source in the whole novel.
    system_fields: dict[str, str] = Field(default_factory=dict)


class Chapter(BaseModel):
    """One ingested chapter.

    `number` comes from the table of contents, never from the source filename:
    the RI export names Chapter 1 as `page-0.html`, and split chapters like
    45.1 have no filename representation at all.
    """

    novel_id: str
    number: float
    title: str
    source_href: str
    blocks: list[Block]

    @property
    def story_text(self) -> str:
        """Concatenated text of blocks that feed identity processing."""
        return "\n\n".join(b.text for b in self.blocks if b.block_type.is_story_content)


class Span(BaseModel):
    """A classified span within a chapter (docs/design/plans.md Section 6 Phase 1)."""

    id: str
    novel_id: str
    chapter: float
    block_index: int
    start: int
    end: int
    span_type: SpanType
    text: str
    speaker_self_id: str | None = None
    attribution_method: AttributionMethod = AttributionMethod.UNRESOLVED
    # Additional speakers for joint attribution ("X and Y both replied").
    co_speaker_self_ids: list[str] = Field(default_factory=list)
    # Delivery markers ("said calmly", "expressionless") override scene-level
    # sentiment at synthesis time. Non-negotiable #10.
    delivery_markers: list[str] = Field(default_factory=list)
    confidence: Confidence = 1.0

    @property
    def position(self) -> DiscoursePosition:
        return DiscoursePosition(chapter=int(self.chapter), offset=self.start)


# ---------------------------------------------------------------------------
# Narrative segmentation
# ---------------------------------------------------------------------------


class NarrativeSegment(BaseModel):
    """Maps a discourse span onto a story-time span (docs/design/plans.md Section 2.4).

    Default behaviour is one chapter -> one MAIN segment with
    `story_seq = chapter index`, which reduces the whole temporal apparatus to
    naive behaviour for linear novels. Non-linear segments are an override,
    applied only on high confidence: a missed flashback costs one temporal
    misattribution, while a false flashback costs that *plus* a spurious
    timeline that later facts get attached to.
    """

    id: str
    novel_id: str
    chapter_from: float
    offset_from: int
    chapter_to: float
    offset_to: int
    timeline_id: str = MAIN_TIMELINE
    story_seq_from: StoryPos
    story_seq_to: StoryPos
    segment_type: SegmentType = SegmentType.MAIN
    narrative_layer: NarrativeLayer = NarrativeLayer.MAIN
    canonicity: Canonicity = Canonicity.CANONICAL
    confidence: Confidence = 1.0
    #: Interpretive frame (replan Phase D). A row written before the column existed has none and is PRIMARY.
    frame_type: FrameType = FrameType.PRIMARY
    parent_segment_id: str | None = None
    #: How far an information frame (a divination, a rumour document) is to be trusted; None means unassessed.
    frame_reliability: float | None = None

    def contains(self, pos: DiscoursePosition) -> bool:
        lo = (self.chapter_from, self.offset_from)
        hi = (self.chapter_to, self.offset_to)
        return lo <= (float(pos.chapter), pos.offset) <= hi


class SceneState(BaseModel):
    """The shared, scene-level ground truth a panel/voice/etc. consumer reads
    as a floor, not a final answer -- local, per-beat detail may refine or
    override it without mutating the stored row (query-time override, not
    a write).

    Deliberately vocabulary-free: `location`, `crowd_mood` and
    `default_severity` are opaque tags a *consumer* defines an ordering/
    vocabulary for (e.g. the render pipeline's locale strings, or its
    condition-ladder tiers) -- this model does not know what a "crowd" or a
    "robe" is, matching `NarrativeSegment`'s own segment_type/layer being
    enums *consumers* interpret, not this module inventing genre concepts.
    """

    id: str
    novel_id: str
    segment_id: str
    location: str = ""
    crowd_mood: str | None = None
    default_severity: str = ""
    extra: dict[str, str] = Field(default_factory=dict)
    set_at_position: DiscoursePosition
    closed: bool = False


# ---------------------------------------------------------------------------
# Entities: self / persona
# ---------------------------------------------------------------------------


class Self(BaseModel):
    """A continuity of consciousness.

    Survives reincarnation, body-swap and disguise. Owns memory, relationships,
    roles and knowledge state -- never appearance.

    **`kind` is the exception to that description, and it is deliberate.**
    Phase 6 resolves every recurring *name* into a row here, and not every
    name denotes a person -- "the Gu Yue clan" and "the Spring Autumn Cicada"
    are real, retrievable, worth-resolving entities that are not continuities
    of consciousness. Deleting them was tried and over-deleted real content
    (see `mentions/runner.py::rejected`), so instead they are kept and
    *typed*, and `kind.is_person` is what stops them being cast a voice or
    drawn as a character. A row whose `kind` is not `SELF` is an entity that
    happens to live in this table, not a claim that a place has a mind.
    """

    id: str
    novel_id: str
    canonical_label: str
    first_attested_pos: DiscoursePosition
    prominence: Prominence = Prominence.INCIDENTAL
    notes: str = ""
    kind: TargetKind = TargetKind.SELF
    status: EntityStatus = EntityStatus.CONFIRMED
    merged_into: str | None = None


class Persona(BaseModel):
    """A physical embodiment.

    Owns appearance, age, attire and voice timbre. This is what image
    generation and TTS bind to.
    """

    id: str
    novel_id: str
    body_label: str
    first_attested_pos: DiscoursePosition
    notes: str = ""


class SelfPersonaBinding(BaseModel):
    """Which body a consciousness inhabits, over a story-time interval.

    Concurrent bindings for one self are legitimate and load-bearing: they are
    how clones, soul avatars and sustained parallel disguises are represented.
    Overlapping bindings from *different* selves onto one persona represent
    possession.
    """

    self_id: str
    persona_id: str
    timeline_id: str = MAIN_TIMELINE
    interval: FuzzyInterval
    learned_at_pos: DiscoursePosition
    observer_id: str
    truth_status: TruthStatus = TruthStatus.TRUE
    confidence: Confidence = 1.0


# ---------------------------------------------------------------------------
# Facts
# ---------------------------------------------------------------------------


class TemporalFact(BaseModel):
    """Fields shared by every time-and-observer-scoped assertion.

    `retracted_at` is *not* an interval end. An interval end says the fact was
    true and stopped; a retraction says it was never true and we were
    misinformed. Two different questions, two different fields, two different
    event types.
    """

    timeline_id: str = MAIN_TIMELINE
    interval: FuzzyInterval
    learned_at_pos: DiscoursePosition
    observer_id: str
    asserted_by: AssertedBy = AssertedBy.NARRATOR
    truth_status: TruthStatus = TruthStatus.TRUE
    retracted_at: DiscoursePosition | None = None
    evidence: str = ""
    confidence: Confidence = 1.0
    source_row_id: int | None = None

    @property
    def is_standing(self) -> bool:
        return self.retracted_at is None


class AliasBinding(TemporalFact):
    """A surface form bound to an entity over an interval.

    Alias -> target is one-to-many at any given time: "Elder", "Senior Brother"
    and "Young Master" are each held by many people simultaneously. The
    temporal index is therefore a candidate-set *filter*, not a resolver; it
    narrows the pool and contextual scoring decides.
    """

    alias: str
    alias_type: AliasType
    target_kind: TargetKind
    target_id: str
    status: AliasStatus = AliasStatus.CONFIRMED
    independent_confirmations: int = 1
    source_row_id: int | None = None
    #: Replan Phase E, all optional so every existing constructor keeps working. `designation_type` None means
    #: "derive from alias_type" (`effective_designation_type`); `audience_scope` None means everyone the observer is;
    #: `asserted_by_id` names who made the designation (an entity id), distinct from the coarse `asserted_by` kind.
    designation_type: DesignationType | None = None
    audience_scope: str | None = None
    asserted_by_id: str | None = None

    @property
    def effective_designation_type(self) -> DesignationType:
        return self.designation_type or designation_type_for(self.alias_type)

    @model_validator(mode="after")
    def _reject_generic_descriptors(self) -> SelfType:
        """Non-negotiable #4, enforced at the type level.

        Generic descriptors ("the innkeeper", "that woman") are scene-local and
        never enter the graph. Blocking construction here means no call site
        can persist one by accident.
        """
        if not self.alias_type.enters_graph:
            raise ValueError(
                f"{self.alias_type} may never be persisted as a binding "
                f"(alias={self.alias!r}); generic descriptors are scene-local only"
            )
        return self


class Attribute(TemporalFact):
    """A key-value property of a self or persona.

    Routing is by `target_kind`: appearance/age/attire on personas, role/status/
    knowledge on selves. Getting this wrong means a disguised character's
    reference image inherits their true face.
    """

    target_kind: TargetKind
    target_id: str
    key: str
    value: str
    attribute_certainty: AttributeCertainty = AttributeCertainty.ESTABLISHED
    provenance_tag: str = "text"
    source_row_id: int | None = None


class Relation(TemporalFact):
    """A typed relationship between two selves (never personas)."""

    src_self: str
    dst_self: str
    type: str
    source_row_id: int | None = None


class Office(BaseModel):
    """An institutional post or transferable title (`First Supreme Elder`)."""

    id: str
    novel_id: str
    name: str
    name_norm: str
    single_holder: bool = True
    faction_id: str | None = None
    notes: str = ""


class OfficeOccupancy(BaseModel):
    """Time-bounded occupancy linking an `Office` to a `Self` entity."""

    id: str
    novel_id: str
    office_id: str
    office_name: str = ""
    holder_self_id: str
    timeline_id: str = MAIN_TIMELINE
    valid_from: float = 0.0
    valid_until: float | None = None
    learned_at_pos: DiscoursePosition | None = None
    evidence: str = ""
    confidence: float = 0.9


class CannotLinkConstraint(BaseModel):
    """Explicit negative evidence forbidding merging two `Self` entities."""

    id: str
    novel_id: str
    self_a: str
    self_b: str
    reason: str
    hard: bool = True
    chapter: float | None = None
    confidence: float = 1.0
    evidence: str = ""


class MentionCandidateRecord(BaseModel):
    """Deferred or ambiguous candidate distribution retained across chapters."""

    mention_id: str
    novel_id: str
    chapter: float
    block_index: int = 0
    offset: int = 0
    surface: str
    mention_type: str = "unknown"
    candidates: list[dict[str, object]] = Field(default_factory=list)
    unresolved_probability: float = 1.0
    context: dict[str, object] = Field(default_factory=dict)
    status: Literal["provisional", "resolved", "abstained"] = "provisional"
    resolved_target_id: str | None = None


class ClaimSummary(BaseModel):
    """Attributed claim surfaced on `StateOfResult` with speaker and truth status."""

    key: str
    value: str
    truth_status: TruthStatus
    asserted_by: AssertedBy
    observer_id: str
    retracted_at: DiscoursePosition | None = None
    evidence: str = ""
    #: Set only for claims that came from the observation ledger (replan Phase C/D).
    claim_id: str = ""
    modality: str = ""
    frame_type: str = "PRIMARY"
    claim_truth: str = "UNRESOLVED"


class Mention(BaseModel):
    """One textual reference to an entity."""

    id: str
    novel_id: str
    segment_id: str
    chapter: float
    #: Character offset within the block. NOT comparable with a
    #: NarrativeSegment's offset_from/offset_to, which are block indices --
    #: conflating the two units silently mis-assigns mentions to timelines.
    offset: int
    text: str
    alias_type: AliasType
    span_type: SpanType
    reference_mode: ReferenceMode
    speaker_self_id: str | None = None
    target_kind: TargetKind | None = None
    target_id: str | None = None
    local_group_id: str | None = None
    confidence: Confidence = 1.0
    method: ResolutionMethod | None = None
    provenance: Provenance = Provenance.MACHINE
    #: Index of the containing block. Segments express their bounds in block
    #: indices, so this -- not `offset` -- is what timeline lookup must use.
    block_index: int = 0
    #: NER's own semantic label ("character"/"location"/"organization"),
    #: when the mention came from the LLM layer. `None` for mentions from the
    #: gazetteer or other sources that never had one to give. Not used to
    #: gate what enters the graph (see `mentions/runner.py`'s `rejected()`
    #: docstring on why a blunt kind filter over-deletes real entities like a
    #: clan name or a plot item) -- only to flag a newly-created `Self` for
    #: human review when it was founded mostly on non-character mentions.
    entity_label: str | None = None
    #: Detection provenance (2026-11-26, D69 hybrid detector). All nullable: a database written before these existed
    #: reads NULL, which means "not recorded", not "none". `end_offset` is block-relative like `offset`.
    end_offset: int | None = None
    #: `comparison_key(text)`, kept for lookup only. Normalisation never merges entities -- identity is the resolver's
    #: gate -- so two mentions sharing a key are candidates for the same entity, not the same entity.
    search_key: str | None = None
    #: Which layer produced the span: "llm:<model>", "heuristic", "hybrid" or "gazetteer".
    detector: str | None = None
    model_id: str | None = None
    model_version: str | None = None
    #: The detector's own raw score, deliberately separate from `confidence`, which is min(alias-type confidence,
    #: score) and so cannot be inverted back into what the detector said.
    ner_score: float | None = None
    #: JSON of the votes and route that accepted the span (hybrid) so a reviewer can see why it exists.
    evidence_json: str | None = None

    @property
    def position(self) -> DiscoursePosition:
        return DiscoursePosition(chapter=int(self.chapter), offset=self.offset)


class Observation(BaseModel):
    """Who learned which fact, and when."""

    observer_id: str
    fact_ref: str
    learned_at_pos: DiscoursePosition


# ---------------------------------------------------------------------------
# Event log
# ---------------------------------------------------------------------------


class ResolutionEvent(BaseModel):
    """One entry in the append-only log.

    `read_set_hash` records which graph facts the decision consulted. Cache
    invalidation is then a set intersection against the facts a later event
    changed, rather than a full reprocess.
    """

    id: str
    seq: int
    type: EventType
    payload: dict[str, object]
    cause_pos: DiscoursePosition
    read_set_hash: str = ""
    method: ResolutionMethod | None = None
    confidence: Confidence = 1.0


# ---------------------------------------------------------------------------
# Resolver intermediate products
# ---------------------------------------------------------------------------


class EvidenceVector(BaseModel):
    """Structured evidence for one (mention, candidate) pair.

    Deliberately a vector rather than a scalar similarity. Clustering on a
    single similarity score fails on this content in both directions: "Fang
    Yuan" and "Liu Guan Yi" share no surface form yet are one self, while two
    unrelated "Elder Wang"s share every character.

    `temporal_validity` is a filter rather than a scorer, and
    `first_attested_soft_prior` is deliberately weak so a late reveal can
    override it (docs/design/plans.md Section 4.4).
    """

    declaration_match: float = 0.0
    gazetteer_exact_match: float = 0.0
    surface_similarity: float = 0.0
    #: One name is the other with a leading house prefix dropped, sharing a
    #: two-or-more-token tail. Kept separate from `surface_similarity` because
    #: it is categorical and pre-filtered, while character-level similarity is
    #: gradual and scored — folding them into one field would let an ordinary
    #: high Jaro-Winkler score between two different names force a link.
    name_containment: float = 0.0
    context_embedding_similarity: float = 0.0
    speech_partner_compatibility: float = 0.0
    temporal_validity: float = 1.0
    co_presence_violation: float = 0.0
    audience_scope_compatibility: float = 0.0
    relationship_deictic_resolution: float = 0.0
    first_attested_soft_prior: float = 0.0

    def as_ordered_pairs(self) -> list[tuple[str, float]]:
        """Feature order is fixed so weights stay aligned across runs."""
        return [(name, getattr(self, name)) for name in FEATURE_ORDER]

    def as_list(self) -> list[float]:
        return [getattr(self, name) for name in FEATURE_ORDER]


FEATURE_ORDER: tuple[str, ...] = (
    "declaration_match",
    "gazetteer_exact_match",
    "name_containment",
    "surface_similarity",
    "context_embedding_similarity",
    "speech_partner_compatibility",
    "temporal_validity",
    "co_presence_violation",
    "audience_scope_compatibility",
    "relationship_deictic_resolution",
    "first_attested_soft_prior",
)

#: The features actually fed to the log-linear model.
#:
#: Deliberately five, not ten. Three of the original features were removed from
#: scoring because they are *decisions*, not evidence, and scoring them was the
#: direct cause of runaway over-merging:
#:
#: - `declaration_match` and `gazetteer_exact_match` are now hard pre-filters.
#:   As weighted features they drove probability to 0.96 on their own, and
#:   because an entity's alias set grows with every link, each wrong link made
#:   the next one easier. Self-reinforcing error.
#: - `co_presence_violation` is now a hard blocker. Two entities simultaneously
#:   present doing different things is one of the few near-certain negatives
#:   available; letting other features outvote it wastes that certainty.
#:
#: The remaining five are dense — they take meaningful values on most pairs —
#: so a weight fitted on a realistic number of gold instances is defensible.
#: The rejected ones are rare and high-weight, where "learned" would have meant
#: "hand-initialised with a few dozen examples of noise on top".
SCORED_FEATURES: tuple[str, ...] = (
    "surface_similarity",
    "context_embedding_similarity",
    "speech_partner_compatibility",
    "temporal_validity",
    "first_attested_soft_prior",
)


class Candidate(BaseModel):
    """A retrieved entity under consideration for a mention."""

    target_kind: TargetKind
    target_id: str
    label: str
    retrieval_score: float
    evidence: EvidenceVector = Field(default_factory=EvidenceVector)
    score: float = 0.0
    probability: float = 0.0


class ResolutionOutcome(BaseModel):
    """The gate's verdict for one local mention group."""

    group_id: str
    decision: Decision
    target_kind: TargetKind | None = None
    target_id: str | None = None
    probability: float = 0.0
    method: ResolutionMethod = ResolutionMethod.SCORED
    candidates: list[Candidate] = Field(default_factory=list)
    rationale: str = ""


class RefImageCandidate(BaseModel):
    """A candidate reference image found for a character, awaiting review.

    Deliberately inert on its own: nothing in generation reads this table.
    `selected=True` means a human (or, later, an explicit auto-select step
    that does not exist yet) has approved it as *worth looking at* for
    reference purposes -- it is still not conditioning for image generation
    until a separate, explicitly-enabled step wires it in. See HANDOFF
    4.47 on why an automatically-selected single reference image was pulled
    out of the render path in the first place; this table exists so that
    mistake is not repeated by re-adding auto-selection under a new name.
    """

    id: str
    novel_id: str
    self_id: str
    character_label: str
    source_url: str
    thumbnail_url: str = ""
    title: str = ""
    source_page: str = ""
    query: str = ""
    backend: str = ""
    found_at: float = 0.0
    user_uploaded: bool = False
    selected: bool = False
    #: Which body this candidate is for, when known -- `self_id` alone can't
    #: distinguish a reincarnation/transmigration self's bodies (Visual
    #: Rendering Track Phase 1d). Nullable: pre-existing rows and searches
    #: run before a body split is known genuinely don't have this yet.
    persona_id: str | None = None
    #: `persona/refimg_search.py::evaluate_candidate_quality`'s score,
    #: persisted instead of used transiently-only, so a stored candidate
    #: carries its own quality signal rather than losing it after search.
    quality_score: float | None = None
    #: The candidate's role ('sheet' | 'location' | None). Distinguishes a character
    #: reference sheet or location plate from general image search hits.
    role: str | None = None


class RefImageSelectionEvent(BaseModel):
    """One entry in a candidate's selection log: who touched it, and how.

    `actor` is "auto-search" for the search step that discovered a
    candidate, "user" for a human CLI override, or a note like
    "user:<name>" if the caller wants to record who. Append-only, same
    reasoning as `resolution_event`: a wrong selection made once should
    stay auditable rather than silently overwritten.
    """

    id: int | None = None
    novel_id: str
    self_id: str
    candidate_id: str
    action: str
    actor: str
    note: str = ""
    at: float = 0.0
    #: Same reconciliation as `RefImageCandidate.persona_id` -- nullable for
    #: the same reason (Visual Rendering Track Phase 1d).
    persona_id: str | None = None


# ---------------------------------------------------------------------------
# Pipeline run / provenance tracking
# ---------------------------------------------------------------------------


class PipelineRun(BaseModel):
    """One `echotales run` invocation (or a manually-chained stage sequence
    sharing a `run_id`).

    `run_id` is a stable, human-legible function of `(novel_id, timestamp,
    source_digest)` -- deliberately never a DB auto-increment id, per the
    project's explicit instruction that auto-increment row ids must never
    stand in for semantic identity (see `resolve/runner.py`'s self-id
    stability fix for the case this generalizes from).
    """

    run_id: str
    novel_id: str
    source_digest: str
    pipeline_version: str = ""
    config_json: str = "{}"
    model_versions_json: str = "{}"
    created_at: float = 0.0
    status: StageStatus = StageStatus.PENDING
    #: True only for a full build (`echotales run`, the `pipeline` job); every other job's row is bookkeeping.
    is_build: bool = False


class StageRun(BaseModel):
    """One stage invocation within a `PipelineRun`.

    `input_digest` is what makes resumability and cache invalidation real:
    a stage command checks for an existing `SUCCEEDED` `StageRun` with a
    matching `input_digest` before doing any work, mirroring the pattern
    `render/cache_key.py` already uses for individual panels, generalized to
    every stage.
    """

    stage_run_id: str
    run_id: str
    stage_name: str
    input_digest: str = ""
    output_digest: str = ""
    config_json: str = "{}"
    started_at: float = 0.0
    finished_at: float | None = None
    status: StageStatus = StageStatus.PENDING
    error_summary: str = ""
    #: Which prior stage_run(s) this one's input was actually read from --
    #: lets a later stage assert its input came from a specific completed
    #: run rather than "whatever happens to be in the DB right now".
    parent_stage_run_ids: list[str] = Field(default_factory=list)


class StageArtifact(BaseModel):
    """A pointer to what a `StageRun` produced.

    `path_or_ref` is a DB row-range descriptor, a manifest.jsonl path, or an
    image directory -- whatever the stage's real output already is; this
    table does not duplicate that output, only makes it queryable by
    provenance without recomputing a hash.
    """

    artifact_id: str
    stage_run_id: str
    kind: str
    path_or_ref: str
    content_digest: str = ""
    created_at: float = 0.0


class Job(BaseModel):
    """The HTTP-facing unit of work `webview_server.py`'s orchestration
    routes enqueue -- "what did I ask the server to do, and is it done."

    Distinct from `PipelineRun`/`StageRun`: those stay the pipeline-internal
    provenance record a job's execution writes into (via
    `pipeline_run.py::stage()`), reused as-is rather than duplicated. A job
    wraps exactly one call into one existing stage function (`ingest_novel`,
    `resolve_novel`, `render_panels`, ...), so `run_id` here is the
    `PipelineRun` that call's `StageRun` bookkeeping lands under.
    """

    job_id: str
    novel_id: str
    kind: str
    run_id: str = ""
    status: JobStatus = JobStatus.PENDING
    params_json: str = "{}"
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    error_summary: str = ""


class StateOfResult(BaseModel):
    """The answer to the central query.

    `certainty` is the aggregate over the facts that produced it, so callers
    can distinguish "we know this" from "this is the best reading available".
    """

    target_kind: TargetKind
    target_id: str
    timeline_id: str
    position: StoryPos
    observer_id: str
    aliases: list[str] = Field(default_factory=list)
    attributes: dict[str, str] = Field(default_factory=dict)
    relationships: list[tuple[str, str]] = Field(default_factory=list)
    persona_ids: list[str] = Field(default_factory=list)
    roles: list[str] = Field(default_factory=list)
    office_occupancy: list[OfficeOccupancy] = Field(default_factory=list)
    claims: list[ClaimSummary] = Field(default_factory=list)
    attribute_certainty: dict[str, AttributeCertainty] = Field(default_factory=dict)
    unresolved_references: list[str] = Field(default_factory=list)
    truth_status: TruthStatus = TruthStatus.TRUE
    certainty: Literal["CERTAIN", "PLAUSIBLE", "EXCLUDED"] = "CERTAIN"
    read_set: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Story Bible & Studio Review Models
# ---------------------------------------------------------------------------


class CharacterBibleEntry(BaseModel):
    """A character's active state at a given chapter."""

    self_id: str
    canonical_label: str
    active_persona_id: str
    active_outfit: str | None = None
    aliases: list[str] = Field(default_factory=list)
    voice_id: str | None = None
    attributes: dict[str, str] = Field(default_factory=dict)


class LocationBibleEntry(BaseModel):
    """A location's canonical appearance and ambience at a given chapter."""

    location_id: str
    canonical_name: str
    description: str = ""
    master_plate_path: str | None = None
    ambience_sound: str | None = None


class StoryBibleSnapshot(BaseModel):
    """A point-in-time snapshot of the Story Bible for a specific chapter."""

    novel_id: str
    chapter: float
    characters: dict[str, CharacterBibleEntry] = Field(default_factory=dict)
    locations: dict[str, LocationBibleEntry] = Field(default_factory=dict)
    relationships: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Owner-set rendering taste override for the novel; kept separate from extracted facts (Spec 12).
    style_override: str | None = None

    def resolve_alias(self, text: str) -> str | None:
        """Resolve a name mention or alias against the snapshot's character index."""
        cleaned = text.strip().lower()
        for self_id, char in self.characters.items():
            if char.canonical_label.strip().lower() == cleaned:
                return self_id
            for alias in char.aliases:
                if alias.strip().lower() == cleaned:
                    return self_id
        return None

    def get_character(self, self_id: str) -> CharacterBibleEntry | None:
        return self.characters.get(self_id)


class ReviewItem(BaseModel):
    """An item flagged for human review in the Studio queue."""

    id: str
    novel_id: str
    chapter: float
    kind: str
    message: str
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    resolved: bool = False
    resolution: str | None = None
    created_at: float = 0.0


class LocationPlate(BaseModel):
    """A master environmental background plate."""

    id: str
    novel_id: str
    location_id: str
    title: str = ""
    source_url: str
    angle: str = "establishing"
    time_of_day: str = "day"
    selected: bool = False
    is_approved: bool = False
    found_at: float = 0.0


class PersonaVersion(BaseModel):
    """A versioned persona visual state across serial chapters."""

    id: str
    novel_id: str
    self_id: str
    persona_id: str
    chapter_introduced: float
    shift_reason: str = "outfit_change"
    turnaround_sheet_path: str | None = None
    expression_sheet_path: str | None = None
    is_active: bool = True


class VoiceProfile(BaseModel):
    """Character voice profile assigned across episodes."""

    id: str
    novel_id: str
    self_id: str
    speaker_id: str
    gender: str = "neutral"
    age_group: str = "adult"
    pitch: float = 1.0
    speed: float = 1.0
    accent: str | None = None

