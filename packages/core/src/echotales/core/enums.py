"""Controlled vocabularies for the narrative knowledge graph.

Every value here is load-bearing. In particular see `EventType`, where `RETRACT`
and `CLOSE_INTERVAL` are deliberately distinct members: docs/design/plans.md Section 4.3 makes the
distinction non-negotiable, and collapsing them silently corrupts the graph.
"""

from __future__ import annotations

from enum import StrEnum


class TargetKind(StrEnum):
    """What a fact attaches to.

    Attributes route by kind: appearance/age/attire/voice-timbre belong to a
    PERSONA (the body that gets drawn and voiced); role/status/relationships/
    knowledge belong to a SELF (the continuity of consciousness).

    MOB_GROUP is neither: "a crowd of disciples" is not one continuity of
    consciousness and never becomes one, so it must never be minted as a
    `Self` the way an individual character is -- see
    `spans/scene.py::detect_mobs`, which deliberately never mints a `Mention`
    or entity row at all, only a scene-scoped descriptor for panel casting.
    This member exists so a future consumer (voice/persona casting) has a
    real value to tag a background element with, distinct from an unnamed
    individual (see `speakers/runner.py::_assign_anonymous_slots`, which is
    the anonymous-*individual* case and is unrelated to this one).
    """

    SELF = "SELF"
    PERSONA = "PERSONA"
    MOB_GROUP = "MOB_GROUP"

    #: Non-person entities. Phase 6 mints an entity row for every resolved
    #: name regardless of what it denotes, because a name is a name; these
    #: members are what stop a place or a plot item from then *behaving* like
    #: a character downstream (Section 10 item 5). Nothing is deleted -- "the Gu Yue
    #: clan" and "the Spring Autumn Cicada" are real, retrievable entities
    #: worth resolving, they simply must never be cast a speaking voice or
    #: drawn as a person. `is_person` is the check consumers should use.
    LOCATION = "LOCATION"
    ORGANIZATION = "ORGANIZATION"
    ITEM = "ITEM"
    #: A kind of being written like a name: LOTM's "Seer", "Beyonder",
    #: "Mystery Pryer" (Sequence names). "Seers" and "a Seer" show it is a
    #: class, not an individual (`resolve/class_nouns.py`).
    CATEGORY = "CATEGORY"
    #: A kind of thing rather than a thing: an office, a role, an organisation type, an object type, an
    #: ability or formula (replan "Type versus instance"). Instances point at it with INSTANCE_OF. Never a person,
    #: so casting and panel code, which gate on `is_person`, skip it without a change.
    ENTITY_TYPE = "ENTITY_TYPE"

    @property
    def is_person(self) -> bool:
        """Whether facts about appearance, voice and speech make sense here.

        The one question every downstream consumer (voice casting, panel
        casting, the review cast list) actually needs answered. `MOB_GROUP`
        is excluded deliberately: a crowd is people, but it is not *a*
        person, and it has no single voice or face to bind.
        """
        return self in (TargetKind.SELF, TargetKind.PERSONA)


class AliasType(StrEnum):
    """docs/design/plans.md Section 4.1.

    `GENERIC_DESCRIPTOR` is the important one: it is *not* a binding and must
    never reach the graph. Keeping it out eliminates the largest class of false
    matches and false title transfers.
    """

    RIGID_NAME = "RIGID_NAME"
    TRANSFERABLE_TITLE = "TRANSFERABLE_TITLE"
    RELATIONAL_DEICTIC = "RELATIONAL_DEICTIC"
    EPITHET = "EPITHET"
    PATHWAY_TITLE = "PATHWAY_TITLE"
    TAROT_TITLE = "TAROT_TITLE"
    GENERIC_DESCRIPTOR = "GENERIC_DESCRIPTOR"

    @property
    def enters_graph(self) -> bool:
        """Whether a binding of this type may be persisted. See non-negotiable #4."""
        return self is not AliasType.GENERIC_DESCRIPTOR

    @property
    def is_transfer_eligible(self) -> bool:
        """Whether this alias can move between holders over time."""
        return self in (
            AliasType.TRANSFERABLE_TITLE,
            AliasType.PATHWAY_TITLE,
            AliasType.TAROT_TITLE,
        )

    @property
    def is_speaker_relative(self) -> bool:
        """Whether resolution requires knowing who is speaking."""
        return self is AliasType.RELATIONAL_DEICTIC


