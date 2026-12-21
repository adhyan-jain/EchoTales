"""Body changes: when one continuity of consciousness occupies a second body.

`docs/design/architecture.md Section 4`'s whole reason for splitting `Self` from `Persona` is
that a consciousness can outlive a body -- and until this module existed the
pipeline never detected one, so `persona/build.py` minted exactly one persona
per self and said so as a known limitation. Every downstream consumer
hardcoded `f"{self_id}:body1"`, which is a correct answer only for characters
who never change.

**The two worked examples are both in chapter 1 of a real novel in this
corpus, and both were read out of the actual text rather than imagined:**

    RI ch1:   "With the use of the Spring Autumn Cicada I have been reborn,
               going back to the time of 500 years ago!"
    LOTM ch1: "memories began flooding him as they slowly appeared in his
               mind! Klein Moretti, a citizen of the Northern Continent..."

Fang Yuan is a 500-year-old demonic cultivator before that sentence and a
fifteen-year-old clan boy after it. Drawing him the same way on both sides of
it is wrong in a way no amount of prompt tuning fixes, because the error is in
the graph, not the prompt.

**Detection is lexical first, model-confirmed second.** The cue vocabulary
below was grepped out of the two novels rather than guessed -- Section 4.24's combat
verbs scored literally zero on real chapters because they were written from
imagination, and that lesson applies exactly here. A model call then *vetoes*
candidates: the lexicon is deliberately generous (it fires on any chapter that
mentions a rebirth, including the dozens that merely refer back to one) and
the model decides whether this passage is the moment a body changed. With
`--no-llm` the lexicon stands alone, and `BodyChange.source` records which.

**Echoes are not events.** A reborn character keeps mentioning the rebirth for
the rest of the book -- RI says "reborn" again in ch2 and ch3. Cues within
`_ECHO_CHAPTERS` of an accepted change are folded into it rather than minting
a third body. This is the single most important guard here: without it a
protagonist accumulates a new body every few chapters.

**Boundaries are sub-chapter.** The RI transition happens partway through
chapter 1, so a chapter-granular boundary would put the 500-year-old and the
teenager in the same epoch. Story positions are floats precisely so a position
can fall between two chapters (`interval.StoryPos`), so a change at block *i*
of *n* is placed at ``chapter + i/n``.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any

from echotales.core.enums import Prominence, ReferenceMode, SpanType, TargetKind
from echotales.core.interval import Certainty, FuzzyInterval
from echotales.core.models import DiscoursePosition, Persona, SelfPersonaBinding
from echotales.core.state import current_bindings
from echotales.core.store import Store
from pydantic import BaseModel

log = logging.getLogger(__name__)

#: Cue strength. A change needs one STRONG cue, or two SUPPORTING ones in the
#: same chapter -- "previous life" alone is something a character can simply
#: reminisce about, while "transmigrated" is an assertion that a body changed.
_STRONG = (
    (r"\breborn\b", "rebirth"),
    (r"\brebirths?\b", "rebirth"),
    (r"\breincarnat\w*", "rebirth"),
    (r"\btransmigrat\w*", "transmigration"),
    # LOTM ch1, verbatim shape: "memories began flooding him".
    (
        r"\bmemories\b[^.!?]{0,40}\b(?:flood\w*|surg\w*|pour\w*|rush\w*)\b",
        "transmigration",
    ),
    (r"\bpossess(?:ed|ing)\b[^.!?]{0,20}\bbody\b", "possession"),
    # The destination has to be a *body*. Without that clause this matched
    # LOTM ch126's "his mind, body, and soul suddenly entered a magical
    # state", which is a trance, not a transfer -- and the model agreed with
    # the regex, so the veto did not save it. A cue that is wrong in a
    # plausible-sounding way is worse than one that never fires.
    (
        r"\bsoul\b[^.!?]{0,30}\b(?:entered|crossed into|transferred|possessed)\b"
        r"[^.!?]{0,30}\b(?:body|corpse|flesh|vessel|shell)\b",
        "possession",
    ),
    (r"\bwoke up in (?:a|an|another|someone)\b[^.!?]{0,20}\bbody\b", "transmigration"),
)

_SUPPORTING = (
    (r"\b(?:previous|past|former) life\b", "rebirth"),
    (r"\bgoing back to the time of\b", "rebirth"),
    (r"\breturned to (?:the )?(?:time|day|year|age|body)\b", "rebirth"),
    (r"\b(?:new|another|unfamiliar|different|younger) body\b", "transmigration"),
    (r"\bin the body of\b", "transmigration"),
    (r"\bsecond life\b", "rebirth"),
)

_STRONG_RE = tuple((re.compile(p, re.I), kind) for p, kind in _STRONG)

#: The strong cues, exported. `render/director.py` scores a transformation as
#: a drawable moment from this same table -- one definition of "a body
#: changed here", so the graph and the camera cannot disagree about where it
#: happened.
BODY_CHANGE_CUES = _STRONG_RE
_SUPPORTING_RE = tuple((re.compile(p, re.I), kind) for p, kind in _SUPPORTING)

#: A cue this close to an accepted change is that change being referred to
#: again, not a new one. Five chapters is generous on purpose: the cost of
#: merging two genuinely distinct bodies a few chapters apart is a missing
#: epoch, while the cost of splitting on every echo is a character who has a
#: dozen bodies and no usable reference sheet.
_ECHO_CHAPTERS = 5.0

#: A body nobody is shown living in is not worth minting. The entity must be
#: attested in at least this many chapters after the change.
_MIN_CHAPTERS_AFTER = 2

#: Blocks of the *same* chapter that must show the entity after the cue for the change to count as lived-in. RI ch1
#: changes body mid-chapter and the next sighting is in that chapter: a book cut after ch1 rejected the change while
#: the full volume accepted it, so a prefix build disagreed with the whole-volume build (Spec 07).
_MIN_SAME_CHAPTER_BLOCKS_AFTER = 1

#: Closed vocabulary. A model answer outside it becomes "other" rather than
#: being trusted -- same hallucination discipline as `world/schema.py`.
CHANGE_KINDS = ("rebirth", "transmigration", "possession", "body_swap", "other")

_MAX_PASSAGE_CHARS = 600

#: How many alternative cues in one chapter are worth putting to the model
#: before giving up on that chapter. See `find_change_candidates`.
_MAX_PER_CHAPTER = 3

_NARRATION = (
    SpanType.NARRATION_ACTION,
    SpanType.NARRATION_DESCRIPTION,
    SpanType.NARRATION_EXPOSITION,
)

#: A character's own first-person claim about their own body, which in both
#: worked examples is the *clearest* statement in the chapter -- Fang Yuan
#: says "I have been reborn", Zhou Mingrui thinks "Could I have
#: transmigrated?". Accepted only when the speaker is this entity and the
#: line is about themselves (`_speaks_of_self`).
_SELF_REPORT = (SpanType.DIALOGUE, SpanType.INNER_MONOLOGUE)

_FIRST_PERSON = re.compile(r"\b(?:I|I'?ve|I'?m|me|my|myself)\b")

#: How far from a resolved PRESENT mention a cue may sit. See `_near`.
_PRESENCE_WINDOW = 3

SYSTEM = (
    "You decide whether a passage from a translated web novel is the moment a "
    "character's physical body changes -- rebirth into a younger self, "
    "transmigration into another person's body, possession, or a body swap. "
    "Referring back to a change that already happened is NOT such a moment. "
    "Return only JSON."
)


@dataclass(frozen=True, slots=True)
class BodyChange:
    """One attested transition from one body to the next."""

    chapter: float
    block_index: int
    #: Story position of the boundary: ``chapter + block/blocks_in_chapter``.
    story_pos: float
    kind: str
    cue: str
    passage: str
    new_body_label: str = ""
    source: str = "lexicon"
    #: Chapter whose text first satisfies the life-after rule in `find_change_candidates`, i.e. the earliest reading
    #: position at which the change is supported by what has been read. None: supported by its own chapter.
    confirmed_at: float | None = None
    #: Block of `confirmed_at` whose PRESENT mention first satisfies the rule inside the change's own chapter. None:
    #: confirmed at chapter granularity, as before. Lets a reader mid-chapter see the old body until that block.
    confirmed_block: int | None = None
    #: First block at which the narrative is already in the new body (`_onset_block`); `story_pos` is cut here, while
    #: `block_index` stays the cue that states the change, for evidence. -1: not computed, the cue block is the onset.
    onset_block: int = -1

    @property
    def evidence(self) -> str:
        return f"{self.kind} at ch{self.chapter:g} block {self.block_index}: {self.cue}"


@dataclass(frozen=True, slots=True)
class BodyEpoch:
    """One body, and the stretch of story it is the character's body for."""

    index: int
    persona_id: str
    body_label: str
    from_pos: float
    #: None while the body is still the current one.
    to_pos: float | None
    cause: str
    evidence: str
    #: Latest position at which the character was still observed in this body.
    #: Grows the CERTAIN zone of an open epoch -- without it every position
    #: after the change is only PLAUSIBLE, which is honest but needlessly weak
    #: when the text shows them in that body for another 190 chapters.
    last_evidence: float | None = None
    #: `BodyChange.confirmed_at` of the change that starts this epoch, and of the one that ends it.
    started_confirmed_at: float | None = None
    ended_confirmed_at: float | None = None
    #: `BodyChange.confirmed_block` of the same two changes.
    started_confirmed_block: int | None = None
    ended_confirmed_block: int | None = None
    #: Chapter of the change that ends this epoch: the last chapter a reader before its confirmation has seen it in.
    ended_chapter: float | None = None

    @property
    def interval(self) -> FuzzyInterval:
        if self.to_pos is None:
            return FuzzyInterval.open_ended(
                self.from_pos,
                last_evidence=self.last_evidence or self.from_pos,
            )
        # A *closed* interval, and that is the whole point: an epoch that ends
        # must stop containing later positions, or position-filtered retrieval
        # would still hand the old body to a later chapter.
        return FuzzyInterval.point_known(self.from_pos, self.to_pos)


