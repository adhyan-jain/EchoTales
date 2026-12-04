"""Strict Pydantic v2 `SceneBreakdown` schema where every extracted fact carries verbatim evidence."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

Provenance = Literal["text", "later_canon", "designed"]


class ProvenanceFact(BaseModel):
    """Attribute/location/age/attire fact tagged with canonical provenance (`text | later_canon | designed`)."""

    value: str
    provenance: Provenance = "text"
    note: str = ""


class EvidenceSpan(BaseModel):
    """Verbatim anchor proving a claim appears in the scene text."""

    block_index: int = Field(..., ge=0, description="0-based block index inside the chapter.")
    quote: str = Field(..., min_length=1, description="Exact verbatim substring from blocks[block_index].")


class TimeSpec(BaseModel):
    """When the scene takes place in story time and relative to the prior scene."""

    story_time: str = Field(..., description="Concrete story time period or moment (e.g. 'night', '500 years earlier').")
    time_of_day: str = Field(default="unknown", description="Lighting/time-of-day cue ('dusk', 'night', 'morning', 'unknown').")
    relation_to_previous: str = Field(
        default="continuous",
        description="Temporal transition from previous scene ('continuous', 'flashback_past', 'simultaneous', 'time_skip', 'opening').",
    )
    evidence: EvidenceSpan


class LocationSpec(BaseModel):
    """Physical setting and visual atmosphere of the scene."""

    name: str = Field(..., description="Setting name (only named places or literal descriptive labels from text).")
    location_provenance: Provenance = "text"
    scale: str = Field(default="room_or_site", description="Scale: 'room_or_site' | 'building' | 'outdoor_landmark' | 'settlement' | 'abstract_space'.")
    parent_location: str | None = Field(default="", description="Enclosing location if stated (e.g. 'Gu Yue Village').")
    lighting_weather: str = Field(default="", description="Concrete visual lighting/weather stated in text.")
    visual_details: list[str] = Field(default_factory=list, description="Explicit physical scenery/props visible in the scene.")
    visual_facts: list[ProvenanceFact] = Field(default_factory=list, description="Visual/setting details with explicit provenance.")
    evidence: EvidenceSpan

    @model_validator(mode="after")
    def _sync_visual_facts(self) -> LocationSpec:
        if not self.visual_facts and self.visual_details:
            self.visual_facts = [ProvenanceFact(value=v, provenance="text") for v in self.visual_details]
        return self


class NamedParticipant(BaseModel):
    """A recurring/named character either physically present or only referenced in dialogue/narration."""

    entity_id: str = Field(..., description="Canonical snake_case ID or Store self_id (e.g. 'fang_yuan', 'gu_yue_bo').")
    label: str = Field(..., description="Canonical display name/title.")
    epoch: str = Field(default="default", description="Body/age epoch at this scene (e.g. 'body1_adult', 'body2_15yo', 'middle_aged').")
    epoch_provenance: Provenance = "text"
    age_fact: ProvenanceFact | None = None
    role_in_scene: str = Field(..., description="Concise dramatic role or action here.")
    entry_block: int = Field(..., ge=0, description="First block index where they appear/speak in this scene.")
    referenced_only: bool = Field(default=False, description="True if only mentioned/imagined, NOT physically present.")
    appearance_cues: list[str] = Field(default_factory=list, description="Explicit appearance/attire traits stated in this scene.")
    appearance_facts: list[ProvenanceFact] = Field(default_factory=list)
    attire_facts: list[ProvenanceFact] = Field(default_factory=list)
    evidence: EvidenceSpan

    @model_validator(mode="after")
    def _sync_appearance_facts(self) -> NamedParticipant:
        if not self.appearance_facts and self.appearance_cues:
            self.appearance_facts = [ProvenanceFact(value=v, provenance="text") for v in self.appearance_cues]
        return self


class GroupSpec(BaseModel):
    """An unnamed/collective group present in the scene with explicit size, composition, mood, and faction."""

    group_id: str = Field(..., description="Stable snake_case group identifier (e.g. 'besieging_factions', 'clan_elders').")
    label: str = Field(..., description="Group label.")
    size_min: int | None = Field(default=None, ge=1, description="Minimum integer size if bounded in text.")
    size_max: int | None = Field(default=None, ge=1, description="Maximum integer size if stated.")
    size_text: str = Field(default="unspecified", description="Size cue phrase ('over 10', 'crowd', 'two', etc.).")
    composition: str = Field(..., description="Who composes the group (ages, roles, mix).")
    moods: list[str] = Field(default_factory=list, description="Observable group emotions/reactions.")
    factions: list[str] = Field(default_factory=list, description="Named or stated factions/affiliations if any.")
    animacy: Literal["human", "beast_or_monster", "spirit_or_fable", "object"] = Field(
        default="human",
        description="Whether this collective consists of humans vs beasts/monsters/fable entities.",
    )
    attire_cues: list[str] = Field(default_factory=list, description="Explicit group wardrobe/armor cues.")
    attire_facts: list[ProvenanceFact] = Field(default_factory=list)
    evidence: EvidenceSpan

    @model_validator(mode="after")
    def _sync_attire_facts(self) -> GroupSpec:
        if not self.attire_facts and self.attire_cues:
            self.attire_facts = [ProvenanceFact(value=v, provenance="text") for v in self.attire_cues]
        elif self.attire_facts and not self.attire_cues:
            self.attire_cues = [f.value for f in self.attire_facts]
        return self


class SpeakerSlot(BaseModel):
    """An unnamed speaking individual linked to a collective group via `member_of`."""

    slot_id: str = Field(..., description="Stable unnamed speaker identifier (e.g. 'accuser_1', 'student_dissenter_2').")
    label: str = Field(..., description="Descriptive role label.")
    member_of: str | None = Field(default=None, description="GroupSpec.group_id this speaker belongs to, if any.")
    gender: Literal["male", "female", "unknown"] = "unknown"
    distinguishing_cue: str = Field(default="", description="Action, attire, or tone cue identifying this speaker.")
    cue_provenance: Provenance = "text"
    evidence: EvidenceSpan


class ParticipantBundle(BaseModel):
    """All named participants, collective groups, and unnamed speaker slots in a scene."""

    named: list[NamedParticipant] = Field(default_factory=list)
    groups: list[GroupSpec] = Field(default_factory=list)
    speaker_slots: list[SpeakerSlot] = Field(default_factory=list)


class Utterance(BaseModel):
    """Every quoted speech, inner thought, or read inscription in the scene."""

    line_id: str = Field(..., description="Canonical `{block_index}.{q_index}` identifier matching quotes.py.")
    block_index: int = Field(..., ge=0)
    q_index: int = Field(default=0, ge=0)
    text: str = Field(..., description="Verbatim spoken/thought text (without surrounding noise).")
    kind: Literal["speech", "thought", "inscription", "quote_in_narration"] = "speech"
    speaker_ref: str = Field(..., description="Named entity_id, SpeakerSlot.slot_id, 'GROUP:<group_id>', or 'NARRATOR'.")
    addressee_ref: str = Field(..., description="Target entity_id, slot_id, 'GROUP:<group_id>', 'SELF', or 'UNKNOWN'.")
    gender: Literal["male", "female", "unknown"] = "unknown"
    gender_evidence: EvidenceSpan | None = None
    tone: str = Field(default="neutral", description="Delivery emotion/tone.")
    evidence: EvidenceSpan

    @model_validator(mode="after")
    def _clear_unknown_gender_evidence(self) -> Utterance:
        if self.gender == "unknown":
            self.gender_evidence = None
        return self


class SpatialPlacement(BaseModel):
    """Where characters/groups are positioned or moving relative to setting landmarks."""

    subject_ref: str = Field(..., description="entity_id, slot_id, or group_id.")
    posture_or_action: str = Field(..., description="Pose or physical action ('kneeling', 'standing surrounded', 'at window').")
    position_relation: str = Field(..., description="Spatial relationship ('in front of', 'surrounding', 'behind', 'opposite').")
    relative_to: str = Field(..., description="Anchor object, landmark, or character.")
    evidence: EvidenceSpan


class BeatSpec(BaseModel):
    """Ordered dramatic beat within the scene (no fabricated events)."""

    beat_index: int = Field(..., ge=1)
    block_from: int = Field(..., ge=0)
    block_to: int = Field(..., ge=0)
    summary: str = Field(..., description="Concrete action/event summary.")
    narrative_layer: Literal["present", "past", "memory", "dream"] = Field(
        default="present",
        description="Beat-level temporal layer so brief reminiscences inside a present scene stay isolated.",
    )
    epoch_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Optional per-entity epoch override for this beat (e.g. {'fang_yuan': 'past_life_adult'}).",
    )
    reveal_withheld_until_block: int | None = Field(
        default=None,
        description="Block index where identity/fact is finally revealed if text deliberately withholds it earlier.",
    )
    evidence: EvidenceSpan


class ObjectState(BaseModel):
    """Significant physical or narrative object state, plus canon visibility constraints."""

    object_id: str = Field(..., description="Stable snake_case object ID.")
    name: str = Field(..., description="Object or artifact name.")
    holder_or_location: str = Field(..., description="Who holds it or where it is situated.")
    state_description: str = Field(..., description="Physical state or hidden/internal state.")
    later_canon_constraints: list[str] = Field(
        default_factory=list,
        description="Canon facts constraining how this object/entity must or must NOT be portrayed (e.g. internal-only).",
    )
    evidence: EvidenceSpan


class FigurativeSpan(BaseModel):
    """Non-literal simile, metaphor, idiom, or hyperbole that must NEVER be drawn as a literal physical prop."""

    span_text: str = Field(..., description="Exact figurative phrase from the prose.")
    device: Literal["simile", "metaphor", "idiom", "hyperbole"] = "simile"
    literal_subject: str = Field(..., description="What is actually present/happening physically.")
    non_literal_vehicle: str = Field(..., description="What is invoked figuratively ONLY (never draw physically).")
    why_not_physical: str = Field(default="figurative comparison only")
    evidence: EvidenceSpan


class MustNotShow(BaseModel):
    """Explicit visual/spoiler/literal-simile prohibition derived from the scene and canon constraints."""

    item: str = Field(..., description="Visual element, spoiler, offscreen body, or figurative prop forbidden in depiction.")
    reason: str
    applies_to_blocks: list[int] = Field(default_factory=list)
    evidence: EvidenceSpan


class ImpliedFact(BaseModel):
    """What the stated clues add up to, and what must stay implied (the clues are drawn, the conclusion is not)."""

    conclusion: str = Field(..., description="What the clues together imply, in plain words (e.g. 'a gunshot wound').")
    clues: list[str] = Field(default_factory=list, description="Stated visible clues that point to it.")
    show_instead: str = Field(default="", description="What can be drawn: the clues themselves, never the act.")
    keep_implied: str = Field(default="", description="The event or detail that must not be depicted.")
    evidence: EvidenceSpan


class ReviewFlag(BaseModel):
    """Non-blocking diagnostic raised when 3-sample voting disagrees or soft validation warns."""

    field: str
    severity: Literal["warning", "disagreement"] = "disagreement"
    message: str
    sample_variants: list[str] = Field(default_factory=list)


class SpeakerConstraintRule(BaseModel):
    """Constraint-based speaker gold specification for unattributed/chorus utterances."""

    line_id: str
    allowed_group_id: str | None = None
    chorus_only: bool = False
    forbidden_refs: list[str] = Field(default_factory=list)
    not_equal_lines: list[str] = Field(default_factory=list)


class SceneBreakdown(BaseModel):
    """Evidence-backed structured representation of a single novel scene (consumable by Census & Storyboard)."""

    schema_version: str = "1.0"
    novel_id: str
    chapter: float
    scene_id: str
    block_from: int = Field(..., ge=0)
    block_to: int = Field(..., ge=0)
    narrative_layer: Literal["past", "present", "dream", "memory", "mixed"] = "present"
    model_id: str = "manual_gold"

    time: TimeSpec
    location: LocationSpec
    participants: ParticipantBundle = Field(default_factory=ParticipantBundle)
    utterances: list[Utterance] = Field(default_factory=list)
    speaker_constraints: list[SpeakerConstraintRule] = Field(default_factory=list)
    spatial_layout: list[SpatialPlacement] = Field(default_factory=list)
    beats: list[BeatSpec] = Field(default_factory=list)
    object_states: list[ObjectState] = Field(default_factory=list)
    figurative_spans: list[FigurativeSpan] = Field(default_factory=list)
    must_not_show: list[MustNotShow] = Field(default_factory=list)
    implied_facts: list[ImpliedFact] = Field(default_factory=list)
    review_flags: list[ReviewFlag] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_block_bounds(self) -> SceneBreakdown:
        if self.block_to < self.block_from:
            raise ValueError(f"block_to ({self.block_to}) < block_from ({self.block_from})")
        return self