class SpanType(StrEnum):
    """docs/design/plans.md Section 5. Drives both generation pipelines."""

    DIALOGUE = "DIALOGUE"
    NARRATION_ACTION = "NARRATION_ACTION"
    NARRATION_DESCRIPTION = "NARRATION_DESCRIPTION"
    NARRATION_EXPOSITION = "NARRATION_EXPOSITION"
    INNER_MONOLOGUE = "INNER_MONOLOGUE"
    CROWD_REACTION = "CROWD_REACTION"
    SYSTEM_WINDOW = "SYSTEM_WINDOW"
    NON_DIEGETIC = "NON_DIEGETIC"

    @property
    def is_spoken_aloud(self) -> bool:
        return self is SpanType.DIALOGUE

    @property
    def is_renderable_visually(self) -> bool:
        """NARRATION_EXPOSITION is kept in audio but skipped in panels."""
        return self in (
            SpanType.DIALOGUE,
            SpanType.NARRATION_ACTION,
            SpanType.NARRATION_DESCRIPTION,
        )


class ReferenceMode(StrEnum):
    """Whether a mention denotes someone physically in the scene.

    Only PRESENT characters get drawn in panels and only PRESENT characters
    count for voice-collision avoidance. Without this, a chapter that merely
    *names* nine characters produces a panel containing nine characters, most
    of them absent or dead.
    """

    PRESENT = "PRESENT"
    DIALOGUE_REFERENCE = "DIALOGUE_REFERENCE"
    NARRATOR_REFERENCE = "NARRATOR_REFERENCE"
    MEMORY_REFERENCE = "MEMORY_REFERENCE"
    INNER_THOUGHT_REFERENCE = "INNER_THOUGHT_REFERENCE"

    @property
    def is_physically_present(self) -> bool:
        return self is ReferenceMode.PRESENT


class TruthStatus(StrEnum):
    """docs/design/plans.md Section 4.3.

    FABRICATED means an identity invented wholesale rather than impersonating
    a real person -- Fang Yuan's "Wu Yi Hai" is fabricated, not a disguise
    *of* an existing Wu Yi Hai.
    """

    TRUE = "TRUE"
    CLAIMED = "CLAIMED"
    CONTESTED = "CONTESTED"
    FALSE = "FALSE"
    UNKNOWN = "UNKNOWN"
    FABRICATED = "FABRICATED"
    INFERRED = "INFERRED"


class AssertedBy(StrEnum):
    """Provenance of an assertion, used to weight and to filter."""

    NARRATOR = "NARRATOR"
    CHARACTER = "CHARACTER"
    RUMOUR = "RUMOUR"
    SYSTEM_WINDOW = "SYSTEM_WINDOW"
    INFERENCE = "INFERENCE"


class SegmentType(StrEnum):
    """docs/design/plans.md Section 2.4."""

    MAIN = "MAIN"
    FLASHBACK_OWN = "FLASHBACK_OWN"
    DREAM_OTHER = "DREAM_OTHER"
    VISION = "VISION"
    PROPHECY = "PROPHECY"
    HEARSAY = "HEARSAY"
    REGRESSION_PRIOR_LOOP = "REGRESSION_PRIOR_LOOP"
    ILLUSION = "ILLUSION"


class NarrativeLayer(StrEnum):
    """Generation-facing grouping: determines visual style and cast scoping."""

    MAIN = "MAIN"
    FLASHBACK_OWN = "FLASHBACK_OWN"
    DREAM_OTHER = "DREAM_OTHER"
    VISION = "VISION"
    PROPHECY = "PROPHECY"


class Canonicity(StrEnum):
    """VOIDED spans stay queryable for 'what did the reader believe then'."""

    CANONICAL = "CANONICAL"
    VOIDED = "VOIDED"
    DISPUTED = "DISPUTED"