@dataclass(slots=True)
class SplitReport:
    novel_id: str
    entities_scanned: int = 0
    candidates: int = 0
    confirmed: int = 0
    vetoed_by_model: int = 0
    echoes_folded: int = 0
    rejected_other_character: int = 0
    rejected_no_life_after: int = 0
    failures: int = 0
    by_entity: dict[str, list[str]] = field(default_factory=dict)

    def summary(self) -> str:
        split = ", ".join(
            f"{label} ({len(kinds)}+1 bodies)" for label, kinds in self.by_entity.items()
        ) or "none"
        return (
            f"{self.novel_id}: {self.confirmed} body change(s) across "
            f"{self.entities_scanned} entities\n"
            f"  candidates: {self.candidates}; echoes folded: {self.echoes_folded}; "
            f"about another character: {self.rejected_other_character}; "
            f"model-vetoed: {self.vetoed_by_model}; "
            f"no life after: {self.rejected_no_life_after}; failed: {self.failures}\n"
            f"  split: {split}"
        )


class BodyChangeVerdict(BaseModel):
    """The model's read on one candidate passage."""

    changed: bool = False
    kind: str = ""
    new_body_label: str = ""
    reason: str = ""


# ---------------------------------------------------------------------------
# detection
# ---------------------------------------------------------------------------


