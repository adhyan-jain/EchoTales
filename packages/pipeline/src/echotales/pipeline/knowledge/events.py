"""Mention-bound event observations (replan Phase C, "Events must exist before identity is settled").

Reads event triggers off a dependency parse and writes them to the immutable observation ledger with arguments that
point at *mention ids*, never at canonical entities. A later merge, split or `reassign_surface` therefore changes who
an argument is (`Store.resolved_arguments` joins through today's mention targets) without rewriting a ledger row. The
resolver never has to be right before an event can exist.

Nine event classes, each a closed list of generic English trigger lemmas plus the dependency roles that fill its
arguments. Nothing here names a character, place or world term. Precision over recall (non-negotiable 9): negated
verbs, verbs inside quoted speech and verbs with no mention-bound participant produce no row.

Type/instance proposals (R088): transfer, possession and destruction triggers also propose OWNED_BY / POSSESSED_BY /
DESTROYED_AT between two mention-bound participants. They are written as hypotheses, never as relations, so an
ownership guess cannot enter `state_of` without passing a gate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from echotales.core.enums import FrameType, Modality, ObservationKind
from echotales.core.models import DiscoursePosition, Mention
from echotales.core.representation import (
    DESTROYED_AT,
    OWNED_BY,
    POSSESSED_BY,
    ArgumentRef,
    EventObservation,
    Hypothesis,
)
from echotales.core.store import Store

log = logging.getLogger(__name__)

EXTRACTOR = "spacy-event-rules"
EXTRACTOR_VERSION = "1"

MOVEMENT = "movement"
TRANSFER = "transfer"
COMMUNICATION = "communication"
COMBAT_CONTACT = "combat_contact"
POSSESSION = "possession_ownership"
TRANSFORMATION = "transformation"
DEATH_LIFE = "death_life_state"
ROLE_CHANGE = "role_office_change"
INFO_ACQUISITION = "information_acquisition"

EVENT_CLASSES = (
    MOVEMENT, TRANSFER, COMMUNICATION, COMBAT_CONTACT, POSSESSION, TRANSFORMATION, DEATH_LIFE, ROLE_CHANGE,
    INFO_ACQUISITION,
)


def _lemmas(s: str) -> frozenset[str]:
    return frozenset(s.split())


#: lemma -> classes. `kill` is both a contact event and a life-state change of its object.
_LEXICON: dict[str, tuple[str, ...]] = {}
for _cls, _words in {
    MOVEMENT: "go come walk run enter leave arrive return travel flee climb ride depart approach step hurry cross "
    "descend ascend march sail fly retreat wander stride rush",
    TRANSFER: "give hand send bring offer sell buy lend deliver pass present bestow grant donate steal take seize "
    "borrow",
    COMMUNICATION: "say tell ask reply answer shout whisper announce explain call write speak declare inform warn "
    "promise cry mutter murmur greet respond suggest order command beg exclaim",
    COMBAT_CONTACT: "hit strike kill attack fight stab shoot punch kick slap push grab wound defeat beat cut embrace "
    "kiss touch hug seize slay",
    POSSESSION: "have own possess hold keep inherit carry wear belong",
    TRANSFORMATION: "become transform change evolve shift melt destroy break shatter burn demolish ruin crush "
    "annihilate",
    DEATH_LIFE: "die perish kill murder slay execute drown revive resurrect starve faint",
    ROLE_CHANGE: "appoint elect crown promote name resign retire hire dismiss succeed ordain knight install demote "
    "abdicate",
    INFO_ACQUISITION: "learn discover realize realise notice hear overhear perceive deduce observe witness see",
}.items():
    for _w in _words.split():
        _LEXICON.setdefault(_w, ())
        _LEXICON[_w] = _LEXICON[_w] + (_cls,)

# Relation proposals: lemma -> (relation key, which argument is the subject, which is the candidate).
_GIVE_OWNED = _lemmas("give sell grant donate bestow present offer")
_GIVE_POSSESSED = _lemmas("hand send bring lend deliver pass")
_TAKE_POSSESSED = _lemmas("steal take seize borrow")
_OWN = _lemmas("have own inherit")
_POSSESS = _lemmas("hold carry wear keep possess")
_DESTROY = _lemmas("destroy break shatter burn demolish ruin crush annihilate")

_LOCATION_PREPS = {"at", "in", "on", "near", "inside", "outside"}
_GOAL_PREPS = {"to", "into", "toward", "towards", "onto"}
_SOURCE_PREPS = {"from", "out", "off"}
_FUTURE_AUX = {"will", "shall"}
_QUOTES = "\"“”"

_FRAME_MODALITY = {
    FrameType.MEMORY: Modality.REMEMBERED,
    FrameType.PREDICTION: Modality.PREDICTED,
    FrameType.DIVINATION: Modality.PREDICTED,
    FrameType.COUNTERFACTUAL: Modality.COUNTERFACTUAL,
    FrameType.HYPOTHETICAL: Modality.COUNTERFACTUAL,
    FrameType.EMBEDDED_STORY: Modality.FICTION_IN_FRAME,
    FrameType.LEGEND: Modality.FICTION_IN_FRAME,
    FrameType.DREAM: Modality.FICTION_IN_FRAME,
    FrameType.VISION: Modality.FICTION_IN_FRAME,
}


@dataclass(slots=True)
class EventReport:
    novel_id: str
    blocks: int = 0
    events: int = 0
    skipped_existing: int = 0
    by_class: dict[str, int] = field(default_factory=dict)
    proposals: int = 0


@dataclass(slots=True)
class _Arg:
    role: str
    mention_id: str | None = None
    literal: str | None = None


def load_nlp() -> Any:
    """The locally installed small English model; never downloaded here (offline box, no silent network)."""
    import spacy

    return spacy.load("en_core_web_sm", disable=["ner"])


def _mention_span(m: Mention) -> tuple[int, int]:
    return m.offset, m.end_offset if m.end_offset is not None else m.offset + len(m.text)


def _bind(tok: Any, mentions: list[Mention]) -> str | None:
    """The mention covering a token's characters, preferring the tightest one."""
    lo, hi = tok.idx, tok.idx + len(tok.text)
    best: tuple[int, str] | None = None
    for m in mentions:
        s, e = _mention_span(m)
        if s < hi and lo < e:
            width = e - s
            if best is None or width < best[0]:
                best = (width, m.id)
    return best[1] if best else None