class BlockType(StrEnum):
    """Phase 0 block-level classification (docs/design/plans.md Section 6 Phase 0)."""

    PROSE = "PROSE"
    DIALOGUE = "DIALOGUE"
    SYSTEM_WINDOW = "SYSTEM_WINDOW"
    AUTHOR_NOTE = "AUTHOR_NOTE"
    TRANSLATOR_NOTE = "TRANSLATOR_NOTE"
    NON_DIEGETIC = "NON_DIEGETIC"
    HEADING = "HEADING"

    @property
    def is_story_content(self) -> bool:
        """Whether this block feeds identity processing."""
        return self in (BlockType.PROSE, BlockType.DIALOGUE, BlockType.SYSTEM_WINDOW)


class EventType(StrEnum):
    """Append-only log vocabulary (docs/design/plans.md Section 5).

    RETRACT vs CLOSE_INTERVAL is the distinction that matters most:

    - CLOSE_INTERVAL -- "was true, then stopped being true" (title transferred)
    - RETRACT        -- "was NEVER true; we were misinformed" (impostor unmasked)
    """

    NEW_ENTITY = "new_entity"
    NEW_PERSONA = "new_persona"
    LINK = "link"
    MERGE = "merge"
    SPLIT = "split"
    REBIND = "rebind"
    RETRACT = "retract"
    CLOSE_INTERVAL = "close_interval"
    VOID_SPAN = "void_span"
    REMAP_SEGMENT = "remap_segment"
    PERSONA_BIND = "persona_bind"
    PERSONA_UNBIND = "persona_unbind"
    ATTRIBUTE_UPDATE = "attribute_update"
    RELATION_UPDATE = "relation_update"
    REPUTATION_SPREAD = "reputation_spread"
    TIME_SKIP = "time_skip"
    DEATH = "death"
    RESURRECTION = "resurrection"
    PROMOTE_ALIAS = "promote_alias"
    CANNOT_LINK = "cannot_link"
    OFFICE_ASSIGN = "office_assign"
    OFFICE_VACATE = "office_vacate"
    CLAIM_ASSERT = "claim_assert"
    CLAIM_REFUTE = "claim_refute"


class AliasStatus(StrEnum):
    """Firewall promotion state for an alias claim (EGIS Priority 3)."""

    OBSERVED = "observed"
    PROVISIONAL = "provisional"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    RETRACTED = "retracted"

    @property
    def is_gazetteer_eligible(self) -> bool:
        return self is AliasStatus.CONFIRMED


class EntityStatus(StrEnum):
    """Identity readiness state for a Self node."""

    CONFIRMED = "confirmed"
    PROVISIONAL = "provisional"
    MERGED = "merged"


class AttributeCertainty(StrEnum):
    """Epistemic status for entity attributes and visual dossier traits."""

    ESTABLISHED = "established"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
    DESIGNED = "designed"


class Decision(StrEnum):
    """Three-way gate output from the global resolver (docs/design/plans.md Section 6 Phase 6)."""

    LINK = "LINK"
    NEW = "NEW"
    DEFER = "DEFER"


class Prominence(StrEnum):
    """docs/design/plans.md Section 6 Phase 8. Determines generation budget per entity."""

    PRINCIPAL = "PRINCIPAL"
    RECURRING = "RECURRING"
    INCIDENTAL = "INCIDENTAL"


class Provenance(StrEnum):
    """Annotation provenance.

    The dataset is machine-generated (silver). Only HUMAN_VERIFIED records may
    back reported evaluation numbers -- scoring the resolver against its own
    output measures self-consistency, not accuracy.
    """

    MACHINE = "MACHINE"
    HUMAN_VERIFIED = "HUMAN_VERIFIED"
    HUMAN_AUTHORED = "HUMAN_AUTHORED"