def _cues(text: str) -> list[tuple[str, str, bool]]:
    """`(kind, matched text, is_strong)` for every cue in this passage."""
    found: list[tuple[str, str, bool]] = []
    for pattern, kind in _STRONG_RE:
        m = pattern.search(text)
        if m:
            found.append((kind, m.group(0), True))
    for pattern, kind in _SUPPORTING_RE:
        m = pattern.search(text)
        if m:
            found.append((kind, m.group(0), False))
    return found


def _blocks_present(store: Store, novel_id: str, target_id: str) -> dict[float, set[int]]:
    """Chapters -> blocks where this entity is physically present.

    `PRESENT` only, the same filter `appearance_extract` applies and for the
    same reason: a rebirth recounted in someone else's dialogue, or witnessed
    in a third party's flashback, is not this character's body changing here.
    """
    out: dict[float, set[int]] = {}
    for row in store.conn.execute(
        "SELECT DISTINCT chapter, block_index, reference_mode FROM mention "
        "WHERE novel_id=? AND target_id=? ORDER BY chapter, block_index",
        (novel_id, target_id),
    ):
        if ReferenceMode(row["reference_mode"]) is ReferenceMode.PRESENT:
            out.setdefault(float(row["chapter"]), set()).add(int(row["block_index"]))
    return out


def _others_present(
    store: Store, novel_id: str, target_id: str, chapter: float, spans: list[Any], people: set[str]
) -> set[int]:
    """Blocks of one chapter that show another person (`people`, ids from `cast_labels`): a PRESENT mention, or a line
    they speak. An item or place does not end the target's run: RI ch1 block 81 names the Spring Autumn Cicada, an ITEM."""
    out = {
        int(r["block_index"])
        for r in store.conn.execute(
            "SELECT DISTINCT block_index, target_id, reference_mode FROM mention "
            "WHERE novel_id=? AND chapter=? AND target_kind=? AND target_id!=?",
            (novel_id, chapter, TargetKind.SELF.value, target_id),
        )
        if r["target_id"] in people and ReferenceMode(r["reference_mode"]) is ReferenceMode.PRESENT
    }
    out |= {s.block_index for s in spans if s.speaker_self_id and s.speaker_self_id != target_id and s.speaker_self_id in people}
    return out


def _onset_block(
    spans: list[Any], cue_block: int, mine: set[int], others: set[int], window: int = _PRESENCE_WINDOW
) -> int:
    """The block where the narrative first stays with the target in the new body, at or before the cue.

    **Why not the cue block.** The cue is the sentence that *states* the change ("it is the ability to be reborn"); the
    body has changed where the text first follows the character in it. RI ch1: block 79 ("a pair of clear eyes") and 80
    (Fang Yuan at the window, "this is 500 years ago?!") come before the exposition at 82, and a boundary at 82 drew
    both as the 500-year-old man. Walk back from the cue while the target keeps being present (a run of `window` blocks
    without them ends the chain, the reach `_near` allows a pronoun-only block), never across a scene break (a block
    with no alphanumeric character, or a non-diegetic one) and never into a block that shows only another person. Then
    take one mention-free story block directly before the first presence: the target's point of view before it is named
    ("a pair of clear eyes"). Nobody present near the cue: the cue block, as before."""
    story = {
        s.block_index for s in spans
        if s.block_index <= cue_block and s.span_type is not SpanType.NON_DIEGETIC and any(c.isalnum() for c in s.text)
    }
    first, gap = None, 0
    for b in range(cue_block, -1, -1):
        if b not in story:
            break
        if b in mine:
            first, gap = b, 0
        elif b in others:
            break
        else:
            gap += 1
        if gap >= window:
            break
    if first is None:
        return cue_block
    prev = first - 1
    if first < cue_block and prev in story and prev not in mine and prev not in others:
        return prev
    return first


def _near(blocks: set[int], index: int, window: int = _PRESENCE_WINDOW) -> bool:
    """Is the character present within `window` blocks of this one?

    **Both worked examples in the corpus need this**, which is why it is not
    a strict block match. RI ch1's "memories of his previous life on Earth
    emerged before his eyes" and LOTM ch1's "memories began flooding him"
    each sit in a block whose only reference to the character is the pronoun
    "his" -- and an unresolved pronoun is not a mention, so a same-block rule
    finds neither. That is Section 10 item 11d (mention resolution is the ceiling on
    everything above it) showing up here rather than a reason to widen the
    rule indefinitely: three blocks is a paragraph or two, close enough that
    the narration is still about whoever the scene was just about.
    """
    return any(abs(b - index) <= window for b in blocks)


def _speaker_keys(store: Store, novel_id: str, target_id: str, *, upto: float | None = None) -> set[str]:
    """Every surface form of this entity, normalised for speaker matching.

    `Span.speaker_self_id` does not hold a `Self` id despite its name -- the
    attribution ladder writes a *surface form* there and resolution never
    revisits it (Section 4.21, found the same way in voice casting). Joining on
    `comparison_key` is the same fix `voice/runner.py::speaker_index` makes,
    applied to one entity rather than the whole cast.
    """
    from echotales.pipeline.ingest.normalize import comparison_key

    keys = set()
    # `upto`: a prefix-causal caller must not learn that a surface names this character from a later chapter.
    for row in store.conn.execute(
        "SELECT DISTINCT text FROM mention WHERE novel_id=? AND target_id=? AND chapter <= ?",
        (novel_id, target_id, float("inf") if upto is None else upto),
    ):
        if key := comparison_key(row["text"]):
            keys.add(key)
    entity = store.get_self(target_id)
    if entity is not None and (key := comparison_key(entity.canonical_label)):
        keys.add(key)
    return keys


