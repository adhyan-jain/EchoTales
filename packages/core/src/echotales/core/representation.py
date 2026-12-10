"""Core representation types for the narrative-intelligence replan (iteration 1, work package 3).

Everything here is additive: no existing model or table changes meaning. The
organising rule from docs/research/NARRATIVE_INTELLIGENCE_REPLAN.md is that
extraction output (ledger rows, hypotheses) is kept apart from canonical
state, so an identity decision made later never has to rewrite what was read.
"""

from __future__ import annotations

from echotales.core.enums import ClaimTruth, Modality, ObservationKind
from echotales.core.models import DiscoursePosition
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


def claim_projectable_to_world(modality: Modality, frame_type: str) -> bool:
    """Whether a claim may ever be proposed for world truth.

    A memory, dream, divination, letter or prediction is evidence that
    something was said in a frame, not that it holds in the primary world
    (replan "Narrative frame"). Even an ASSERTED claim only becomes a
    candidate; promotion still goes through a hypothesis gate.
    """
    return modality is Modality.ASSERTED and frame_type == "PRIMARY"


__all__ = [
    "ArgumentRef",
    "ClaimObservation",
    "ClaimTruth",
    "EventObservation",
    "LedgerObservation",
    "claim_projectable_to_world",
]