class AttributionMethod(StrEnum):
    """Which tier of the speaker-attribution ladder produced an answer."""

    EXPLICIT = "EXPLICIT"
    PROXIMAL = "PROXIMAL"
    #: Legacy only -- the tier that produced this (`attribute_turn_taking`)
    #: was removed (Section 3.3, 2026-09-05): empirically wrong 82.9% of the
    #: time against RI ch1-59 (n=105), see `speakers/attribution.py`'s module
    #: docstring. Kept in the enum only so a span written before this change
    #: still deserialises; no code path produces this value anymore.
    TURN_TAKING = "TURN_TAKING"
    CONTEXTUAL_LLM = "CONTEXTUAL_LLM"
    JOINT = "JOINT"
    UNATTRIBUTED_CHORUS = "UNATTRIBUTED_CHORUS"
    POV_INFERRED = "POV_INFERRED"
    UNRESOLVED = "UNRESOLVED"
    #: A turn-taking guess assigned no real identity, only a locally-scoped
    #: "not the same speaker as the last line" slot -- see
    #: `speakers/runner.py::_assign_anonymous_slots`. Distinct from
    #: UNRESOLVED so a consumer can tell "genuinely nobody" from "some
    #: consistent nobody in particular."
    ANONYMOUS_SLOT = "ANONYMOUS_SLOT"
    #: A person assigned this speaker in the review queue (`corrections.py::_apply_reassign_speaker`). Not EXPLICIT:
    #: the regex ladder writes EXPLICIT at confidence 1.0 too, so neither field could tell a reviewer's decision
    #: from a regex hit, and a reader or speakers re-run overwrote the decision and re-queued the line.
    HUMAN = "HUMAN"
    #: The line names its own speaker ("I am Gu Yue Sou", "You can call me
    #: Scarter") -- `speakers/runner.py::_self_named`. Never overrides EXPLICIT.
    SELF_NAMING = "SELF_NAMING"
    #: An epithet speaker ("the clan head said") mapped to the named holder of
    #: that title at this position (`resolve/title_holders.py`).
    TITLE_HOLDER = "TITLE_HOLDER"
    #: A role-title speaker tag with no proper name attached ("the clan head
    #: instructed") -- see `speakers/attribution.py::attribute_epithet`.
    #: Distinct from ANONYMOUS_SLOT: the text itself names *who*, just by
    #: title rather than name, so this gets one stable id keyed by the title
    #: instead of a round-robin slot -- distinct from EXPLICIT too, since a
    #: title is never promoted into the entity graph the way a name is.
    EPITHET_SLOT = "EPITHET_SLOT"


class ResolutionMethod(StrEnum):
    """How an identity decision was reached. Feeds the escalation-ladder metric."""

    GAZETTEER_EXACT = "GAZETTEER_EXACT"
    DECLARATION = "DECLARATION"
    #: The two remaining hard pre-filter force-links. They are not
    #: `SCORED` -- they short-circuit the scorer exactly as the two above do
    #: -- and they are not gazetteer or declaration matches either. They exist
    #: because `by_method` reported 100% `SCORED` by construction until
    #: 2026-09-23 (EVOLUTION 4.77), which made the escalation-ladder metric
    #: unable to say anything, and folding these two into `SCORED` would have
    #: kept a smaller version of the same lie.
    NAME_CONTAINMENT = "NAME_CONTAINMENT"
    RELATIONAL_COPRESENCE = "RELATIONAL_COPRESENCE"
    SCORED = "SCORED"
    #: A title mention linked to the holder the text declares for that title
    #: elsewhere in the volume ("the clan head" in ch1, "clan leader Gu Yue Bo"
    #: from ch25 on) -- `resolve/title_holders.py`.
    TITLE_HOLDER = "TITLE_HOLDER"
    #: Pronoun attached to an existing Self from dialogue speaker/addressee or discourse salience
    #: (`anaphora/discourse.py`). Reversible by clearing the mention target; never writes alias_binding.
    PRONOUN_DISCOURSE = "PRONOUN_DISCOURSE"
    #: Pronoun attached to an existing Self from a checked external-coreference proposal promoted through
    #: `Store.promote_hypothesis` (`anaphora/proposal_checker.py`). Reversible (`retract_proposal_links`); never alias_binding.
    PRONOUN_PROPOSAL = "PRONOUN_PROPOSAL"
    #: Mention (pronoun, nominal or description) of a *provisional* chapter-scoped Self created from a checked
    #: external-coreference chain that mapped to no existing Self (`anaphora/provisional_chains.py`). Reversible
    #: (`retract_provisional_chains`); never alias_binding.
    PROPOSAL_CHAIN = "PROPOSAL_CHAIN"
    LLM_ADJUDICATED = "LLM_ADJUDICATED"
    DEFERRED_RERESOLVED = "DEFERRED_RERESOLVED"
    MANUAL = "MANUAL"