def _is_speaker(span: object, keys: set[str]) -> bool:
    from echotales.pipeline.ingest.normalize import comparison_key

    raw = getattr(span, "speaker_self_id", None)
    if not raw:
        return False
    return comparison_key(str(raw)) in keys


def cast_labels(store: Store, novel_id: str) -> dict[str, str]:
    """`self_id -> canonical label` for every person in the novel.

    Computed once per novel by `detect_body_changes` and threaded down, since
    the alternative is one `all_selves` scan per entity.
    """
    return {
        e.id: e.canonical_label for e in store.all_selves(novel_id) if e.kind.is_person
    }


def _about_someone_else(
    text: str, target_id: str, cast: dict[str, str]
) -> str | None:
    """The other character this passage is about, if it is about one.

    **The corpus forced this guard, and it is free.** A rebirth is narrated
    once and stood next to by everyone in the scene, so a presence-based rule
    hands a new body to every bystander: RI chapter 109's "Fang Yuan's
    rebirth changed his current situation" produced a candidate for *Jia Fu*,
    who is merely mentioned nearby. If the passage names a different
    character and never names this one, it is that character's change being
    described, not this one's.

    Deliberately conservative in the other direction: a passage naming
    nobody ("In short, it is the ability to be reborn" -- RI ch1, the real
    transition) is *not* rejected here. Deciding those is what the model
    veto is for.
    """
    low = text.casefold()
    mine = cast.get(target_id, "")
    if mine and mine.casefold() in low:
        return None
    for other_id, label in cast.items():
        if other_id == target_id or len(label) < 4:
            continue
        if label.casefold() in low:
            return label
    return None


def _distinct_blocks(changes: list[BodyChange]) -> list[BodyChange]:
    """One cue per block: several regexes matching one sentence is one cue."""
    seen: set[int] = set()
    out: list[BodyChange] = []
    for change in changes:
        if change.block_index in seen:
            continue
        seen.add(change.block_index)
        out.append(change)
    return out


def _context_passage(spans: list, block_index: int, window: int = 1) -> str:
    """The cue block plus its immediate neighbours.

    A single span is too thin to judge. RI's real transition matched on
    "In short, it is the ability to be reborn" -- true of the *item*, and on
    its own not obviously a body change at all. The next block is
    "With the use of the Spring Autumn Cicada I have been reborn, going back
    to the time of 500 years ago!", which settles it. Giving the model the
    sentence that matched and nothing else was asking it to adjudicate a
    passage the regex had already stripped of its context.
    """
    parts = [
        s.text.strip()
        for s in spans
        if abs(s.block_index - block_index) <= window and s.text.strip()
    ]
    return " ".join(parts)[:_MAX_PASSAGE_CHARS]


def _speaks_of_self(text: str) -> bool:
    """Does this line claim the change for the *speaker*?

    A character saying "I have been reborn" is first-hand evidence about
    their own body; one saying "you were reborn" or "he was reincarnated" is
    evidence about someone else's, and treating the two alike would give a
    body to every bystander in the scene.
    """
    return bool(_FIRST_PERSON.search(text))


def find_change_candidates(
    store: Store,
    novel_id: str,
    target_id: str,
    *,
    report: SplitReport | None = None,
    cast: dict[str, str] | None = None,
) -> list[BodyChange]:
    """Lexical candidates, echo-folded, in discourse order.

    Generous by design -- the model veto in `detect_body_changes` is what
    makes the final answer precise. Returning nothing here is the common and
    correct case: most characters have one body.
    """
    present = _blocks_present(store, novel_id, target_id)
    if not present:
        return []
    chapters = sorted(present)
    last_chapter = chapters[-1]
    speaker_keys = _speaker_keys(store, novel_id, target_id)
    cast = cast_labels(store, novel_id) if cast is None else cast

    candidates: list[BodyChange] = []
    for chapter in chapters:
        spans = store.get_spans(novel_id, chapter)
        if not spans:
            continue
        n_blocks = max(s.block_index for s in spans) + 1
        blocks = present[chapter]
        others = _others_present(store, novel_id, target_id, chapter, spans, set(cast))

        strong: list[BodyChange] = []
        supporting: list[BodyChange] = []
        for span in spans:
            text = span.text.strip()
            if not text:
                continue
            if span.span_type in _SELF_REPORT:
                # First-hand: this character saying it about themselves.
                if not _is_speaker(span, speaker_keys) or not _speaks_of_self(text):
                    continue
            elif span.span_type in _NARRATION:
                if not _near(blocks, span.block_index):
                    continue
            else:
                continue
            other = _about_someone_else(text, target_id, cast)
            if other is not None:
                if report is not None:
                    report.rejected_other_character += 1
                continue
            for kind, cue, is_strong in _cues(text):
                onset = _onset_block(spans, span.block_index, blocks, others)
                change = BodyChange(
                    chapter=chapter,
                    block_index=span.block_index,
                    onset_block=onset,
                    story_pos=chapter + onset / max(n_blocks, 1),
                    kind=kind,
                    cue=cue,
                    passage=_context_passage(spans, span.block_index),
                )
                if is_strong:
                    strong.append(change)
                else:
                    supporting.append(change)

        # **Alternatives, not one shot.** LOTM chapter 1 contains both
        # "C-could I have transmigrated?" (a character speculating) and
        # "memories began flooding him" (the narrator stating it), and the
        # first is much the weaker evidence. Keeping only the earliest cue in
        # the chapter meant a model veto on the weak one threw away the
        # chapter, taking the strong one with it. `detect_body_changes` now
        # tries them in order and stops at the first the model confirms.
        alternatives = strong or (supporting if len(supporting) >= 2 else [])
        alternatives = _distinct_blocks(alternatives)[:_MAX_PER_CHAPTER]
        if not alternatives:
            continue
        chosen = alternatives[0]

        # A change with no story left after it explains nothing and mints a
        # body nobody is ever shown in.
        after = [c for c in chapters if c > chosen.chapter]
        after_blocks = sorted(b for b in blocks if b > chosen.block_index)
        same_chapter_life = len(after_blocks) >= _MIN_SAME_CHAPTER_BLOCKS_AFTER
        if not same_chapter_life and len(after) < _MIN_CHAPTERS_AFTER and last_chapter - chosen.chapter < 1:
            if report is not None:
                report.rejected_no_life_after += 1
            continue
        # The rule above reads chapters after the change, so a book cut at the change rejects it: LotM's Benson
        # changes body at ch30.24 and is next seen at ch39 (`echotales faithfulness`, 2026-10-18). Record where the
        # rule is first met so a prefix-causal build can stamp the change as learned there, not at the change.
        meets = [c for i, c in enumerate(after) if i + 1 >= _MIN_CHAPTERS_AFTER or c - chosen.chapter >= 1]
        if same_chapter_life:
            # Stamped even when a later chapter would also qualify, so a build cut at this chapter and a whole-volume
            # build agree on the confirmation point (Spec 07 prefix parity).
            alternatives = [
                dataclasses.replace(a, confirmed_at=chosen.chapter, confirmed_block=after_blocks[0])
                for a in alternatives
            ]
        else:
            alternatives = [dataclasses.replace(a, confirmed_at=meets[0], confirmed_block=None) for a in alternatives]
        chosen = alternatives[0]

        # **Echo folding, and the corpus made this rule much stricter than
        # the first draft.** Fang Yuan's rebirth is referred back to in
        # chapters 2, 19, 71, 105, 135, 145, 187 and 198 -- a distance window
        # alone gave him eight bodies. A character who has already been
        # reborn *once* talking about being reborn again is, overwhelmingly,
        # the same event being recalled, so a second cue of a kind already
        # accepted is folded no matter how far away it is. A cue of a
        # genuinely different kind (reborn, then later possessed) is still a
        # new candidate, subject to the distance window.
        seen_kinds = {c.kind for c in candidates}
        too_close = candidates and chosen.chapter - candidates[-1].chapter <= _ECHO_CHAPTERS
        if chosen.kind in seen_kinds or too_close:
            if report is not None:
                report.echoes_folded += 1
            continue
        candidates.extend(alternatives)

    return candidates