def _arg_for(tok: Any, role: str, mentions: list[Mention], *, literal_ok: bool = False) -> list[_Arg]:
    out: list[_Arg] = []
    for t in [tok, *tok.conjuncts]:
        mid = _bind(t, mentions)
        if mid is None and any(_bind(c, mentions) for c in t.children if c.dep_ in ("compound", "amod", "poss")):
            mid = next(_bind(c, mentions) for c in t.children if c.dep_ in ("compound", "amod", "poss") and _bind(c, mentions))
        if mid is not None:
            out.append(_Arg(role, mention_id=mid))
        elif literal_ok and t.pos_ in ("NOUN", "PROPN"):
            out.append(_Arg(role, literal=t.lemma_.lower()))
    return out


def _inside_quote(doc: Any, tok: Any) -> bool:
    return sum(doc.text[: tok.idx].count(q) for q in _QUOTES) % 2 == 1


def _modality(verb: Any) -> Modality | None:
    """None means "not an event that happened": a negated verb leaves no row (precision over recall)."""
    if any(c.dep_ == "neg" for c in verb.children):
        return None
    chain = [verb, *[a for a in verb.ancestors if a.dep_ in ("conj", "xcomp", "ccomp")]]
    for v in chain:
        for c in v.children:
            if c.dep_ == "aux" and c.lower_ in _FUTURE_AUX:
                return Modality.PREDICTED
            if c.dep_ == "mark" and c.lower_ in ("if", "unless"):
                return Modality.COUNTERFACTUAL
    if verb.dep_ == "advcl" and any(c.dep_ == "mark" and c.lower_ in ("if", "unless") for c in verb.children):
        return Modality.COUNTERFACTUAL
    return Modality.ASSERTED