class Attitude(StrEnum):
    """An agent's propositional attitude (replan Phase K).

    Each is about what the *agent* holds, never about the world: a KNOWS row
    is "this character knows P", and neither it nor a BELIEVES row ever makes
    P true.
    """

    KNOWS = "KNOWS"
    BELIEVES = "BELIEVES"
    SUSPECTS = "SUSPECTS"
    INTENDS = "INTENDS"
    CLAIMS = "CLAIMS"
    COMMUNICATES = "COMMUNICATES"
    WITHHOLDS = "WITHHOLDS"
    LEARNS = "LEARNS"
    FORGETS = "FORGETS"

    @property
    def is_doxastic(self) -> bool:
        return self in (Attitude.KNOWS, Attitude.BELIEVES, Attitude.SUSPECTS)


class HypothesisStatus(StrEnum):
    """Lifecycle of an identity or role hypothesis (replan Phase I).

    A hypothesis is never canonical. PROMOTED means a gate wrote a canonical
    row from it and recorded why; REJECTED and SUPERSEDED keep the record so
    a later revelation can be repaired by dependency rather than re-run.
    """

    ACTIVE = "ACTIVE"
    PROMOTED = "PROMOTED"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class DesignationType(StrEnum):
    """What kind of designation a binding is (replan "An alias is not one thing").

    `AliasType` says how a surface form behaves for resolution; this says what
    the form *is*, which decides who may use it and who may know it. Both are
    kept: `designation_type_for` maps every AliasType here so an old row gets a
    deterministic answer without a rewrite.
    """

    NAME = "NAME"
    ORTHOGRAPHIC_VARIANT = "ORTHOGRAPHIC_VARIANT"
    TRANSLATION_VARIANT = "TRANSLATION_VARIANT"
    NICKNAME = "NICKNAME"
    KINSHIP_DESCRIPTION = "KINSHIP_DESCRIPTION"
    TITLE = "TITLE"
    OFFICE = "OFFICE"
    INHERITED_TITLE = "INHERITED_TITLE"
    PSEUDONYM = "PSEUDONYM"
    SECRET_IDENTITY = "SECRET_IDENTITY"
    FALSE_IDENTITY = "FALSE_IDENTITY"
    IMPERSONATION = "IMPERSONATION"
    PERFORMANCE_PERSONA = "PERFORMANCE_PERSONA"
    ACCOUNT_HANDLE = "ACCOUNT_HANDLE"
    BODY_NAME = "BODY_NAME"
    RITUAL_NAME = "RITUAL_NAME"
    GROUP_LABEL = "GROUP_LABEL"
    ANONYMOUS_SLOT = "ANONYMOUS_SLOT"
    TEMPORARY_DESCRIPTION = "TEMPORARY_DESCRIPTION"


#: Total over AliasType (a test enforces it). Deterministic so a pre-v5 row, which has no designation_type, reads
#: back the same on every run.
_DESIGNATION_FOR_ALIAS: dict[AliasType, DesignationType] = {
    AliasType.RIGID_NAME: DesignationType.NAME,
    AliasType.TRANSFERABLE_TITLE: DesignationType.TITLE,
    AliasType.RELATIONAL_DEICTIC: DesignationType.KINSHIP_DESCRIPTION,
    AliasType.EPITHET: DesignationType.NICKNAME,
    AliasType.PATHWAY_TITLE: DesignationType.TITLE,
    AliasType.TAROT_TITLE: DesignationType.TITLE,
    AliasType.GENERIC_DESCRIPTOR: DesignationType.TEMPORARY_DESCRIPTION,
}


def designation_type_for(alias_type: AliasType) -> DesignationType:
    return _DESIGNATION_FOR_ALIAS[alias_type]