def _build_prompt(label: str, change: BodyChange) -> str:
    return "\n".join(
        [
            f"Character: {label}",
            f"Chapter {change.chapter:g}, passage:",
            f'  "{change.passage}"',
            "",
            "Does this passage narrate this character's body CHANGING -- being "
            "reborn into a younger body, transmigrating into someone else's, "
            "being possessed, or swapping bodies?",
            "Answer false if it merely refers back to a change that happened "
            "earlier, or describes someone else's change.",
            "",
            'Return only JSON: {"changed": true|false, '
            f'"kind": one of {list(CHANGE_KINDS)}, '
            '"new_body_label": "short name for the character in the NEW body, '
            'or empty", "reason": "one short sentence"}',
        ]
    )


def _clean_label(raw: str, fallback: str) -> str:
    """A body label the model may have invented, or a safe fallback."""
    label = " ".join(str(raw or "").split())[:60]
    if not label or not any(ch.isalpha() for ch in label):
        return fallback
    # A sentence is a reason, not a label.
    if len(label.split()) > 6 or label.rstrip().endswith("."):
        return fallback
    return label


def detect_body_changes(
    store: Store,
    novel_id: str,
    entity: object,
    *,
    client: object | None = None,
    report: SplitReport | None = None,
    cast: dict[str, str] | None = None,
) -> list[BodyChange]:
    """Confirmed body changes for one entity, earliest first.

    Without `client` the lexical candidates stand as-is (the `--no-llm` path,
    marked `source="lexicon"`, one per chapter); with one, the alternatives
    within a chapter are tried in order and the first the model confirms wins
    -- at most one body change per chapter either way, because a chapter that
    changes a character's body twice is not something this corpus contains.
    """
    target_id = str(entity.id)  # type: ignore[attr-defined]
    label = str(entity.canonical_label)  # type: ignore[attr-defined]
    candidates = find_change_candidates(
        store, novel_id, target_id, report=report, cast=cast
    )
    by_chapter: dict[float, list[BodyChange]] = {}
    for change in candidates:
        by_chapter.setdefault(change.chapter, []).append(change)

    if report is not None:
        report.candidates += len(by_chapter)
    if not candidates or client is None:
        return [group[0] for _ch, group in sorted(by_chapter.items())]


    confirmed: list[BodyChange] = []
    for _chapter, group in sorted(by_chapter.items()):
        for change in group:
            if _adjudicate(
                store,
                novel_id,
                target_id,
                label,
                change,
                client=client,
                report=report,
                confirmed=confirmed,
            ):
                break
    return confirmed


# ---------------------------------------------------------------------------
# Section 3: permanent injury (not a rebirth/regression -- a lasting change
# to the SAME body, e.g. a lost limb, that render/scene_state.py's transient
# ladder (Section 2.4) must not silently absorb and forget by the next panel)
# ---------------------------------------------------------------------------