def _verb_args(verb: Any, mentions: list[Mention], cls: str) -> list[_Arg]:
    args: list[_Arg] = []
    for c in verb.children:
        if c.dep_ == "nsubj":
            args += _arg_for(c, "agent", mentions)
        elif c.dep_ == "nsubjpass" or c.dep_ in ("dobj", "obj"):
            args += _arg_for(c, "patient", mentions, literal_ok=True)
        elif c.dep_ == "dative":
            args += _arg_for(c, "recipient", mentions)
        elif c.dep_ == "attr" and cls in (TRANSFORMATION, ROLE_CHANGE):
            args += _arg_for(c, "result", mentions)
        elif c.dep_ == "agent":  # "was given by X"
            for p in c.children:
                if p.dep_ == "pobj":
                    args += _arg_for(p, "agent", mentions)
        elif c.dep_ == "prep":
            for p in c.children:
                if p.dep_ != "pobj":
                    continue
                prep = c.lower_
                if prep == "to" and cls in (TRANSFER, COMMUNICATION):
                    args += _arg_for(p, "recipient", mentions)
                elif prep in _GOAL_PREPS and cls == TRANSFORMATION and prep == "into":
                    args += _arg_for(p, "result", mentions)
                elif prep in _GOAL_PREPS:
                    args += _arg_for(p, "goal", mentions)
                elif prep in _SOURCE_PREPS:
                    args += _arg_for(p, "source", mentions)
                elif prep in _LOCATION_PREPS:
                    args += _arg_for(p, "location", mentions)
                elif prep == "with" and cls == COMBAT_CONTACT:
                    args += _arg_for(p, "instrument", mentions)
    return args


def _classes_for(verb: Any) -> tuple[str, ...]:
    lemma = verb.lemma_.lower()
    classes = _LEXICON.get(lemma, ())
    if not classes:
        return ()
    if verb.pos_ == "AUX":  # "has gone", "was running": the auxiliary is not the event
        return ()
    if lemma == "have" and not any(c.dep_ in ("dobj", "obj") for c in verb.children):
        return ()
    if lemma == "belong" and not any(c.dep_ == "prep" and c.lower_ == "to" for c in verb.children):
        return ()
    if lemma == "change" and not any(c.dep_ in ("nsubj", "dobj", "obj") for c in verb.children):
        return ()
    if lemma == "name" and verb.tag_ not in ("VB", "VBD", "VBN", "VBZ", "VBP", "VBG"):
        return ()
    if lemma == "bear":
        return ()
    return classes


def _extra_death_birth(verb: Any) -> tuple[str, ...]:
    # "was born": lemma `bear` with a passive auxiliary; the only life-state reading of that lemma we accept.
    if verb.lemma_.lower() == "bear" and verb.tag_ == "VBN" and any(c.dep_ == "auxpass" for c in verb.children):
        return (DEATH_LIFE,)
    return ()


@dataclass(slots=True)
class EventCandidate:
    event_class: str
    lemma: str
    token_i: int
    char: int
    modality: Modality
    args: list[_Arg]
    confidence: float


def trigger_candidates(doc: Any) -> list[tuple[Any, tuple[str, ...], Modality]]:
    """Trigger tokens that pass the structural filters, before any participant is required.

    Split out so the LitBank trigger proxy measures the trigger rules alone: LitBank has triggers but no
    participants, so everything after this point (mention binding) is unmeasured there.
    """
    out: list[tuple[Any, tuple[str, ...], Modality]] = []
    for tok in doc:
        if tok.pos_ not in ("VERB", "AUX"):
            continue
        classes = _classes_for(tok) or _extra_death_birth(tok)
        if not classes or _inside_quote(doc, tok):
            continue
        modality = _modality(tok)
        if modality is None:
            continue
        out.append((tok, classes, modality))
    return out


def extract_block_events(doc: Any, mentions: list[Mention]) -> list[EventCandidate]:
    """Event candidates of one parsed block. Pure: no store access, so it is testable on a doc and mentions alone."""
    out: list[EventCandidate] = []
    for tok, classes, modality in trigger_candidates(doc):
        for cls in classes:
            args = _verb_args(tok, mentions, cls)
            bound = [a for a in args if a.mention_id]
            if not bound:
                continue
            roles = {a.role for a in bound}
            conf = 0.6 + 0.1 * min(len(roles), 2) + (0.05 if "agent" in roles and "patient" in roles else 0.0)
            out.append(EventCandidate(cls, tok.lemma_.lower(), tok.i, tok.idx, modality, args, round(min(conf, 0.85), 2)))
    return out


