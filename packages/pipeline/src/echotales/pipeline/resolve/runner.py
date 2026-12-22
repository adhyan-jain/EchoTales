"""Phase 6 orchestration: incremental global resolution.

For each local mention group, in discourse order, ask: is this an existing
entity or someone new? Retrieve, score, gate, and either link, create, or
defer. Deferred cases are revisited at window boundaries, when the accumulated
evidence has grown.

Order is not an implementation detail. Processing strictly in discourse order
is what makes the knowledge-time axis meaningful: an entity profile at chapter
40 contains only what had been read by chapter 40, so a link made there cannot
be justified by evidence from chapter 190. Reveals reach backwards through the
event log instead.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from echotales.core.enums import (
    OBSERVER_READER,
    AliasStatus,
    AliasType,
    AssertedBy,
    Decision,
    EventType,
    Provenance,
    ResolutionMethod,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.loss_audit import record_interstage_loss
from echotales.core.models import (
    AliasBinding,
    Block,
    Candidate,
    DiscoursePosition,
    Mention,
    ResolutionEvent,
    ResolutionOutcome,
    Self,
)
from echotales.core.pipeline_run import PartialStageFailure
from echotales.core.readset import ReadSetRecorder, entity_ref
from echotales.core.store import Store, normalize_alias
from echotales.pipeline.config import Settings, get_settings
from echotales.pipeline.corrections import Correction, CorrectionLog, CorrectionType
from echotales.pipeline.ingest.normalize import comparison_key, display_label, strip_honorifics
from echotales.pipeline.llm import LLMRouter
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.resolve.adjudicate import AdjudicationRequest, adjudicate
from echotales.pipeline.resolve.detectors import run_detectors
from echotales.pipeline.resolve.evidence import (
    EvidenceContext,
    is_alias_firewall_confirmed,
    resolve_relational_target,
    score_evidence,
)
from echotales.pipeline.resolve.gate import ConformalGate, DeferredCase, DeferredQueue
from echotales.pipeline.resolve.negatives import (
    extract_chapter_negatives,
)
from echotales.pipeline.resolve.retrieve import CandidateRetriever
from echotales.pipeline.resolve.score import ScoringModel

log = logging.getLogger(__name__)

#: Characters of surrounding text supplied as evidence context.
_CONTEXT_WINDOW = 400

#: Section 5.1: alias types that never found a new entity on their own. A
#: relational deictic ("this one") always refers to someone named
#: elsewhere; a transferable title ("the clan head") names a *position*,
#: not an individual, and outlives whoever currently holds it -- minting an
#: entity from either mints a duplicate with no retrievable identity.
_NON_FOUNDING_ALIAS_TYPES = frozenset({AliasType.RELATIONAL_DEICTIC, AliasType.TRANSFERABLE_TITLE})

#: Section 2.2: fraction of a novel's entities with a raw-NULL `kind` column
#: (never positively typed, backfill included) above which the SELF default
#: is standing in for "unknown" often enough to be a pipeline gap, not
#: individually-fine unknowns. Calibrated against the real production RI
#: database (`data/archive/db/reverend-insanity-webview-working.db`), which sits at 78%
#: post-backfill and is HANDOFF-documented as spot-checked mostly-correct
#: (2/15 real gaps) -- so this warns well below that, but does not treat
#: RI's own current, known, partially-typed state as fatal.
_KIND_UNKNOWN_WARN_THRESHOLD = 0.30


def _can_found(mentions: list[Mention]) -> bool:
    return any(m.alias_type.enters_graph and m.alias_type not in _NON_FOUNDING_ALIAS_TYPES for m in mentions)


def _stable_entity_id(novel_id: str, label: str, position: DiscoursePosition) -> str:
    """Deterministic replacement for an in-process counter (Core Pipeline
    Hardening #9.1).

    Derived from `(novel_id, first alias surface, first discourse
    position)` -- a rerun over unchanged upstream input reprocesses mentions
    in the same discourse order and founds each entity on the same first
    mention, so this mints the same id every time. The prior counter
    (`self1`, `self2`, ...) did not: any two runs could silently permute
    which entity got which id, so a gold set or corrections log that
    hard-coded a self_id went stale on the next resolve without warning
    (HANDOFF's `generate_gold.py` note; `commands.py:153-161`'s own
    comment on the same problem). Deliberately not a DB auto-increment id,
    per the project's explicit rule that a row id must never stand in for
    semantic identity.
    """
    normalized = normalize_alias(label)
    key = f"{normalized}|{position.chapter}|{position.offset}"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:10]
    return f"{novel_id}:self:{digest}"


@dataclass(slots=True)
class ResolveReport:
    novel_id: str
    groups: int = 0
    linked: int = 0
    created: int = 0
    deferred: int = 0
    adjudicated: int = 0
    recovered_from_deferral: int = 0
    #: Deferred cases whose re-gating said LINK but whose link was NOT written
    #: (`apply_deferred_links=False`, the default). Before B1 (CHIMERA defect
    #: backlog) such cases were removed from the queue and counted as
    #: "recovered" while no mention was linked, which overstated resolution
    #: and understated `unresolved` (= queue length).
    regated_link_not_applied: int = 0
    unresolved: int = 0
    #: Groups that never used a naming mention, so could not found an entity.
    deictic_only: int = 0
    #: Deictic/title-only groups left unlinked on purpose (never review items): `deictic_only` plus queued
    #: cases whose every mention is non-founding.
    deliberately_deferred: int = 0
    #: Named groups still undecided at the end, each recorded as a `resolve_deferred` review item
    #: (non-negotiable 7: the escalation rate is a reported metric).
    escalated: int = 0
    review_items_closed: int = 0
    #: Open `merge_suggestion` review items after this run (likely-same-person pairs; nothing is merged for them).
    merge_suggestions: int = 0
    entities: int = 0
    contradictions: int = 0
    splits: int = 0
    contradiction_kinds: dict[str, int] = field(default_factory=dict)
    #: Entities typed as something other than a person (Section 10 item 5). Counted
    #: separately from `entities` rather than subtracted from it: they are
    #: real resolved entities, they just must never be cast a voice.
    by_kind: dict[str, int] = field(default_factory=dict)
    by_method: dict[str, int] = field(default_factory=dict)
    #: The resolution half of the gazetteer compounding curve (non-negotiable
    #: #8): window index -> method counts for the links made in that window.
    #: Only meaningful since the methods stopped being hardcoded to SCORED
    #: (EVOLUTION 4.77) -- before that every window read 100% SCORED and the
    #: curve was a flat line by construction.
    link_method_by_window: dict[int, dict[str, int]] = field(default_factory=dict)
    detector_hits: dict[str, int] = field(default_factory=dict)
    events: int = 0
    #: Section 2.2: entities whose raw `self_entity.kind` column is still
    #: NULL/empty after the unconditional backfill runs -- i.e. nobody has
    #: ever positively typed them, so `Store.get_self()`'s SELF default is
    #: standing in for "unknown," not "confirmed person." Kept distinct from
    #: `by_kind` (which only counts entities *positively* typed non-person):
    #: a novel can have zero `by_kind` entries and still be mostly untyped.
    kind_unknown: int = 0
    #: (mention, candidate) pairs written to `scoring_evidence`. Zero unless
    #: the run opted into `capture_evidence`.
    evidence_captured: int = 0

    @property
    def escalation_rate(self) -> float:
        return self.escalated / self.groups if self.groups else 0.0

    @property
    def defer_rate(self) -> float:
        return self.deferred / self.groups if self.groups else 0.0

    def gazetteer_hit_rate_by_window(self) -> list[tuple[int, float, int]]:
        """Share of each window's links settled by an exact gazetteer match.

        Returned with the window's link count, never the bare rate: an early
        window with four links at 100% is not evidence of compounding, and a
        rate shown without its denominator invites reading it as though it
        were.
        """
        out: list[tuple[int, float, int]] = []
        for window in sorted(self.link_method_by_window):
            counts = self.link_method_by_window[window]
            total = sum(counts.values())
            hits = counts.get(ResolutionMethod.GAZETTEER_EXACT.value, 0)
            out.append((window, hits / total if total else 0.0, total))
        return out

    @property
    def kind_unknown_fraction(self) -> float:
        return self.kind_unknown / self.entities if self.entities else 0.0

    def summary(self) -> str:
        methods = ", ".join(f"{k}={v}" for k, v in sorted(self.by_method.items())) or "none"
        detectors = (
            ", ".join(f"{k}={v}" for k, v in sorted(self.detector_hits.items())) or "none"
        )
        non_person = ", ".join(f"{k}={v}" for k, v in sorted(self.by_kind.items())) or "none"
        curve = self.gazetteer_hit_rate_by_window()
        compounding = (
            "  gazetteer share of links by window: "
            + " ".join(f"w{w}={rate:.0%}(n={n})" for w, rate, n in curve)
            + "\n"
            if curve
            else ""
        )
        kind_line = (
            f"  kind coverage: {self.entities - self.kind_unknown:,}/{self.entities:,} typed "
            f"({self.kind_unknown:,} unknown, {self.kind_unknown_fraction:.0%}) "
            f"{'-- SEE WARNING ABOVE' if self.kind_unknown_fraction > _KIND_UNKNOWN_WARN_THRESHOLD else ''}\n"
        )
        return (
            # First line is all `echotales run` prints without --verbose, so the escalation count lives here too.
            f"{self.novel_id}: {self.groups:,} groups -> {self.entities:,} entities, "
            f"{self.escalated:,} escalated to review ({self.escalation_rate:.2%})\n"
            f"  linked={self.linked:,}  created={self.created:,}  "
            f"deferred={self.deferred:,} ({self.defer_rate:.1%})  "
            f"recovered={self.recovered_from_deferral:,}  "
            f"regated-link-not-applied={self.regated_link_not_applied:,}  unresolved={self.unresolved:,}\n"
            f"  deictic-only groups (no entity created): {self.deictic_only:,}\n"
            f"  escalation: {self.groups:,} groups seen, {self.linked:,} linked, {self.created:,} new, "
            f"{self.deliberately_deferred:,} deliberately deferred, {self.escalated:,} escalated to review "
            f"({self.escalation_rate:.2%}), {self.review_items_closed:,} stale item(s) closed\n"
            f"  non-person entities (not voice-cast): {non_person}\n"
            f"{kind_line}"
            f"  methods: {methods}\n"
            f"  detectors: {detectors}\n"
            f"  contradictions: {self.contradictions} -> {self.splits} split(s)\n"
            f"{compounding}"
            f"  events logged: {self.events:,}"
        )


def _context_for(
    mention: Mention,
    chapter_text: str,
    *,
    chapter_blocks: Sequence[Block] | None = None,
) -> str:
    """Text around a mention, anchored at ``(block_index, offset)`` when available.

    Previously used ``chapter_text.find(mention.text)`` unconditionally, which
    always jumped to the first occurrence in the chapter instead of the mention's
    actual block position.
    """
    centre = -1
    if chapter_blocks is not None and 0 <= mention.block_index < len(chapter_blocks):
        cursor = 0
        for idx, blk in enumerate(chapter_blocks):
            if not blk.block_type.is_story_content:
                continue
            if idx == mention.block_index:
                centre = cursor + max(0, mention.offset)
                break
            cursor += len(blk.text) + 2  # matches Chapter.story_text "\n\n" join
    if centre < 0 or centre >= len(chapter_text):
        centre = chapter_text.find(mention.text)
        if centre < 0:
            record_interstage_loss(
                "resolve.context",
                dropped_fields=["mention_local_context"],
                reason=f"mention {mention.text!r} not located at block {mention.block_index}; fell back to chapter head",
                kind="fallback",
                context={"chapter": mention.chapter, "block_index": mention.block_index},
            )
            return chapter_text[:_CONTEXT_WINDOW]
    lo = max(0, centre - _CONTEXT_WINDOW // 2)
    return chapter_text[lo : lo + _CONTEXT_WINDOW]


def _given_name_first(novel_id: str) -> bool:
    """`name_order = "given_first"` in sources.toml; family-first otherwise,
    including when the config or the novel's entry is absent (tests)."""
    from echotales.pipeline.ingest.sources import load_sources

    try:
        source = load_sources().get(novel_id)
    except (FileNotFoundError, OSError, ValueError):
        return False
    return source is not None and source.name_order == "given_first"


class GlobalResolver:
    """Incremental entity resolution with evidence accumulation.

    Explicitly not clustering (non-negotiable #1): each mention group is
    resolved against the entities established so far, and the decision is
    recorded as an event with the evidence that produced it.
    """

    def __init__(
        self,
        novel_id: str,
        store: Store,
        *,
        lexicon: Lexicon | None = None,
        model: ScoringModel | None = None,
        gate: ConformalGate | None = None,
        router: LLMRouter | None = None,
        settings: Settings | None = None,
        corrections_log: CorrectionLog | None = None,
        apply_deferred_links: bool = False,
    ) -> None:
        self.novel_id = novel_id
        #: B1: when False (default) a re-gated LINK on a deferred case is only
        #: tallied (`regated_link_not_applied`) and the case stays queued;
        #: when True the link is written to the group's mentions.
        self.apply_deferred_links = apply_deferred_links
        self.store = store
        self.lexicon = lexicon or Lexicon()
        self.model = model or ScoringModel()
        self.settings = settings or get_settings()
        self.gate = gate or ConformalGate(alpha=self.settings.conformal_alpha)
        self.router = router
        self.retriever = CandidateRetriever()
        self.queue = DeferredQueue(store=store, novel_id=novel_id)
        self.report = ResolveReport(novel_id=novel_id)
        self.given_name_first = _given_name_first(novel_id)
        #: Guards against the one collision case stable ids can't rule out
        #: on their own -- two distinct founding mentions sharing an
        #: identical (normalized label, discourse position) key. Resolved
        #: by a deterministic suffix (see `_create_entity`), not a random
        #: one, so the collision -- and its resolution -- reproduce
        #: identically across reruns of the same input.
        self._minted_entity_ids: set[str] = set()
        #: When set, a newly-created entity founded mostly on mentions NER
        #: itself labeled "location"/"organization" rather than "character"
        #: gets an automatic review flag -- see `_maybe_flag_non_character`.
        #: `None` by default so every existing caller keeps today's behaviour.
        self.corrections_log = corrections_log

    def _ambiguous_tokens(self) -> frozenset[str]:
        """Name components shared by two or more entities seen so far.

        Feeds `normalize.name_containment`'s single-token case (Section 4.15's
        `Dokja`/`Kim Dokja` gap): a token that only ever appears in one
        entity's aliases identifies that entity specifically (a given name);
        one that recurs across several is a bare surname or title and must
        not merge unrelated people on its own (Section 4.5). Maintained by the
        retriever as aliases are added, not rebuilt per call.
        """
        return self.retriever.ambiguous_tokens()

    # ---- entity lifecycle ---------------------------------------------

    #: NER's own label vocabulary -> the entity kind it implies. "character"
    #: is absent on purpose: it maps to the `TargetKind.SELF` default, and
    #: listing it would invite a caller to treat this dict as exhaustive.
    _KIND_BY_LABEL: ClassVar[dict[str, TargetKind]] = {
        "location": TargetKind.LOCATION,
        "organization": TargetKind.ORGANIZATION,
        "item": TargetKind.ITEM,
    }

    def _entity_kind(self, founding_mentions: list[Mention]) -> TargetKind:
        """Type a new entity from the NER labels its founding mentions carry.

        **Unanimous, not majority**, and identical in spirit to
        `_maybe_flag_non_character`: any mention NER did call "character" is
        enough to stay a person. A wrong `SELF` costs a spurious row in the
        cast list (visible, correctable); a wrong `LOCATION` silently removes
        a real character from voice casting and panel casting at once, which
        is both worse and much harder to notice.
        """
        labels = [m.entity_label for m in founding_mentions if m.entity_label]
        if not labels or any(label == "character" for label in labels):
            return TargetKind.SELF
        kinds = {self._KIND_BY_LABEL.get(label) for label in labels}
        if len(kinds) == 1 and (only := kinds.pop()) is not None:
            return only
        return TargetKind.SELF

    def _create_entity(
        self, mention: Mention, label: str, kind: TargetKind = TargetKind.SELF
    ) -> str:
        target_id = _stable_entity_id(self.novel_id, label, mention.position)
        suffix = 2
        base_id = target_id
        while target_id in self._minted_entity_ids:
            target_id = f"{base_id}-{suffix}"
            suffix += 1
        self._minted_entity_ids.add(target_id)
        self.store.add_self(
            Self(
                id=target_id,
                novel_id=self.novel_id,
                canonical_label=label,
                first_attested_pos=mention.position,
                kind=kind,
            )
        )
        self.report.created += 1
        if kind is not TargetKind.SELF:
            self.report.by_kind[kind.value] = self.report.by_kind.get(kind.value, 0) + 1
        return target_id

    def _maybe_flag_non_character(
        self, target_id: str, label: str, founding_mentions: list[Mention]
    ) -> None:
        """Auto-flag an entity founded entirely on non-"character" NER labels.

        Not a filter -- see `mentions/runner.py`'s `rejected()` docstring on
        why a blunt kind filter over-deletes real entities like a clan name
        or a central plot item, which this project has already been burned
        by once. This only leaves a review note on entities that would
        otherwise silently join the voice-cast list as if they were people.
        Unanimous rather than majority: any mention NER did call "character"
        is enough signal to stay quiet rather than risk a false flag.
        """
        if self.corrections_log is None:
            return
        labels = [m.entity_label for m in founding_mentions if m.entity_label]
        if not labels or any(label_name == "character" for label_name in labels):
            return
        if not all(label_name in ("location", "organization") for label_name in labels):
            return
        kind = labels[0] if len(set(labels)) == 1 else "/".join(sorted(set(labels)))
        self.corrections_log.add(
            Correction(
                novel_id=self.novel_id,
                type=CorrectionType.FLAG,
                payload={
                    "span_id": None,
                    "target_id": target_id,
                    "note": (
                        f"Auto-flagged: every founding mention of {label!r} was NER-labeled "
                        f"{kind!r}, not 'character' -- likely a location/organization rather "
                        f"than a person. Review before it's treated as a voice-cast character."
                    ),
                    "source": "agent:pipeline",
                },
            )
        )

    def _bind_alias(
        self,
        mention: Mention,
        target_id: str,
        *,
        truth_status: TruthStatus = TruthStatus.TRUE,
        asserted_by: AssertedBy = AssertedBy.NARRATOR,
        evidence: str = "",
        confidence: float = 1.0,
    ) -> None:
        """Persist an alias binding.

        Generic descriptors are rejected by `AliasBinding` itself, so nothing
        here needs to remember the rule.
        """
        # Speaker/possessor-relative deictics ("his wife", "my dear", "Master") must
        # resolve relationally per utterance, never enter global alias_binding tables.
        if not mention.alias_type.enters_graph or mention.alias_type.is_speaker_relative:
            return
        profile = self.retriever.profiles.get(target_id)
        key = comparison_key(mention.text)
        ctx_count = len(profile.confirmation_contexts.get(key, set())) if (profile and key) else 1
        confirmed = is_alias_firewall_confirmed(
            ctx_count,
            explicit_declaration=(truth_status is TruthStatus.TRUE and asserted_by is AssertedBy.NARRATOR and mention.method is ResolutionMethod.DECLARATION),
        )
        # Rigid proper names seen unambiguously at entity founding stay confirmed;
        # transferable/non-declaration/shared hypotheses enter PROVISIONAL until
        # confirmed across >=2 independent contexts or promoted.
        if (mention.alias_type is AliasType.RIGID_NAME and truth_status is TruthStatus.TRUE and ctx_count >= 1) or (confirmed and truth_status is TruthStatus.TRUE):
            alias_status = AliasStatus.CONFIRMED
        else:
            alias_status = AliasStatus.PROVISIONAL

        self.store.add_alias_binding(
            self.novel_id,
            AliasBinding(
                alias=mention.text,
                alias_type=mention.alias_type,
                target_kind=TargetKind.SELF,
                target_id=target_id,
                interval=FuzzyInterval.open_ended(
                    mention.chapter, last_evidence=mention.chapter
                ),
                learned_at_pos=mention.position,
                observer_id=OBSERVER_READER,
                asserted_by=asserted_by,
                truth_status=truth_status,
                evidence=evidence[:200],
                confidence=confidence,
                status=alias_status,
                independent_confirmations=max(1, ctx_count),
            ),
        )

    def _log(
        self,
        event_type: EventType,
        mention: Mention,
        payload: dict[str, object],
        *,
        method: ResolutionMethod | None = None,
        confidence: float = 1.0,
        read_set: list[str] | None = None,
    ) -> None:
        recorder = ReadSetRecorder()
        recorder.record_many(read_set or [])
        self.store.append_event(
            ResolutionEvent(
                id=f"{self.novel_id}:{mention.id}:{event_type.value}:{self.store.next_seq()}",
                seq=self.store.next_seq(),
                type=event_type,
                payload=payload,
                cause_pos=mention.position,
                read_set_hash=recorder.digest,
                method=method,
                confidence=confidence,
            )
        )
        self.report.events += 1

    # ---- the decision ---------------------------------------------------

    def resolve_group(
        self,
        mentions: list[Mention],
        chapter_text: str,
        *,
        co_present: frozenset[str] = frozenset(),
        speaker: str | None = None,
        chapter_blocks: Sequence[Block] | None = None,
    ) -> ResolutionOutcome:
        """Resolve one local mention group."""
        # Query with the group's strongest mention, not its first. RI ch93's
        # group ["grandfather", "Gu Yue Chi Lian"] was retrieved and scored as
        # "grandfather" (p=0.074), so the rigid full name of an existing
        # entity minted a second Gu Yue Chi Lian instead of an exact link.
        head = max(mentions, key=lambda m: (m.alias_type is AliasType.RIGID_NAME, len(m.text.split())))
        label = display_label(m.text for m in mentions)
        context = _context_for(head, chapter_text, chapter_blocks=chapter_blocks)

        # Standalone generic descriptors / pronouns ("he", "she", "his", "a man") have
        # no global name identity and cannot found entities; leave them unresolved for
        # chapter-local coreference (E1) rather than scoring against global alias lists.
        if all(m.alias_type is AliasType.GENERIC_DESCRIPTOR for m in mentions):
            self.report.deictic_only += 1
            return ResolutionOutcome(
                group_id=head.local_group_id or head.id,
                decision=Decision.DEFER,
                candidates=[],
                rationale="generic descriptor/pronoun left for local coreference resolution",
            )

        # Two-step relational resolution + office/cannot-link context extraction
        relation_target_id: str | None = None
        if head.alias_type is AliasType.RELATIONAL_DEICTIC and head.evidence_json:
            try:
                ev_meta = json.loads(head.evidence_json)
            except ValueError:
                ev_meta = {}
            rel_head = str(ev_meta.get("relation_head") or "").strip()
            poss_surf = str(ev_meta.get("possessor") or "").strip()
            if rel_head:
                poss_id: str | None = None
                if poss_surf.casefold() in ("my", "myself") and speaker:
                    poss_id = speaker
                elif poss_surf:
                    # Find nearest prior resolved entity in this chapter whose surface or gender fits possessor
                    ch_mentions = self.store.get_mentions(self.novel_id, head.chapter)
                    preceding = [
                        m for m in ch_mentions
                        if m.target_id and (m.block_index, m.offset) < (head.block_index, head.offset)
                    ]
                    if poss_surf.casefold().endswith(("'s", "’s")):
                        poss_name = poss_surf[:-2].casefold()
                        for pm in reversed(preceding):
                            if poss_name in pm.text.casefold():
                                poss_id = pm.target_id
                                break
                    if poss_id is None and preceding:
                        poss_id = preceding[-1].target_id
                if poss_id:
                    relation_target_id = resolve_relational_target(
                        self.store, poss_id, rel_head, position=head.chapter
                    )

        office_holder_ids: set[str] = set()
        if head.alias_type is AliasType.TRANSFERABLE_TITLE:
            knowledge_pos = DiscoursePosition(chapter=int(head.chapter), offset=head.block_index)
            for off in self.store.list_offices(self.novel_id):
                if off.name_norm in head.text.casefold() or head.text.casefold() in off.name_norm:
                    for occ in self.store.get_office_holders(
                        self.novel_id, off.id, position=head.chapter, knowledge_pos=knowledge_pos
                    ):
                        office_holder_ids.add(occ.holder_self_id)

        # Hard cannot-link exclusion:
        # 1) Never link this group to `cid` if any mention already in `mentions` targets `other` with cannot_link(cid, other).
        # 2) Never merge across an explicit cannot_link when two entities appear in the same group/alias cluster.
        in_group_ids = {m.target_id for m in mentions if m.target_id}
        blocked_ids: set[str] = set()
        for gid in in_group_ids:
            for cl in self.store.get_cannot_links_for_self(self.novel_id, gid, hard_only=True):
                other = cl.self_b if cl.self_a == gid else cl.self_a
                if other != gid:
                    blocked_ids.add(other)

        candidates = [
            c
            for c in self.retriever.retrieve(head.text, context)
            if c.target_id not in blocked_ids
        ]
        seen_cids = {c.target_id for c in candidates}
        for oid in office_holder_ids:
            if oid not in blocked_ids and oid not in seen_cids:
                prof = self.retriever.profiles.get(oid)
                if prof is not None:
                    candidates.insert(
                        0,
                        Candidate(
                            target_kind=prof.target_kind,
                            target_id=oid,
                            label=prof.label,
                            retrieval_score=0.90,
                        ),
                    )
                    seen_cids.add(oid)
        if relation_target_id and relation_target_id not in blocked_ids and relation_target_id not in seen_cids:
            prof = self.retriever.profiles.get(relation_target_id)
            if prof is not None:
                candidates.insert(
                    0,
                    Candidate(
                        target_kind=prof.target_kind,
                        target_id=relation_target_id,
                        label=prof.label,
                        retrieval_score=0.95,
                    ),
                )

        # Section 5.1: a title/relational mention never resolves through
        # surface similarity -- "the clan head" and "Fang Yuan" share no
        # tokens, so `retrieve()` above cannot surface the right candidate
        # no matter how it's tuned (confirmed empirically, Section 1.2's
        # recall@k gate: 0% retrieval on TRANSFERABLE_TITLE/
        # RELATIONAL_DEICTIC). Widen the candidate list instead with every
        # already-resolved entity this chapter has established as
        # physically present -- relationship context, not surface text, is
        # the query for these alias types.
        sole_copresent_target_id: str | None = None
        if head.reference_mode.is_physically_present and any(
            m.alias_type in (AliasType.RELATIONAL_DEICTIC, AliasType.TRANSFERABLE_TITLE)
            for m in mentions
        ):
            ch_present_ms = [
                m for m in self.store.get_mentions(self.novel_id, head.chapter)
                if m.reference_mode.is_physically_present
                and m.target_id is not None
                and abs(m.block_index - head.block_index) <= 1
                and (m.block_index != head.block_index or abs(m.offset - head.offset) <= 800)
            ]
            local_present_ids = {m.target_id for m in ch_present_ms if m.target_id is not None}
            seen_ids = {c.target_id for c in candidates}
            for profile in self.retriever.profiles.values():
                if (
                    (profile.target_id in local_present_ids or profile.label in co_present)
                    and profile.target_id in local_present_ids
                    and profile.target_id not in seen_ids
                ):
                    candidates.append(
                        Candidate(
                            target_kind=profile.target_kind,
                            target_id=profile.target_id,
                            label=profile.label,
                            retrieval_score=0.0,
                        )
                    )
                    seen_ids.add(profile.target_id)
            copresent = [c for c in candidates if c.target_id in local_present_ids]
            # Exactly one local co-present candidate, never a tie and never from an unrelated
            # distant scene or dialogue-only reference.
            if len(copresent) == 1:
                sole_copresent_target_id = copresent[0].target_id

        ctx = EvidenceContext(
            context=context,
            co_present=co_present,
            speaker=speaker,
            sole_copresent_target_id=sole_copresent_target_id,
            lexicon=self.lexicon,
            ambiguous_tokens=self._ambiguous_tokens(),
                given_name_first=self.given_name_first,
                shared_alias_keys=self.retriever.shared_alias_keys(),
        )
        for candidate in candidates:
            prof = self.retriever.profiles.get(candidate.target_id)
            hard_cl = candidate.target_id in blocked_ids
            # Check firewall: an alias key owned solely by provisional/single-context hypothesis cannot FORCE_LINK
            head_key = comparison_key(head.text)
            alias_ok = True
            if prof is not None and head_key and head_key in prof.alias_keys:
                alias_ok = bool(head_key in prof.confirmed_alias_keys or not prof.provisional_aliases)
            cand_ctx = EvidenceContext(
                context=ctx.context,
                co_present=ctx.co_present,
                speaker=ctx.speaker,
                sole_copresent_target_id=ctx.sole_copresent_target_id,
                lexicon=ctx.lexicon,
                ambiguous_tokens=ctx.ambiguous_tokens,
                given_name_first=ctx.given_name_first,
                shared_alias_keys=ctx.shared_alias_keys,
                alias_confirmed=alias_ok,
                hard_cannot_link=hard_cl,
                relation_target_self_id=relation_target_id,
            )
            candidate.evidence = score_evidence(head, candidate, prof, cand_ctx)
        candidates = self.model.score_candidates(candidates)

        gated = self.gate.decide(candidates)
        decision, best, rationale = gated.decision, gated.candidate, gated.rationale
        group_id = head.local_group_id or head.id

        # Ambiguous title/honorific-led shared surname ("Lord Vane" when >= 2 distinct
        # Vanes already exist) must defer into the candidate queue rather than minting
        # a spurious third entity.
        head_key_shared = comparison_key(head.text)
        has_title_prefix = strip_honorifics(head.text).strip() != head.text.strip()
        if (
            decision is Decision.NEW
            and has_title_prefix
            and head_key_shared
            and head_key_shared in self.retriever.shared_alias_keys()
            and len(candidates) >= 2
        ):
            decision = Decision.DEFER
            rationale = "ambiguous title+surname shared across multiple existing entities"

        if decision is Decision.DEFER:
            self.queue.add(
                DeferredCase(
                    group_id=group_id,
                    chapter=head.chapter,
                    surface=head.text,
                    context=context,
                    candidates=candidates,
                    reason=rationale,
                    block_index=head.block_index,
                    offset=head.offset,
                    mention_type=head.alias_type.value,
                )
            )
            self.report.deferred += 1
            return ResolutionOutcome(
                group_id=group_id,
                decision=Decision.DEFER,
                candidates=candidates,
                rationale=rationale,
            )

        if decision is Decision.LINK and best is not None:
            # `gated.method`, not a hardcoded SCORED: a gazetteer or
            # declaration force-link never reached the scorer, and claiming
            # otherwise is what made `by_method` 100% SCORED by construction.
            self._apply_link(
                mentions, best.target_id, context, gated.method, rationale=rationale
            )
            return ResolutionOutcome(
                group_id=group_id,
                decision=Decision.LINK,
                target_kind=TargetKind.SELF,
                target_id=best.target_id,
                probability=best.probability,
                method=gated.method,
                candidates=candidates,
                rationale=rationale,
            )

        # A group that never once said a name cannot found an entity. "sir",
        # "Grandpa", "this one" refer to someone who is named elsewhere, and
        # (Section 5.1) so does a bare title like "the clan head" -- the
        # position outlives whoever holds it, so a title-only group minting
        # its own entity would found a person keyed to a role, not an
        # individual, and orphan it the moment the title changes hands.
        # Minting an entity here creates a duplicate of a real character
        # *and* an entity with no retrievable identity either way. Leaving
        # it unresolved is the honest outcome — the sole-co-present-
        # candidate path above may still bind it; anaphora or a later
        # window may too.
        if not _can_found(mentions):
            self.report.deictic_only += 1
            return ResolutionOutcome(
                group_id=group_id,
                decision=Decision.DEFER,
                candidates=candidates,
                rationale="deictic/title-only group: no naming mention to found an entity on",
            )

        # Minted from the group's *first* mention, as before: the id is
        # position-derived, and speaker spans and personas refer to it.
        target_id = self._create_entity(mentions[0], label, self._entity_kind(mentions))
        self._maybe_flag_non_character(target_id, label, mentions)
        self._apply_link(
            mentions, target_id, context, gated.method, new=True, rationale=rationale
        )
        return ResolutionOutcome(
            group_id=group_id,
            decision=Decision.NEW,
            target_kind=TargetKind.SELF,
            target_id=target_id,
            method=gated.method,
            candidates=candidates,
            rationale=rationale,
        )

    def _apply_link(
        self,
        mentions: list[Mention],
        target_id: str,
        context: str,
        method: ResolutionMethod,
        *,
        new: bool = False,
        rationale: str = "",
    ) -> None:
        head = mentions[0]
        label = display_label(m.text for m in mentions)

        ambiguous = self._ambiguous_tokens()
        for mention in mentions:
            mention.target_kind = TargetKind.SELF
            mention.target_id = target_id
            mention.method = method
            is_single_ambig = (
                len(mention.text.split()) == 1
                and comparison_key(mention.text) in ambiguous
            )
            confirmed_here = bool(
                new
                or method in (ResolutionMethod.DECLARATION, ResolutionMethod.GAZETTEER_EXACT)
                or (mention.alias_type is AliasType.RIGID_NAME and not is_single_ambig)
            )
            self.retriever.observe(
                target_id,
                mention.text,
                context,
                mention.chapter,
                label=label,
                confirmed=confirmed_here,
            )
            self._bind_alias(mention, target_id, evidence=context[:120])

        self.store.add_mentions(mentions)
        if not new:
            self.report.linked += 1
        self.report.by_method[method.value] = self.report.by_method.get(method.value, 0) + 1
        # Same tally, bucketed by window, so the compounding claim can be read
        # as a curve rather than a single volume-wide average that hides
        # whether anything actually changed as reading proceeded.
        window = int(head.chapter // max(1, self.settings.window_size))
        bucket = self.report.link_method_by_window.setdefault(window, {})
        bucket[method.value] = bucket.get(method.value, 0) + 1
        # `rationale` into the event payload: `payload` is already a
        # free-form JSON column, so this needs no schema change, and without
        # it the gate's own explanation of a link exists only in memory --
        # `ResolutionOutcome` is never persisted anywhere.
        payload: dict[str, object] = {
            "target_id": target_id,
            "label": label,
            "mentions": len(mentions),
        }
        if rationale:
            payload["rationale"] = rationale
        self._log(
            EventType.NEW_ENTITY if new else EventType.LINK,
            head,
            payload,
            method=method,
            read_set=[entity_ref(TargetKind.SELF, target_id)],
        )

    # ---- deferred re-resolution -------------------------------------------

    def retry_deferred(self) -> int:
        """Re-resolve deferred cases against accumulated evidence.

        This is what makes deferral worth its cost: a case that was ambiguous
        at chapter 40 is often trivial by chapter 90, because the gazetteer has
        grown and the entity profiles carry far more context.
        """
        recovered = 0
        for case in self.queue.pop_ready():
            candidates = self.retriever.retrieve(case.surface, case.context)
            if not candidates:
                continue
            ctx = EvidenceContext(
                context=case.context,
                lexicon=self.lexicon,
                ambiguous_tokens=self._ambiguous_tokens(),
                given_name_first=self.given_name_first,
                shared_alias_keys=self.retriever.shared_alias_keys(),
            )
            for candidate in candidates:
                candidate.evidence = score_evidence(
                    _synthetic_mention(case), candidate,
                    self.retriever.profiles.get(candidate.target_id), ctx,
                )
            candidates = self.model.score_candidates(candidates)
            regated = self.gate.decide(candidates)
            decision, best = regated.decision, regated.candidate
            if decision is Decision.LINK and best is not None:
                if not self.apply_deferred_links:
                    # B1: never claim a recovery that wrote nothing. The case
                    # stays queued (so `unresolved` is honest) and the
                    # would-be link is only counted.
                    self.report.regated_link_not_applied += 1
                    continue
                group = [
                    m for m in self.store.get_mentions(self.novel_id, case.chapter)
                    if (m.local_group_id or m.id) == case.group_id and m.target_id is None
                ]
                if not group:
                    self.report.regated_link_not_applied += 1
                    continue
                self._apply_link(
                    group, best.target_id, case.context, ResolutionMethod.DEFERRED_RERESOLVED,
                    rationale=regated.rationale,
                )
                self.queue.remove(case)
                recovered += 1
                self.report.recovered_from_deferral += 1
        return recovered

    def adjudicate_remaining(self) -> int:
        """Send exhausted deferrals to the LLM.

        Only reached after re-resolution has failed repeatedly, which keeps the
        expensive tier on the cases that genuinely need it.
        """
        if self.router is None:
            return 0
        count = 0
        for case in self.queue.exhausted():
            if case.group_id.startswith("contradiction:"):
                continue
            try:
                outcome = adjudicate(
                    AdjudicationRequest(
                        group_id=case.group_id,
                        surface=case.surface,
                        context=case.context,
                        chapter=case.chapter,
                        candidates=case.candidates,
                    ),
                    self.router,
                    self.retriever.profiles,
                    self.model,
                    novel_id=self.novel_id,
                )
            except Exception as exc:  # a failed call must escalate the case, never abort the run
                log.warning("adjudication failed for %r: %s", case.surface, exc)
                case.adjudication = f"adjudicator failed: {exc}"
                continue
            count += 1
            self.report.adjudicated += 1
            # The verdict was counted and the case dropped but never written: the mentions stayed unlinked and
            # unrecorded. Apply it through the gate's own path, or leave the case for review.
            if outcome.decision is Decision.DEFER or not self._apply_adjudicated(case, outcome):
                case.adjudication = outcome.rationale or "adjudicator did not decide"
        return count

    def _case_mentions(self, case: DeferredCase) -> list[Mention]:
        return [
            m for m in self.store.get_mentions(self.novel_id, case.chapter)
            if (m.local_group_id or m.id) == case.group_id and m.target_id is None
        ]

    def _apply_adjudicated(self, case: DeferredCase, outcome: ResolutionOutcome) -> bool:
        group = self._case_mentions(case)
        if not group:
            return False
        context = case.context
        if outcome.decision is Decision.LINK and outcome.target_id:
            self._apply_link(
                group, outcome.target_id, context, ResolutionMethod.LLM_ADJUDICATED, rationale=outcome.rationale
            )
        elif outcome.decision is Decision.NEW and _can_found(group):
            label = display_label(m.text for m in group)
            target_id = self._create_entity(group[0], label, self._entity_kind(group))
            self._maybe_flag_non_character(target_id, label, group)
            self._apply_link(
                group, target_id, context, ResolutionMethod.LLM_ADJUDICATED, new=True, rationale=outcome.rationale
            )
        else:
            return False
        self.queue.remove(case)
        return True

    def record_deferrals(self) -> None:
        """Turn every case still undecided at the end of the run into a review item (or a deliberate deferral)."""
        from echotales.pipeline.resolve import review

        live: set[str] = set()
        for case in self.queue.cases():
            if case.group_id.startswith("contradiction:"):
                continue  # about a committed link, not an unlinked mention
            open_ms = self._case_mentions(case)
            if not open_ms:
                continue  # linked since (title holders, transmigration, a human)
            if not _can_found(open_ms):
                self.report.deliberately_deferred += 1
                continue
            item = review.build_item(
                self.novel_id, case, open_ms,
                link_threshold=self.gate.link_threshold, new_threshold=self.gate.new_threshold,
            )
            live.add(item.id)
            review.upsert(self.store, item, self.store.get_review_item(item.id))
        self.report.deliberately_deferred += self.report.deictic_only
        self.report.escalated = len(live)
        self.report.review_items_closed = review.close_stale(self.store, self.novel_id, live)
        # Pairs the gate never saw (a nickname, a title with a surname) as suggestions; never applied (decision 9).
        from echotales.pipeline.resolve import merge_suggest

        self.report.merge_suggestions = merge_suggest.sync(self.store, self.novel_id)

    # ---- contradiction sweep -----------------------------------------------

    def sweep_contradictions(self, *, window: int = 0) -> int:
        # A window boundary is exactly the point Section 4.2 nominates for clearing
        # the retriever's cached prominence ranking: enough mentions have
        # accumulated since the last rebuild that the drift it tolerates is
        # worth discarding.
        self.retriever.refresh_prominent()
        """Re-check committed links against evidence accumulated since.

        The gazetteer compounds wrong decisions as readily as right ones: a bad
        link adds a surface form, the automaton then exact-matches it forever,
        and the pre-filter force-links on it. Nothing in the forward pass can
        undo that, so this backward pass exists.

        Affected entities are returned to the deferred queue rather than being
        repaired here — the detector proposes, adjudication disposes.
        """
        from echotales.pipeline.resolve.contradiction import sweep

        found, report = sweep(
            self.novel_id, self.store, self.retriever.profiles, window=window
        )
        self.report.contradictions += report.contradictions
        self.report.splits += report.splits_emitted
        for kind, count in report.by_kind.items():
            self.report.contradiction_kinds[kind] = (
                self.report.contradiction_kinds.get(kind, 0) + count
            )

        for contradiction in found:
            profile = self.retriever.profiles.get(contradiction.target_id)
            if profile is None:
                continue
            self.queue.add(
                DeferredCase(
                    group_id=f"contradiction:{contradiction.target_id}:{window}",
                    chapter=profile.last_chapter,
                    surface=contradiction.surfaces[0] if contradiction.surfaces else profile.label,
                    context=" ".join(
                        t for t, _ in profile.context_terms.most_common(40)
                    ),
                    reason=f"{contradiction.kind.value}: {contradiction.detail}",
                )
            )
        return report.splits_emitted

    # ---- detectors ---------------------------------------------------------

    def run_detectors_on(self, text: str, mention: Mention) -> None:
        """Emit events for transfers, deceptions, reveals, deaths, reputation."""
        for hit in run_detectors(text, self.lexicon):
            self.report.detector_hits[hit.kind.value] = (
                self.report.detector_hits.get(hit.kind.value, 0) + 1
            )
            self._log(
                hit.event_type,
                mention,
                {
                    "detector": hit.kind.value,
                    "subject": hit.subject,
                    "object": hit.object,
                    "evidence": hit.evidence[:160],
                    "truth_status": hit.truth_status.value if hit.truth_status else None,
                },
                confidence=hit.confidence,
            )


def _synthetic_mention(case: DeferredCase) -> Mention:
    """Rebuild a mention stand-in for re-scoring a deferred case."""
    from echotales.core.enums import ReferenceMode, SpanType

    return Mention(
        id=case.group_id,
        novel_id="",
        segment_id="",
        chapter=case.chapter,
        offset=0,
        text=case.surface,
        alias_type=AliasType.RIGID_NAME,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )


class CanonicalRewipeBlocked(RuntimeError):
    """Raised when `resolve_novel` would wipe existing resolution state on a
    registered canonical DB (`data/canonical_dbs.json`) without
    `force_rewipe=True`. Core Pipeline Hardening #6: nothing previously
    stopped a scratch/experimental invocation from silently destroying
    `data/db/*.db` -- the run of record -- since the startup
    DELETE ran unconditionally."""


def resolve_novel(
    novel_id: str,
    store: Store,
    *,
    lexicon: Lexicon | None = None,
    model: ScoringModel | None = None,
    gate: ConformalGate | None = None,
    router: LLMRouter | None = None,
    settings: Settings | None = None,
    use_llm: bool = False,
    commit_every: int = 10,
    corrections_log: CorrectionLog | None = None,
    strict_kind_check: bool = False,
    force_rewipe: bool = False,
    capture_evidence: bool = False,
    evidence_run_tag: str = "",
    apply_deferred_links: bool = False,
    chapters: object | None = None,
    prefix_volume_passes: bool = False,
    causal_titles: bool = False,
) -> ResolveReport:
    """Run global resolution over a whole novel, in discourse order.

    `capture_evidence` writes every scored (mention, candidate) pair to the
    `scoring_evidence` table so an ablation can re-score it rather than
    re-resolving the volume (EVOLUTION 4.78). Off by default: RI alone
    produces tens of thousands of rows, and a production resolve should not
    pay for an evaluation artifact nobody asked for.
    """
    # Whether a title tells people apart depends on whether the name is a family name; the book's own mentions say
    # which, and every stage must compare names the same way (decision of 2026-10-31).
    from echotales.pipeline.ingest.normalize import refresh_family_tokens

    refresh_family_tokens(store, novel_id)
    existing_entities = store.conn.execute(
        "SELECT COUNT(*) AS n FROM self_entity WHERE novel_id=?", (novel_id,)
    ).fetchone()["n"]
    if store.is_canonical and existing_entities and not force_rewipe:
        raise CanonicalRewipeBlocked(
            f"resolve_novel({novel_id!r}) would wipe {existing_entities} existing"
            f" self_entity rows on canonical DB {store.path!r} (registered in"
            " data/canonical_dbs.json). Pass force_rewipe=True (CLI:"
            " --force-rewipe) if this is intentional -- a canonical DB is the"
            " run of record and a silent full-rewipe here has previously been"
            " the accidental-destruction failure mode this guard exists to stop."
        )

    # What a person made survives the rebuild below. The corrections log marks a correction applied once and never
    # replays it, so a manual entity wiped here is gone while the log still says applied, and every HUMAN speaker or
    # retargeted mention pointing at it dangles.
    manual_entities = [e for e in store.all_selves(novel_id) if e.id.startswith(f"{novel_id}:manual:")]
    human_mentions = [
        m for m in store.get_mentions(novel_id) if m.provenance is Provenance.HUMAN_AUTHORED and m.target_id
    ]

    # Prevent UNIQUE constraint violations by clearing existing resolution state for this novel
    store.conn.execute("DELETE FROM resolution_event WHERE id LIKE ?", (f"{novel_id}:%",))
    store.conn.execute("DELETE FROM alias_binding WHERE novel_id=?", (novel_id,))
    store.conn.execute("DELETE FROM self_entity WHERE novel_id=?", (novel_id,))
    store.conn.execute("DELETE FROM self_persona_binding WHERE self_id LIKE ?", (f"{novel_id}:%",))
    store.conn.execute("UPDATE mention SET target_kind=NULL, target_id=NULL, method=NULL WHERE novel_id=?", (novel_id,))
    for entity in manual_entities:
        store.add_self(entity)
    store.conn.commit()

    cfg = settings or get_settings()
    resolver = GlobalResolver(
        novel_id,
        store,
        lexicon=lexicon,
        model=model,
        gate=gate,
        router=router if use_llm else None,
        settings=cfg,
        corrections_log=corrections_log,
        apply_deferred_links=apply_deferred_links,
    )

    # Core Pipeline Hardening #9.7: the per-chapter loop body previously had
    # no exception handling at all -- an unhandled LLM/scoring failure
    # aborted the run, and whatever was written since the last commit_every
    # boundary was silently left in an uncommitted, unreachable state (never
    # persisted, never explicitly discarded either). `last_committed_chapter`
    # tracks how far real, durable progress reached; on failure, `rollback()`
    # discards only the current *uncommitted* chunk (SQLite's rollback never
    # touches an already-committed transaction), and the raised
    # `PartialStageFailure` carries which chapter it died on and how much
    # survived, so the failure is attributable rather than silent.
    last_committed_chapter: float | None = None
    chapter = None
    from contextlib import ExitStack

    from echotales.pipeline.eval.evidence_cache import capture_evidence as _capture

    stack = ExitStack()
    capture_stats: dict[str, int] = {}
    if capture_evidence:
        capture_stats = stack.enter_context(_capture(store, novel_id, run_tag=evidence_run_tag))
    try:
        # B2 (CHIMERA backlog): `resolve --chapters` used to be accepted and
        # ignored, so a "prefix" run silently resolved the whole volume. A
        # `chapters` range (anything supporting `number in chapters`) now
        # selects which chapters are processed, numbered from 1 within the
        # selection so the window boundaries stay coherent.
        selected = [c for c in store.iter_chapters(novel_id) if chapters is None or c.number in chapters]
        for i, chapter in enumerate(selected, start=1):
            mentions = store.get_mentions(novel_id, chapter.number)
            if not mentions:
                continue
            chapter_text = chapter.story_text

            # Group by the local group id from Phase 5; ungrouped mentions resolve
            # individually rather than being silently dropped.
            groups: dict[str, list[Mention]] = {}
            for mention in mentions:
                groups.setdefault(mention.local_group_id or mention.id, []).append(mention)

            co_present = frozenset(
                m.text for m in mentions if m.reference_mode.is_physically_present
            )

            for group in groups.values():
                resolver.resolve_group(
                    group, chapter_text, co_present=co_present, chapter_blocks=chapter.blocks
                )
                resolver.report.groups += 1

            if mentions:
                extract_chapter_negatives(store, novel_id, chapter.number, mentions=mentions)
                resolver.run_detectors_on(chapter_text, mentions[0])

            # Window boundary: re-check committed links, then retry deferrals.
            #
            # Order matters. The contradiction sweep runs first so that a link
            # withdrawn this window is back in the deferred queue before the retry
            # pass considers it -- otherwise a wrong link survives an extra window
            # and keeps attracting mentions through the gazetteer.
            if i % cfg.window_size == 0:
                resolver.sweep_contradictions(window=i // cfg.window_size)
                resolver.retry_deferred()

            if i % commit_every == 0:
                store.conn.commit()
                last_committed_chapter = chapter.number
    except Exception as exc:
        stack.close()
        store.conn.rollback()
        died_at = chapter.number if chapter is not None else "?"
        if last_committed_chapter is not None:
            raise PartialStageFailure(
                f"resolve_novel({novel_id!r}) failed at chapter {died_at}: {exc}",
                progress=f"committed through chapter {last_committed_chapter}",
            ) from exc
        raise RuntimeError(
            f"resolve_novel({novel_id!r}) failed at chapter {died_at} with no prior"
            f" commit this run: {exc}"
        ) from exc

    # Closed before the final sweeps: those re-score deferred cases, and
    # capturing their evidence a second time would double-count pairs the
    # ablation re-scorer then reads as independent observations.
    stack.close()
    if capture_stats:
        resolver.report.evidence_captured = capture_stats.get("captured", 0)

    # Final sweep: the last partial window never hit a boundary.
    resolver.sweep_contradictions(window=-1)
    resolver.retry_deferred()
    if use_llm and router is not None:
        resolver.adjudicate_remaining()

    resolver.report.unresolved = len(resolver.queue)
    resolver.report.entities = len(resolver.retriever)

    # The resolution half of the compounding curve. Only became a real
    # measurement once methods stopped being hardcoded to SCORED (EVOLUTION
    # 4.77); before that every window read 0% gazetteer and the curve was a
    # flat line that said nothing.
    from echotales.pipeline.eval.compounding import record_resolution_half

    try:
        # Only the run of record writes the tracked curve: re-resolving a
        # scratch copy of LOTM overwrote data/eval/compounding/ (2026-09-27).
        from echotales.pipeline import paths

        record_resolution_half(
            novel_id,
            window_size=cfg.window_size,
            by_window=resolver.report.link_method_by_window,
            root=None if store.is_canonical else paths.SCRATCH_DIR / "eval" / "compounding",
        )
    except OSError as exc:
        log.warning("could not persist the compounding curve for %s: %s", novel_id, exc)

    # Titles named later in the volume ("the clan head" in ch1, "clan leader
    # Gu Yue Bo" from ch25) -- a volume-level pass, so it runs once the whole
    # volume is resolved (docs/EVOLUTION.md 4.95).
    # In a prefix run (`chapters` given) both volume-level passes are skipped
    # unless `prefix_volume_passes=True`: the title-holder harvest reads every
    # chapter's text and the transmigration merge rewrites targets across all
    # chapters, so either would let chapters after the prefix leak into it
    # (A7, CHIMERA backlog).
    if chapters is None or prefix_volume_passes:
        from echotales.pipeline.resolve.title_holders import link_title_holders

        title_report = link_title_holders(store, novel_id, causal=causal_titles)
        log.info(title_report.summary())

        # A transmigrated protagonist and the name of the body he took ("Zhou
        # Mingrui" / "Klein Moretti" / "Klein" on LOTM) are one Self.
        from echotales.pipeline.resolve.transmigration import merge_transmigrations

        log.info(merge_transmigrations(store, novel_id).summary())
    else:
        log.info("prefix run (chapters=%r): title-holder and transmigration passes skipped", chapters)

    # Legacy-kind backfill, always run (EVOLUTION 4.54): `_entity_kind`
    # above only types entities minted *this* run. A novel resolved before
    # that classification existed left `self_entity.kind` NULL, which reads
    # back as SELF (a person) -- see kind_backfill.py's docstring for the
    # measured defect this closes. Cheap and a no-op when everything is
    # already typed, so it costs nothing to run unconditionally.
    from echotales.pipeline.resolve.kind_backfill import backfill_kinds

    backfill_stats = backfill_kinds(
        store, novel_id, Path(cfg.lexicon_path) / f"{novel_id}-ner-cache.json"
    )
    if backfill_stats["checked"]:
        log.info(
            "kind backfill: checked=%d classified=%d left_default=%d",
            backfill_stats["checked"],
            backfill_stats["classified"],
            backfill_stats["left_default"],
        )

    from echotales.pipeline.resolve.class_nouns import type_class_nouns

    type_class_nouns(store, novel_id)

    # Section 2.2 startup assertion: raw-NULL kind, checked *after* backfill
    # so this counts only what evidence genuinely could not resolve, not what
    # the (cheap, always-run) backfill above would have fixed anyway.
    still_unknown = len(store.unset_kind_self_ids(novel_id))
    resolver.report.kind_unknown = still_unknown
    if resolver.report.entities and resolver.report.kind_unknown_fraction > _KIND_UNKNOWN_WARN_THRESHOLD:
        message = (
            f"KIND COVERAGE WARNING: {still_unknown}/{resolver.report.entities} "
            f"({resolver.report.kind_unknown_fraction:.0%}) of {novel_id}'s entities have "
            "no positive kind classification (self_entity.kind is raw-NULL) even after "
            "the backfill ran. Store.get_self() reads that back as TargetKind.SELF, so "
            "these will be treated as people (voice-cast, panel-cast, webview) with zero "
            "evidence either way -- this is the exact shape of the Qing Mao Mountain "
            "defect (EVOLUTION 4.56) recurring at scale. Likely cause: entity_label was "
            "never written (Layer-1 NER pass didn't run) or the NER cache at "
            f"{Path(cfg.lexicon_path) / f'{novel_id}-ner-cache.json'} is missing/empty for "
            "this novel. A 15-row spot-check is not a substitute for this number being "
            "high on a *new* novel -- RI's own 78% is HANDOFF-documented and spot-checked; "
            "an unfamiliar novel at this level has not been checked at all."
        )
        if strict_kind_check:
            raise RuntimeError(message)
        log.warning(message)
        print(f"\n{'=' * 70}\n{message}\n{'=' * 70}\n")

    # The machine linked these mentions again above; the person's decision wins (same rule as `corrections.py`).
    kept = {e.id for e in store.all_selves(novel_id)}
    store.add_mentions([m for m in human_mentions if m.target_id in kept])
    if corrections_log is not None:
        from echotales.pipeline.corrections import replay_applied_merges

        replay_applied_merges(store, corrections_log, novel_id)
    # Last, so a group the title-holder or transmigration passes or a person linked is not reported as open.
    resolver.record_deferrals()
    store.conn.commit()
    return resolver.report