#: Permanent-injury phrasing, distinct from Section 2.4's transient wording
#: ("was bleeding," "a deep gash") -- calibrated against this pipeline's own
#: real `attribute` evidence (Section 0.5's extraction run over the full RI
#: volume), not invented examples. **That run found exactly one weak
#: candidate** -- `self24:body1 distinguishing_features="long scar",
#: attested ch109` -- and zero of the dramatic "lost an arm" style events a
#: task brief had assumed existed. This vocabulary is standard English
#: permanence-marking (a subordinate clause asserting duration/irreversibility:
#: "would never," "for the rest of his life," "never healed"), not a
#: RI-specific rule mined from many real examples the way `_STRONG_RE`/
#: `_SUPPORTING_RE` above were -- there simply isn't a corpus of confirmed
#: real permanent-injury passages in this novel (at this processed range) to
#: mine a comparable rule from. State that plainly rather than overclaiming
#: real-data calibration this module's other detectors can genuinely claim.
#: **`self6:body2` (Shen Cui, ch11) confirmed the risk this list has to
#: guard against, live.** The first draft included a bare "for the rest of
#: his/her life" pattern; the real run matched it against "Shen Cui vowed
#: she would never forget his eyes for the rest of her life" -- a figure of
#: speech about memory, not a physical injury, and it minted a second body
#: for her on nothing. Removed rather than narrowed with a workaround,
#: since a phrase this generic cannot be anchored reliably without an
#: injury noun nearby, and every pattern below is specific enough on its
#: own not to need it. Left as a documented false positive rather than
#: silently deleted, per this pipeline's "verified, not asserted" norm --
#: this is exactly the kind of finding that belongs here, not just in a
#: commit message.
_PERMANENT_INJURY_RE: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\blost\s+(?:his|her|their|its)\s+(?:arm|hand|leg|foot|eye|ear)\b", re.I), "lost_limb"),
    (re.compile(r"\bwould\s+never\s+(?:walk|see|hear|speak|move)\s+again\b", re.I), "permanent_disability"),
    (re.compile(r"\b(?:the\s+)?wound\s+never\s+healed\b", re.I), "unhealed_wound"),
    (re.compile(r"\bscar\s+(?:remained|would remain)\b", re.I), "permanent_scar"),
    (re.compile(r"\b(?:blinded|crippled|maimed)\s+(?:for life|permanently)\b", re.I), "permanent_disability"),
    (re.compile(r"\bmissing\s+(?:an?\s+)?(?:arm|hand|leg|foot|eye|ear)\b", re.I), "missing_limb"),
]


def is_permanent_injury_phrasing(text: str) -> bool:
    """True if `text` asserts a lasting, irreversible physical change --
    never a transient wound (Section 2.4's ladder handles those). See this
    section's module-level comment for calibration honesty: this is general
    English permanence-marking, not a rule mined from many confirmed real
    RI passages, because the real extraction run found essentially none."""
    return _permanent_injury_kind(text) is not None


def _permanent_injury_kind(text: str) -> str | None:
    for pattern, kind in _PERMANENT_INJURY_RE:
        if pattern.search(text):
            return kind
    return None


def find_permanent_injury_candidates(
    store: Store, novel_id: str, target_id: str, *, cast: dict[str, str] | None = None
) -> list[BodyChange]:
    """Lexical candidates for a permanent injury, using the same
    presence/self-report/narration filtering `find_change_candidates` uses
    for regression -- same precision discipline, different phrasing
    vocabulary. Generous is not the goal here the way it is for regression:
    with only one weak real example to calibrate against, this stays a
    narrow fixed-pattern match rather than a broad cue list a model then
    vetoes, since there is no real-data-backed veto step to build for this
    yet (Section 3's own scope note: `detect_body_changes`'s LLM
    adjudication step is not duplicated here without evidence to justify
    it)."""
    present = _blocks_present(store, novel_id, target_id)
    if not present:
        return []
    speaker_keys = _speaker_keys(store, novel_id, target_id)
    cast = cast_labels(store, novel_id) if cast is None else cast

    candidates: list[BodyChange] = []
    for chapter, blocks in sorted(present.items()):
        spans = store.get_spans(novel_id, chapter)
        if not spans:
            continue
        n_blocks = max(s.block_index for s in spans) + 1
        for span in spans:
            text = span.text.strip()
            if not text:
                continue
            if span.span_type in _SELF_REPORT:
                if not _is_speaker(span, speaker_keys) or not _speaks_of_self(text):
                    continue
            elif span.span_type in _NARRATION:
                if not _near(blocks, span.block_index):
                    continue
            else:
                continue
            if _about_someone_else(text, target_id, cast) is not None:
                continue
            kind = _permanent_injury_kind(text)
            if kind is None:
                continue
            candidates.append(
                BodyChange(
                    chapter=chapter,
                    block_index=span.block_index,
                    story_pos=chapter + span.block_index / n_blocks,
                    kind=kind,
                    cue=text[:120],
                    passage=text,
                    source="lexicon",
                )
            )
    return candidates


def detect_permanent_injuries(
    store: Store, novel_id: str, entity: object, *, prominence: Prominence
) -> list[BodyChange]:
    """Permanent-injury `BodyChange`s for one entity, or `[]` if out of
    scope (Section 3.1: PRINCIPAL/RECURRING only -- an INCIDENTAL entity is
    never tracked across panels via a persistent body record, so a
    permanent-injury boundary would have no consumer). Feed the result into
    the SAME `epochs_for`/`write_epochs` call `persona/build.py` already
    makes for regression `BodyChange`s (merge the two lists, sort by
    `story_pos`) -- this is the "exact same event mechanism" Section 3.3
    calls for, not a parallel body-creation path."""
    if prominence not in (Prominence.PRINCIPAL, Prominence.RECURRING):
        return []
    return find_permanent_injury_candidates(store, novel_id, str(entity.id))  # type: ignore[attr-defined]