def _relation_proposals(c: EventCandidate) -> list[tuple[str, str, str]]:
    """(relation key, subject mention id, candidate mention id) for ownership, possession and destruction triggers."""

    def first(role: str, *, bound: bool = True) -> str | None:
        return next((a.mention_id for a in c.args if a.role == role and (a.mention_id or not bound)), None)

    out: list[tuple[str, str, str]] = []
    theme, agent, recipient = first("patient"), first("agent"), first("recipient")
    if c.lemma in _GIVE_OWNED and theme and recipient:
        out.append((OWNED_BY, theme, recipient))
    elif c.lemma in _GIVE_POSSESSED and theme and recipient:
        out.append((POSSESSED_BY, theme, recipient))
    elif c.lemma in _TAKE_POSSESSED and theme and agent:
        out.append((POSSESSED_BY, theme, agent))
    elif c.lemma in _OWN and theme and agent:
        out.append((OWNED_BY, theme, agent))
    elif c.lemma in _POSSESS and theme and agent:
        out.append((POSSESSED_BY, theme, agent))
    elif c.lemma == "belong" and agent and first("recipient"):
        out.append((OWNED_BY, agent, first("recipient") or ""))
    elif c.lemma in _DESTROY and theme and first("location"):
        out.append((DESTROYED_AT, theme, first("location") or ""))
    return [r for r in out if r[1] and r[2] and r[1] != r[2]]


def extract_events(
    novel_id: str,
    store: Store,
    *,
    chapters: list[float] | None = None,
    nlp: Any | None = None,
) -> EventReport:
    """Write mention-bound event observations (and relation hypotheses) for already-detected mentions.

    Idempotent: an observation id encodes (chapter, block, token, class), and ledger rows are immutable, so a rerun
    skips ids that exist instead of rewriting them.
    """
    nlp = nlp or load_nlp()
    report = EventReport(novel_id=novel_id)
    all_mentions = store.get_mentions(novel_id)
    by_chapter: dict[float, dict[int, list[Mention]]] = {}
    for m in all_mentions:
        by_chapter.setdefault(m.chapter, {}).setdefault(m.block_index, []).append(m)
    for chapter in store.iter_chapters(novel_id):
        if chapters is not None and chapter.number not in chapters:
            continue
        segs = store.get_segments(novel_id, chapter.number)
        blocks = by_chapter.get(chapter.number, {})
        for block in chapter.blocks:
            ms = blocks.get(block.index)
            if not ms or not block.block_type.is_story_content:
                continue
            report.blocks += 1
            seg = next((s for s in segs if s.offset_from <= block.index <= s.offset_to), None)
            doc = nlp(block.text)
            for c in extract_block_events(doc, ms):
                obs_id = f"{novel_id}:ev:{chapter.number:g}:{block.index}:{c.token_i}:{c.event_class}"
                if store.get_ledger_observation(obs_id) is not None:
                    report.skipped_existing += 1
                    continue
                modality = c.modality
                if modality is Modality.ASSERTED and seg is not None:
                    modality = _FRAME_MODALITY.get(seg.frame_type, Modality.ASSERTED)
                pos = DiscoursePosition(chapter=int(chapter.number), offset=block.index)
                obs = EventObservation(
                    id=obs_id,
                    novel_id=novel_id,
                    kind=ObservationKind.EVENT,
                    chapter_from=chapter.number,
                    offset_from=block.index,
                    discourse_pos=pos,
                    frame_id=seg.id if seg is not None else None,
                    predicate=c.event_class,
                    modality=modality,
                    extractor=EXTRACTOR,
                    extractor_version=EXTRACTOR_VERSION,
                    confidence=c.confidence,
                    arguments=[
                        *[ArgumentRef(role=a.role, mention_id=a.mention_id, literal=a.literal) for a in c.args],
                        ArgumentRef(role="trigger", literal=c.lemma),
                    ],
                )
                store.add_ledger_observation(obs)
                report.events += 1
                report.by_class[c.event_class] = report.by_class.get(c.event_class, 0) + 1
                for rel, subj, cand in _relation_proposals(c):
                    store.add_hypothesis(
                        Hypothesis(
                            id=f"{obs_id}:{rel}",
                            novel_id=novel_id,
                            kind=f"REL_{rel}",
                            subject_id=f"mention:{subj}",
                            candidate_id=f"mention:{cand}",
                            score=round(c.confidence * 0.5, 3),
                            support=[obs_id],
                            dependency=[subj, cand],
                            created_pos=pos,
                        )
                    )
                    report.proposals += 1
    store.conn.commit()
    return report


__all__ = [
    "EVENT_CLASSES",
    "EXTRACTOR",
    "EXTRACTOR_VERSION",
    "EventCandidate",
    "EventReport",
    "extract_block_events",
    "extract_events",
    "load_nlp",
    "trigger_candidates",
]