class ContinuityKind(StrEnum):
    """Typed continuity between entities (replan "Identity is a graph of continuities").

    No member means "same entity". CONTINUITY_OF_SELF is the only one that
    comes near identity, and it is scoped to a timeline and an interval; a
    `merged_into` event is a different, stronger claim that these edges never
    make on their own.
    """

    CONTINUITY_OF_SELF = "CONTINUITY_OF_SELF"
    OCCUPIES_PERSONA = "OCCUPIES_PERSONA"
    ASSUMES_DESIGNATION = "ASSUMES_DESIGNATION"
    IMPERSONATES = "IMPERSONATES"
    SPLITS_INTO = "SPLITS_INTO"
    COPIES_MEMORY_FROM = "COPIES_MEMORY_FROM"
    COPIES_FROM = "COPIES_FROM"
    INHERITS_STATE_FROM = "INHERITS_STATE_FROM"
    REGRESSES_FROM = "REGRESSES_FROM"
    RECONSTRUCTED_FROM = "RECONSTRUCTED_FROM"
    CONTROLLED_BY = "CONTROLLED_BY"
    POSSESSED_BY = "POSSESSED_BY"
    POSSESSES_BODY = "POSSESSES_BODY"
    REPRESENTS = "REPRESENTS"

    @property
    def approaches_identity(self) -> bool:
        return self is ContinuityKind.CONTINUITY_OF_SELF


class EdgeStatus(StrEnum):
    PROPOSED = "PROPOSED"
    ACTIVE = "ACTIVE"
    RETRACTED = "RETRACTED"


class FrameType(StrEnum):
    """Interpretive frame of a stretch of text (replan "Narrative frame is as important as timeline").

    The union of the report's two lists. A statement inside any frame other
    than PRIMARY is evidence that something was thought, dreamed, written or
    foretold there; it is not world truth. Frames nest via
    `NarrativeSegment.parent_segment_id`.
    """

    PRIMARY = "PRIMARY"
    DIALOGUE = "DIALOGUE"
    THOUGHT = "THOUGHT"
    MEMORY = "MEMORY"
    DREAM = "DREAM"
    VISION = "VISION"
    DIVINATION = "DIVINATION"
    DOCUMENT = "DOCUMENT"
    LETTER = "LETTER"
    DIARY = "DIARY"
    RECORDED_SCENE = "RECORDED_SCENE"
    LEGEND = "LEGEND"
    EMBEDDED_STORY = "EMBEDDED_STORY"
    PREDICTION = "PREDICTION"
    HYPOTHETICAL = "HYPOTHETICAL"
    COUNTERFACTUAL = "COUNTERFACTUAL"
    SYSTEM_MESSAGE = "SYSTEM_MESSAGE"
    META_NARRATIVE = "META_NARRATIVE"
    ALTERNATE_WORLD = "ALTERNATE_WORLD"

    @property
    def projects_to_world(self) -> bool:
        """Only the primary frame can ever feed canonical world state."""
        return self is FrameType.PRIMARY


class ObservationKind(StrEnum):
    """What a ledger row records (replan section "Events must exist before identity is settled").

    STATE is the third kind so a stative assertion ("her hair was white") is
    ledgered the same way an event or a claim is, without becoming a fact.
    """

    EVENT = "EVENT"
    CLAIM = "CLAIM"
    STATE = "STATE"


class Modality(StrEnum):
    """How the text commits to a proposition (replan "Truth must be a layered object").

    Only ASSERTED can ever be a candidate for world truth; every other member
    says someone thought, feared, remembered, predicted or imagined it.
    """

    ASSERTED = "ASSERTED"
    BELIEVED = "BELIEVED"
    SUSPECTED = "SUSPECTED"
    REMEMBERED = "REMEMBERED"
    PREDICTED = "PREDICTED"
    COUNTERFACTUAL = "COUNTERFACTUAL"
    FICTION_IN_FRAME = "FICTION_IN_FRAME"


class ClaimTruth(StrEnum):
    """Claim verdict. Derived from the event log, never stored on the claim row."""

    SUPPORTED = "SUPPORTED"
    REFUTED = "REFUTED"
    UNRESOLVED = "UNRESOLVED"


# The observer whose knowledge-time equals the discourse position: the reader
# knows a fact the moment it is narrated.
OBSERVER_READER = "READER"

# The omniscient observer, used for evaluation and debugging. SYSTEM sees facts
# whose truth_status is FALSE, which no in-world observer may.
OBSERVER_SYSTEM = "SYSTEM"