def _adjudicate(
    store: Store,
    novel_id: str,
    target_id: str,
    label: str,
    change: BodyChange,
    *,
    client: object,
    report: SplitReport | None,
    confirmed: list[BodyChange],
) -> bool:
    """Put one candidate to the model; append and return True if it holds."""
    from echotales.pipeline.llm.tasks import Task

    try:
        result = client.complete(  # type: ignore[attr-defined]
            Task.PERSONA_SPLIT,
            _build_prompt(label, change),
            BodyChangeVerdict,
            system=SYSTEM,
            novel_id=novel_id,
        )
    except Exception as exc:
        log.warning("body-change check failed for %s: %s", target_id, exc)
        if report is not None:
            report.failures += 1
        # Keep the lexical candidate rather than silently dropping a real
        # split because a model call timed out.
        confirmed.append(change)
        return True

    verdict = result.value
    if not verdict.changed:
        if report is not None:
            report.vetoed_by_model += 1
        return False
    kind = verdict.kind if verdict.kind in CHANGE_KINDS else change.kind
    confirmed.append(
        BodyChange(
            chapter=change.chapter,
            block_index=change.block_index,
            story_pos=change.story_pos,
            kind=kind,
            cue=change.cue,
            passage=change.passage,
            new_body_label=_clean_label(verdict.new_body_label, ""),
            source="llm",
            # Dropped before, so a model-confirmed change lost its confirmation point and was learned at the change.
            confirmed_at=change.confirmed_at,
            confirmed_block=change.confirmed_block,
            onset_block=change.onset_block,
        )
    )
    return True


# ---------------------------------------------------------------------------
# epochs
# ---------------------------------------------------------------------------


def _chapter_end_exclusive(chapter: float) -> float:
    """Chapter N's evidence runs to ``N + 1.0``, the exclusive end `FuzzyInterval.contains` expects.

    Stamping whole-chapter ``N`` made every position inside the chapter (1.5 in ch1) only PLAUSIBLE, so the one
    chapter a character was actually seen in could not be CERTAIN. A fractional chapter (an interlude) is left alone."""
    return float(math.floor(chapter) + 1) if chapter == math.floor(chapter) else float(chapter)


def _confirm_pos(chapter: float | None, block: int | None) -> DiscoursePosition | None:
    """Discourse position at which a change is learned. A block pins it inside an integer chapter; otherwise a
    confirmation in chapter 12.5 is known from 13, never from 12."""
    if chapter is None:
        return None
    if block is not None and int(chapter) == chapter:
        return DiscoursePosition(chapter=int(chapter), offset=block)
    return DiscoursePosition(chapter=math.ceil(chapter), offset=0)


def epochs_for(
    self_id: str,
    label: str,
    first_pos: float,
    changes: list[BodyChange],
    *,
    last_pos: float | None = None,
) -> list[BodyEpoch]:
    """Contiguous body epochs covering this character's whole appearance.

    Always returns at least one epoch, so a character with no detected change
    is described by exactly the same structure as one with three -- callers
    never need a special case for "unsplit".
    """
    epochs: list[BodyEpoch] = []
    start = first_pos
    cause = "first attested"
    evidence = ""
    started: float | None = None
    started_block: int | None = None
    for index, change in enumerate(
        [c for c in changes if c.story_pos > first_pos], start=1
    ):
        epochs.append(
            BodyEpoch(
                index=index,
                persona_id=f"{self_id}:body{index}",
                body_label=label if index == 1 else f"{label} (body {index})",
                from_pos=start,
                to_pos=change.story_pos,
                cause=cause,
                evidence=evidence,
                started_confirmed_at=started,
                ended_confirmed_at=change.confirmed_at,
                ended_chapter=change.chapter,
                started_confirmed_block=started_block,
                ended_confirmed_block=change.confirmed_block,
            )
        )
        start = change.story_pos
        cause = change.kind
        evidence = change.evidence
        label = change.new_body_label or label
        started = change.confirmed_at
        started_block = change.confirmed_block

    index = len(epochs) + 1
    epochs.append(
        BodyEpoch(
            index=index,
            persona_id=f"{self_id}:body{index}",
            body_label=label if index == 1 else f"{label} (body {index})",
            from_pos=start,
            to_pos=None,
            cause=cause,
            evidence=evidence,
            last_evidence=last_pos,
            started_confirmed_at=started,
            started_confirmed_block=started_block,
        )
    )
    return epochs


def write_epochs(
    store: Store,
    novel_id: str,
    entity: object,
    epochs: list[BodyEpoch],
    *,
    observer_id: str,
    notes: str = "",
    prefix_causal: bool = False,
) -> None:
    """Persist a persona and binding per epoch.

    Every binding used to be learned at its body's first chapter, including the body a change starts and the end a
    change puts on the previous body -- though `find_change_candidates` accepts a change only once the character is
    seen after it. With `prefix_causal`, a change is learned where it is confirmed (`BodyChange.confirmed_at`): the
    new body's binding is stamped there, and the old body is written twice, open-ended as a reader before the
    confirmation knows it and closed at the change from the confirmation on (`core.state.current_bindings` keeps the
    later one). Off, the output is what it always was.
    """
    for epoch in epochs:
        pos = DiscoursePosition(chapter=float(int(epoch.from_pos)), offset=0)
        store.add_persona(
            Persona(
                id=epoch.persona_id,
                novel_id=novel_id,
                body_label=epoch.body_label,
                first_attested_pos=pos,
                notes="; ".join(p for p in (notes, epoch.cause, epoch.evidence) if p),
            )
        )
        learned = pos
        revisions = [(epoch.interval, pos)]
        start_learned = _confirm_pos(epoch.started_confirmed_at, epoch.started_confirmed_block)
        end_learned = _confirm_pos(epoch.ended_confirmed_at, epoch.ended_confirmed_block)
        # A same-chapter confirmation is a block-level fact, so it applies without `prefix_causal`: the old body would
        # otherwise stay open for the rest of the chapter the change is in.
        if prefix_causal or epoch.started_confirmed_block is not None or epoch.ended_confirmed_block is not None:
            learned = max(pos, start_learned) if start_learned is not None else pos
            revisions = [(epoch.interval, learned)]
            if end_learned is not None and end_learned > learned:
                prov_end = max(
                    epoch.from_pos,
                    _chapter_end_exclusive(epoch.ended_chapter) if epoch.ended_chapter is not None else epoch.from_pos,
                )
                provisional = FuzzyInterval.open_ended(epoch.from_pos, last_evidence=prov_end)
                revisions = [(provisional, learned), (epoch.interval, end_learned)]
        for interval, learned_at in revisions:
            store.add_self_persona_binding(
                SelfPersonaBinding(
                    self_id=str(entity.id),  # type: ignore[attr-defined]
                    persona_id=epoch.persona_id,
                    interval=interval,
                    learned_at_pos=learned_at,
                    observer_id=observer_id,
                )
            )


