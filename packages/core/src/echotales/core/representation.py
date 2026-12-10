"""Core representation types for the narrative-intelligence replan (iteration 1, work package 3).

Everything here is additive: no existing model or table changes meaning. The
organising rule from docs/research/NARRATIVE_INTELLIGENCE_REPLAN.md is that
extraction output (ledger rows, hypotheses) is kept apart from canonical
state, so an identity decision made later never has to rewrite what was read.
"""

from __future__ import annotations

from echotales.core.enums import (
    Attitude,
    ClaimTruth,
    ContinuityKind,
    EdgeStatus,
    HypothesisStatus,
    Modality,
    ObservationKind,
    TargetKind,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import MAIN_TIMELINE, DiscoursePosition
from pydantic import BaseModel, Field, model_validator


class ArgumentRef(BaseModel):
    """One participant of an observation, by mention, never by entity id.

    Pointing at a mention is what lets a merge, split or revelation change who
    the participant *is* without touching the immutable ledger row (replan
    "Events must exist before identity is settled"). A literal covers
    arguments that are not entities (a quantity, a quoted string).
    """

    role: str
    mention_id: str | None = None
    literal: str | None = None

    @model_validator(mode="after")
    def _has_referent(self) -> ArgumentRef:
        if self.mention_id is None and self.literal is None:
            raise ValueError("an argument needs a mention_id or a literal")
        return self


class LedgerObservation(BaseModel):
    """A versioned extractor output with its source span and frame. Immutable once written."""

    id: str
    novel_id: str
    kind: ObservationKind
    chapter_from: float
    offset_from: int = 0
    chapter_to: float | None = None
    offset_to: int | None = None
    discourse_pos: DiscoursePosition
    frame_id: str | None = None
    predicate: str
    modality: Modality = Modality.ASSERTED
    extractor: str
    extractor_version: str
    confidence: float = 1.0
    evidence_hash: str = ""
    superseded_by: str | None = None
    arguments: list[ArgumentRef] = Field(default_factory=list)


class EventObservation(LedgerObservation):
    """Something that happened, as read; participants are mentions."""

    kind: ObservationKind = ObservationKind.EVENT


class ClaimObservation(LedgerObservation):
    """Someone said, believed or implied a proposition.

    `observer_scope` lists who may see the claim as a claim; empty means the
    reader only. Truth is not a field: it is derived from CLAIM_ASSERT and
    CLAIM_REFUTE events, because a refutation must append, never overwrite.
    """

    kind: ObservationKind = ObservationKind.CLAIM
    source_ref: str = ""
    applies_to: str = ""
    value: str = ""
    asserted_at: DiscoursePosition | None = None
    observer_scope: list[str] = Field(default_factory=list)


class ContinuityEdge(BaseModel):
    """A typed, timeline-scoped relation between two entities that is not an equality claim.

    Impersonation, possession and copying each say how two entities relate
    without saying they are one (replan "Identity is a graph of
    continuities"); collapsing them into a merge is the error this table
    exists to prevent.
    """

    kind: ContinuityKind
    src_id: str
    dst_id: str
    src_kind: TargetKind = TargetKind.SELF
    dst_kind: TargetKind = TargetKind.SELF
    timeline_id: str = MAIN_TIMELINE
    interval: FuzzyInterval = FuzzyInterval(from_lb=float("-inf"), from_ub=float("inf"), to_lb=float("-inf"), to_ub=float("inf"))
    learned_at_pos: DiscoursePosition = DiscoursePosition(chapter=0)
    evidence: str = ""
    status: EdgeStatus = EdgeStatus.ACTIVE
    confidence: float = 1.0
    source_row_id: int | None = None


#: Relation-key vocabulary for type/instance, ownership and control (replan "Type versus instance", Phase L). These
#: are `Relation.type` values, not new tables: an owner or a possessor is a relation between two selves like any
#: other, and keeping them there means `state_of` already scopes them by time and observer.
INSTANCE_OF = "INSTANCE_OF"
DERIVED_FROM = "DERIVED_FROM"
OWNED_BY = "OWNED_BY"
POSSESSED_BY = "POSSESSED_BY"
CONTROLLED_BY = "CONTROLLED_BY"
LOCATED_AT = "LOCATED_AT"
USED_IN = "USED_IN"
CREATED_BY = "CREATED_BY"
DESTROYED_AT = "DESTROYED_AT"

TYPE_INSTANCE_RELATION_KEYS: tuple[str, ...] = (
    INSTANCE_OF,
    DERIVED_FROM,
    OWNED_BY,
    POSSESSED_BY,
    CONTROLLED_BY,
    LOCATED_AT,
    USED_IN,
    CREATED_BY,
    DESTROYED_AT,
)

#: Active hypotheses kept per (kind, subject). The replan fixes k=3: more candidates than that is retrieval noise the
#: scorer should already have cut, and an unbounded list is how a hypothesis table turns into a second clustering.
HYPOTHESIS_TOP_K = 3


class Hypothesis(BaseModel):
    """A scored, revisable guess that `subject_id` is, or relates to, `candidate_id`. Never canonical by itself."""

    id: str
    novel_id: str
    kind: str
    subject_id: str
    candidate_id: str
    score: float
    status: HypothesisStatus = HypothesisStatus.ACTIVE
    support: list[str] = Field(default_factory=list)
    contradict: list[str] = Field(default_factory=list)
    dependency: list[str] = Field(default_factory=list)
    created_pos: DiscoursePosition = DiscoursePosition(chapter=0)
    revised_pos: DiscoursePosition | None = None


class EpistemicState(BaseModel):
    """Agent `agent_id` holds `attitude` toward the proposition `proposition_ref` from `learned_at` until `forgotten_at`.

    The proposition is a reference (a ledger observation id or a fact ref),
    not a copy, so what a character believes stays pointed at what was
    narrated without ever becoming a world fact. There is no constructor from
    reader knowledge: nothing here is derived from the reader's position.
    """

    agent_id: str
    attitude: Attitude
    proposition_ref: str
    learned_at: DiscoursePosition
    forgotten_at: DiscoursePosition | None = None
    interval: FuzzyInterval = FuzzyInterval(from_lb=float("-inf"), from_ub=float("inf"), to_lb=float("-inf"), to_ub=float("inf"))
    communicated_to: str | None = None
    evidence: str = ""
    source_row_id: int | None = None

    def holds_at(self, at: DiscoursePosition) -> bool:
        return self.learned_at <= at and (self.forgotten_at is None or at < self.forgotten_at)


class WorldRule(BaseModel):
    """IF antecedent THEN possibly consequent, within a scope and validity window (replan Phase M).

    A rule is a defeasible regularity read from exposition ("a Warden's
    oath cannot be broken"), not a fact and not an inference engine. It is
    evidence-backed through `source_claim_id`, bounded by `exceptions`, and
    carries a certainty so exposition is never treated as authoritative.
    """

    id: str
    novel_id: str
    antecedent: str
    consequent: str
    scope: str = ""
    interval: FuzzyInterval = FuzzyInterval(from_lb=float("-inf"), from_ub=float("inf"), to_lb=float("-inf"), to_ub=float("inf"))
    source_claim_id: str | None = None
    exceptions: list[str] = Field(default_factory=list)
    certainty: float = 0.5


def claim_projectable_to_world(modality: Modality, frame_type: str) -> bool:
    """Whether a claim may ever be proposed for world truth.

    A memory, dream, divination, letter or prediction is evidence that
    something was said in a frame, not that it holds in the primary world
    (replan "Narrative frame"). Even an ASSERTED claim only becomes a
    candidate; promotion still goes through a hypothesis gate.
    """
    return modality is Modality.ASSERTED and frame_type == "PRIMARY"


__all__ = [
    "CONTROLLED_BY",
    "CREATED_BY",
    "DERIVED_FROM",
    "DESTROYED_AT",
    "HYPOTHESIS_TOP_K",
    "INSTANCE_OF",
    "LOCATED_AT",
    "OWNED_BY",
    "POSSESSED_BY",
    "TYPE_INSTANCE_RELATION_KEYS",
    "USED_IN",
    "ArgumentRef",
    "ClaimObservation",
    "ClaimTruth",
    "ContinuityEdge",
    "EpistemicState",
    "EventObservation",
    "Hypothesis",
    "LedgerObservation",
    "WorldRule",
    "claim_projectable_to_world",
]