# ---------------------------------------------------------------------------
# lookup -- the render-time half
# ---------------------------------------------------------------------------


def persona_at(
    store: Store,
    self_id: str,
    position: float | None = None,
    *,
    known_by: DiscoursePosition | None = None,
) -> str:
    """Which body this consciousness is in at `position`.

    This is the accessor every consumer of persona attributes should use
    instead of `f"{self_id}:body1"`. It is deliberately total: a store with no
    bindings at all (every database built before this module existed) still
    gets `:body1` back, so nothing breaks on an old graph -- it simply does
    not benefit.

    `position=None` means "the latest body", which is the right default for a
    question that is not about a moment (a cast list, a CLI dump).
    """
    # `known_by`: only bindings the reader has learned by then. A change confirmed at chapter 5 is not a fact at
    # chapter 3 (`write_epochs(prefix_causal=True)`), so a reader-position caller must not be handed the new body.
    known = [
        b
        for b in store.get_self_persona_bindings(self_id=self_id)
        if known_by is None or b.learned_at_pos <= known_by
    ]
    bindings = [b for b in current_bindings(known) if store.get_persona(b.persona_id) is not None]
    if not bindings:
        return f"{self_id}:body1"
    bindings.sort(key=lambda b: b.interval.from_lb)
    if position is None:
        return bindings[-1].persona_id

    certain = [
        b for b in bindings if b.interval.contains(position) is Certainty.CERTAIN
    ]
    if certain:
        return certain[-1].persona_id
    plausible = [b for b in bindings if b.interval.contains(position).is_possible]
    if plausible:
        return plausible[-1].persona_id
    # Before the character's first appearance: their first body is the only
    # honest answer, and returning nothing would make a caller invent one.
    return bindings[0].persona_id


def standing_values(
    store: Store,
    persona_id: str,
    *,
    known_by: DiscoursePosition | None = None,
    position: float | None = None,
) -> dict[str, str]:
    """One value per attribute key: the standing row learned latest (at or before `known_by`).

    `build_personas(prefix_causal=True)` writes a trait as several revisions of one key, each stamped by the chapter
    its evidence reaches (docs/research/PREFIX_FAITHFULNESS/REPORT.md 4.4). The readers that built
    `{a.key: a.value for a in get_attributes(...)}` kept whichever row SQLite returned last -- the latest revision
    only because rows happen to come back in insertion order, and the webview dashboard showed every revision as a
    separate trait. This picks by `learned_at_pos` explicitly, the same rule `state_of` applies. `known_by=None` is
    the whole-novel answer (a reference sheet, a voice that must be cast before the narration states the gender);
    a reader-position caller passes the reader's discourse position. `position` keeps `reference_gen`'s existing
    story-time filter on the interval start.
    """
    best: dict[str, tuple[float, DiscoursePosition, str]] = {}
    for a in store.get_attributes(TargetKind.PERSONA, persona_id):
        if not a.is_standing:
            continue
        if known_by is not None and a.learned_at_pos > known_by:
            continue
        if position is not None and a.interval.from_lb > position:
            continue
        # Story start first, learned time second (see `reference_gen.appearance_of`): a default trait learned late must
        # not beat a change that started earlier in the story. Equal story starts keep the learned-latest rule.
        prev = best.get(a.key)
        if prev is None or (a.interval.from_lb, a.learned_at_pos) >= (prev[0], prev[1]):
            best[a.key] = (a.interval.from_lb, a.learned_at_pos, a.value)
    return {k: v for k, (_from, _pos, v) in best.items()}


def bodies_of(store: Store, self_id: str) -> list[tuple[str, FuzzyInterval]]:
    """Every body this self has had, earliest first."""
    bindings = sorted(
        current_bindings(store.get_self_persona_bindings(self_id=self_id)),
        key=lambda b: b.interval.from_lb,
    )
    return [(b.persona_id, b.interval) for b in bindings]


def is_split(store: Store, self_id: str) -> bool:
    """True when this character occupies more than one body over the story."""
    return len({b.persona_id for b in store.get_self_persona_bindings(self_id=self_id)}) > 1


def split_selves(store: Store, novel_id: str) -> dict[str, list[str]]:
    """`self_id -> [persona_id, ...]` for every character with a body change.

    The ablation figure (Section 10 item 11b) needs exactly this list: the characters
    a flat pipeline gets wrong.
    """
    out: dict[str, list[str]] = {}
    for entity in store.all_selves(novel_id):
        if entity.kind is not TargetKind.SELF:
            continue
        personas = [p for p, _i in bodies_of(store, entity.id)]
        if len(personas) > 1:
            out[entity.id] = personas
    return out
