"""Generic narrative-frame segmentation (replan Phase D, R039).

A letter, a dream, a prediction or a bracketed system line is evidence that
something was written, dreamed or foretold *in a frame*; it is not a fact of
the primary world. This module finds those frames from surface cues only and
writes `frame_type`, `parent_segment_id` and `frame_reliability` onto the
chapter's tiling segments, so mention detection and fact projection (which key
to segment ids) see frames from the start rather than having them retrofitted.

Genre-neutral by construction: every cue is a document, speech or narration
convention of English prose (salutation and sign-off, dated headers, "the note
read:", bracketed lines, the dream/memory markers `markers.py` already owns).
No cue names a character, place or world term of any novel.

Precision over recall (non-negotiable 9): a missed frame leaves text in the
primary frame, which is today's behaviour; a false frame hides real world facts
from projection. Hence cues need an anchor (both ends of a letter, a header plus
a first-person body, an intro line plus a quoted body) rather than one keyword.
The synthetic gate (`scripts/eval/frame_suite.py`) measures this and the setting
`frame_segmentation` stays False until precision >= 0.9.

Segments keep the block-tiling invariant (`check_segment_tiling`): a frame run
inside a base segment *splits* it into before/frame/after pieces rather than
overlapping it, and `parent_segment_id` points at the first piece of the
enclosing frame to express nesting.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from echotales.core.enums import BlockType, FrameType, SegmentType
from echotales.core.models import Block, Chapter, NarrativeSegment
from echotales.pipeline.segment.markers import MarkerKind, find_markers

#: Base-segment type (from markers) -> frame. PROPHECY has no marker today but is mapped for LLM-proposed segments.
_FRAME_FOR_SEGMENT: dict[SegmentType, FrameType] = {
    SegmentType.FLASHBACK_OWN: FrameType.MEMORY,
    SegmentType.REGRESSION_PRIOR_LOOP: FrameType.MEMORY,
    SegmentType.DREAM_OTHER: FrameType.DREAM,
    SegmentType.VISION: FrameType.VISION,
    SegmentType.PROPHECY: FrameType.PREDICTION,
    SegmentType.ILLUSION: FrameType.VISION,
}

_OPEN_QUOTES = "\"“‘「『"
_CLOSE_QUOTES = "\"”’」』"

_MONTHS = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?"
    r"|nov(?:ember)?|dec(?:ember)?)"
)
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"

_SALUTATION = re.compile(
    r"^\s*(?:my\s+)?(?:dearest|dear|beloved|esteemed|respected)\s+[A-Z][\w'’-]+(?:\s+[A-Z][\w'’-]+){0,2}\s*[,:]", re.I
)
_SALUTATION_CASED = re.compile(r"^\s*(?:To whom it may concern|To the (?:Honou?rable|Esteemed) [A-Z][\w'’-]+)\s*[,:]")
_SIGNOFF = re.compile(
    r"^\s*(?:yours(?:\s+(?:truly|sincerely|faithfully|ever|always))?|sincerely|faithfully|respectfully|affectionately"
    r"|(?:with\s+)?love(?:\s+always)?|with (?:regards|gratitude)|warm(?:est)? regards|best wishes|kind regards|ever yours"
    r"|your\s+(?:loving|devoted|obedient|humble|faithful|affectionate)\s+\w+)\b[^\n]{0,40}$",
    re.I,
)
_DIARY_HEADER = re.compile(
    rf"^\s*(?:(?:day|entry|log)\s+\d+|{_WEEKDAY}(?:[,.]?\s+{_MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?)?"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTHS}\b(?:\s+\d{{2,4}})?|{_MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s+\d{{2,4}})?)"
    r"\s*[.,:]?\s*$",
    re.I,
)
_FIRST_PERSON = re.compile(r"\b(?:I|my|me|I'm|I've|I’m|I’ve|myself)\b")

# Intro lines ("The note read:") that hand over to quoted or italic text.
_INTRO_ENDS_COLON = re.compile(r":\s*[\"“‘]?\s*$")
_INTROS: tuple[tuple[re.Pattern[str], FrameType, float], ...] = (
    (re.compile(r"\b(?:letter|note|message|missive|telegram|postcard|e-?mail|memo)\b.*\b(?:read|said|ran|went|began|wrote)\b|\bwrote\b", re.I), FrameType.LETTER, 0.75),
    (re.compile(r"\b(?:diary|journal)\b.*\b(?:read|said|ran|went|began|wrote|entry)\b|\bentry\b.*\b(?:read|said|ran|wrote)\b", re.I), FrameType.DIARY, 0.75),
    (re.compile(r"\b(?:inscription|plaque|notice|decree|report|contract|poster|sign|scroll|newspaper|headline|pamphlet|document|ledger)\b.*\b(?:read|said|ran|stated|declared)\b", re.I), FrameType.DOCUMENT, 0.75),
    (re.compile(r"\b(?:oracle|seer|soothsayer|fortune[- ]?teller|augur|diviner)\b.*\b(?:said|spoke|intoned|declared|foretold|whispered)\b", re.I), FrameType.DIVINATION, 0.7),
    (re.compile(r"\b(?:story|tale|fable|parable)\b.*\b(?:began|went|ran|told|tell|tells)\b|\btold\s+(?:\w+\s+){1,3}(?:a|the)\s+(?:story|tale|fable|parable)\b", re.I), FrameType.EMBEDDED_STORY, 0.7),
    (re.compile(r"\blegend\b.*\b(?:said|went|ran|told|tell|tells|goes|began)\b", re.I), FrameType.LEGEND, 0.7),
)

_DIVINER = re.compile(
    r"\b(?:oracle|seer|soothsayer|fortune[- ]?teller|augur|diviner|tarot|crystal ball|tea leaves|astrologer|horoscope)\b", re.I
)
_FUTURE = re.compile(r"\b(?:will|shall|is destined|would one day|foretold|prophesi[sz]ed|predicted|foresaw)\b", re.I)
_PREDICTION = re.compile(r"\b(?:predicted|forecast|prophesi[sz]ed|foretold|prophecy)\b[^.!?]{0,120}\b(?:will|shall)\b", re.I)
_HYPOTHETICAL_START = re.compile(r"^\s*(?:imagine|suppose|what if|picture this)\b", re.I)
_COUNTERFACTUAL = re.compile(r"\bif\b[^.!?]{0,80}\bhad\b[^.!?]{0,80}\bwould (?:have|be|never)\b", re.I)
_LEGEND_CUE = re.compile(r"\b(?:long ago,? (?:there|in)|it is said that|the legend (?:goes|says|tells)|in the beginning,? (?:there|the))\b", re.I)
_STORY_CUE = re.compile(r"\b(?:once upon a time|the story goes|the tale goes)\b", re.I)
# A quotation inside a quotation: outer opening mark, then an inner single-quoted run of >= 3 words.
_NESTED_QUOTE = re.compile(r"^\s*[\"“][^\"”]*?(?:(?<=\s)|(?<=[\"“]))['‘]([^'’‘]+?\s[^'’‘]+?\s[^'’‘]+?)['’](?=[\s.,;!?\"”])")
_BRACKETED = re.compile(r"^\s*(?:\[[^\]\n]{5,}\]|【[^】\n]{3,}】|<[^>\n]{5,}>)\s*$")


@dataclass(frozen=True, slots=True)
class FrameRun:
    frame_type: FrameType
    lo: int  # first block index (inclusive)
    hi: int  # last block index (inclusive)
    reliability: float
    cue: str = ""


def _starts_quoted(text: str) -> bool:
    return bool(text.strip()) and text.strip()[0] in _OPEN_QUOTES


def _closes(text: str) -> bool:
    return bool(text.strip()) and text.strip()[-1] in _CLOSE_QUOTES


def _italic_fraction(b: Block) -> float:
    n = len(b.text)
    return sum(hi - lo for lo, hi in b.italic_ranges) / n if n else 0.0


def _is_body(b: Block) -> bool:
    """A block that can carry quoted or italicised document text after an intro line."""
    return _starts_quoted(b.text) or _italic_fraction(b) >= 0.7


def _words(text: str) -> int:
    return len(text.split())


def _system_runs(blocks: list[Block]) -> list[FrameRun]:
    runs: list[FrameRun] = []
    for b in blocks:
        if b.block_type is BlockType.SYSTEM_WINDOW:
            rel, cue = 0.9, "system_window"
        elif _BRACKETED.match(b.text) and re.search(r"[A-Za-z]{4}", b.text):
            rel, cue = 0.8, "bracketed_line"
        else:
            continue
        if runs and runs[-1].hi == b.index - 1:
            runs[-1] = FrameRun(FrameType.SYSTEM_MESSAGE, runs[-1].lo, b.index, min(runs[-1].reliability, rel), cue)
        else:
            runs.append(FrameRun(FrameType.SYSTEM_MESSAGE, b.index, b.index, rel, cue))
    return runs


def _letter_runs(blocks: list[Block]) -> list[FrameRun]:
    """Salutation ... sign-off, both ends required (a lone "Dear" is ordinary speech or narration)."""
    runs: list[FrameRun] = []
    pos = 0
    while pos < len(blocks):
        b = blocks[pos]
        if b.block_type is not BlockType.DIALOGUE and (_SALUTATION.match(b.text) or _SALUTATION_CASED.match(b.text)) and not _starts_quoted(b.text):
            for j in range(pos + 1, min(pos + 16, len(blocks))):
                t = blocks[j].text
                if len(t) < 90 and _SIGNOFF.match(t) and not _starts_quoted(t):
                    hi = j
                    if j + 1 < len(blocks) and _words(blocks[j + 1].text) <= 4 and not _starts_quoted(blocks[j + 1].text):
                        hi = j + 1
                    runs.append(FrameRun(FrameType.LETTER, b.index, blocks[hi].index, 0.9, "salutation+signoff"))
                    pos = hi
                    break
        pos += 1
    return runs


def _diary_runs(blocks: list[Block]) -> list[FrameRun]:
    runs: list[FrameRun] = []
    pos = 0
    while pos < len(blocks):
        b = blocks[pos]
        if _words(b.text) <= 7 and _DIARY_HEADER.match(b.text):
            end = pos
            for j in range(pos + 1, min(pos + 11, len(blocks))):
                t = blocks[j].text
                if _DIARY_HEADER.match(t) and _words(t) <= 7:
                    break
                if _starts_quoted(t) or not _FIRST_PERSON.search(t):
                    break
                end = j
            if end > pos:
                runs.append(FrameRun(FrameType.DIARY, b.index, blocks[end].index, 0.85, "dated_header+first_person"))
                pos = end
        pos += 1
    return runs


def _intro_runs(blocks: list[Block]) -> list[FrameRun]:
    runs: list[FrameRun] = []
    for pos, b in enumerate(blocks[:-1]):
        if _starts_quoted(b.text) or not _INTRO_ENDS_COLON.search(b.text) or _words(b.text) > 30:
            continue
        for pat, frame, rel in _INTROS:
            if pat.search(b.text):
                nxt = blocks[pos + 1]
                if not _is_body(nxt):
                    break
                end = pos + 1
                # Continued-quote convention: a speech spanning paragraphs leaves all but the last unclosed.
                while end + 1 < len(blocks) and _starts_quoted(blocks[end + 1].text) and not _closes(blocks[end].text):
                    end += 1
                runs.append(FrameRun(frame, blocks[pos + 1].index, blocks[end].index, rel, "intro_line"))
                break
    return runs


def _memory_runs(blocks: list[Block]) -> list[FrameRun]:
    """A flashback opener closed by an explicit exit marker within 12 blocks.

    `markers.py` keeps flashback openers below the promotion threshold because "years ago" is ordinary speech
    ("years ago" fires in dialogue constantly), so the opener alone never opens a segment. Requiring the closing
    marker as well is the corroboration that makes a bounded run safe to frame; an unclosed opener stays PRIMARY.
    """
    runs: list[FrameRun] = []
    skip_to = -1
    for pos, b in enumerate(blocks):
        if b.index <= skip_to or _starts_quoted(b.text):
            continue
        if not any(m.kind is MarkerKind.ENTER_FLASHBACK for m in find_markers(b.text, b.index)):
            continue
        for j in range(pos + 2, min(pos + 13, len(blocks))):
            if any(m.kind is MarkerKind.EXIT_FLASHBACK for m in find_markers(blocks[j].text, blocks[j].index)):
                runs.append(FrameRun(FrameType.MEMORY, b.index, blocks[j].index, 0.7, "flashback_open+close"))
                skip_to = blocks[j].index
                break
    return runs


def _single_block_runs(blocks: list[Block]) -> list[FrameRun]:
    runs: list[FrameRun] = []
    for pos, b in enumerate(blocks):
        t = b.text
        if b.block_type in (BlockType.SYSTEM_WINDOW, BlockType.HEADING):
            continue
        quoted = _starts_quoted(t)
        if _DIVINER.search(t) and _FUTURE.search(t):
            runs.append(FrameRun(FrameType.DIVINATION, b.index, b.index, 0.7, "diviner+future"))
        elif _PREDICTION.search(t):
            runs.append(FrameRun(FrameType.PREDICTION, b.index, b.index, 0.65, "prediction_verb+future"))
        elif not quoted and _HYPOTHETICAL_START.match(t):
            runs.append(FrameRun(FrameType.HYPOTHETICAL, b.index, b.index, 0.7, "imagine_suppose"))
        elif not quoted and _COUNTERFACTUAL.search(t) and t.count(".") + t.count("!") + t.count("?") <= 2:
            runs.append(FrameRun(FrameType.COUNTERFACTUAL, b.index, b.index, 0.6, "if_had_would_have"))
        elif quoted and (_STORY_CUE.search(t) or _LEGEND_CUE.search(t)):
            frame = FrameType.EMBEDDED_STORY if _STORY_CUE.search(t) else FrameType.LEGEND
            end = pos
            while end + 1 < len(blocks) and not _closes(blocks[end].text) and _starts_quoted(blocks[end + 1].text):
                end += 1
            runs.append(FrameRun(frame, b.index, blocks[end].index, 0.7, "story_cue_in_quote"))
        elif quoted and _NESTED_QUOTE.match(t):
            runs.append(FrameRun(FrameType.DIALOGUE, b.index, b.index, 0.6, "nested_quotation"))
    return runs


def detect_frame_runs(chapter: Chapter) -> list[FrameRun]:
    """Cue-detected frame runs (not dream/memory/vision, which come from the marker segments)."""
    # Only story content: on P&P ch1-20 a bracketed `[Copyright ...]` page footer (NON_DIEGETIC) was read as a system
    # message eight times before this filter.
    blocks = [b for b in chapter.blocks if b.block_type.is_story_content]
    runs = (
        _system_runs(blocks)
        + _letter_runs(blocks)
        + _diary_runs(blocks)
        + _intro_runs(blocks)
        + _memory_runs(blocks)
        + _single_block_runs(blocks)
    )
    # Overlap policy: the more reliable run wins; a run fully inside an accepted one is kept as its child.
    runs.sort(key=lambda r: (-r.reliability, r.hi - r.lo))
    accepted: list[FrameRun] = []
    for r in runs:
        clash = False
        for a in accepted:
            if r.hi < a.lo or r.lo > a.hi:
                continue
            if a.lo <= r.lo and r.hi <= a.hi and (r.lo, r.hi) != (a.lo, a.hi):
                continue
            clash = True
            break
        if not clash:
            accepted.append(r)
    return sorted(accepted, key=lambda r: (r.lo, -r.hi))


def _piece(seg: NarrativeSegment, lo: int, hi: int, tag: str, **update: object) -> NarrativeSegment:
    span = max(seg.offset_to - seg.offset_from, 1)
    seq_span = seg.story_seq_to - seg.story_seq_from
    return seg.model_copy(
        update={
            "id": f"{seg.novel_id}:{seg.chapter_from:g}:{tag}{lo}",
            "offset_from": lo,
            "offset_to": hi,
            "story_seq_from": seg.story_seq_from + seq_span * (lo - seg.offset_from) / span,
            "story_seq_to": seg.story_seq_from + seq_span * (hi - seg.offset_from) / span,
            **update,
        }
    )


def apply_frames(chapter: Chapter, base: list[NarrativeSegment], *, classes: frozenset[FrameType] | None = None) -> list[NarrativeSegment]:
    """Return `base` re-tiled with frame types and parent pointers.

    `base` must tile the chapter's blocks (as `segment_chapter` guarantees). Marker-derived dream, memory and vision
    segments become frames of that type; cue runs nest inside the base segment that contains them. A run that
    straddles a base boundary is dropped (precision over recall).
    """
    runs = [r for r in detect_frame_runs(chapter) if classes is None or r.frame_type in classes]
    out: list[NarrativeSegment] = []
    for seg in base:
        seg_frame = _FRAME_FOR_SEGMENT.get(seg.segment_type, FrameType.PRIMARY)
        seg_rel = seg.confidence if seg_frame is not FrameType.PRIMARY else None
        inside = [r for r in runs if seg.offset_from <= r.lo and r.hi <= seg.offset_to]
        if classes is not None and seg_frame not in classes and seg_frame is not FrameType.PRIMARY:
            seg_frame, seg_rel = FrameType.PRIMARY, None
        # Deepest covering run per block, so nested runs split their parents into tiles.
        owner: dict[int, int | None] = {}
        for i in range(seg.offset_from, seg.offset_to + 1):
            covering = [k for k, r in enumerate(inside) if r.lo <= i <= r.hi]
            owner[i] = min(covering, key=lambda k: inside[k].hi - inside[k].lo) if covering else None
        tiles: list[tuple[int | None, int, int]] = []
        for i in range(seg.offset_from, seg.offset_to + 1):
            if tiles and tiles[-1][0] == owner[i]:
                tiles[-1] = (tiles[-1][0], tiles[-1][1], i)
            else:
                tiles.append((owner[i], i, i))
        base_tag = "main" if seg.segment_type is SegmentType.MAIN else "layer"
        pieces: list[NarrativeSegment] = []
        for k, lo, hi in tiles:
            if k is None:
                pieces.append(_piece(seg, lo, hi, base_tag, frame_type=seg_frame, frame_reliability=seg_rel) if (lo, hi) != (seg.offset_from, seg.offset_to) else seg.model_copy(update={"frame_type": seg_frame, "frame_reliability": seg_rel}))
            else:
                r = inside[k]
                pieces.append(_piece(seg, lo, hi, f"frame{k}_", frame_type=r.frame_type, frame_reliability=r.reliability))
        # parent = first emitted piece of the enclosing run (or of the base segment for top-level runs inside a
        # framed base such as a dream); top-level runs inside a PRIMARY base have no parent.
        first_piece: dict[int | None, str] = {}
        for (k, _lo, _hi), p in zip(tiles, pieces, strict=True):
            first_piece.setdefault(k, p.id)
        for idx, ((k, _lo, _hi), p) in enumerate(zip(tiles, pieces, strict=True)):
            if k is None:
                parent = None
            else:
                r = inside[k]
                enclosing = [
                    j for j, q in enumerate(inside) if j != k and q.lo <= r.lo and r.hi <= q.hi and (q.lo, q.hi) != (r.lo, r.hi)
                ]
                if enclosing:
                    parent = first_piece.get(min(enclosing, key=lambda j: inside[j].hi - inside[j].lo))
                elif seg_frame is not FrameType.PRIMARY:
                    parent = first_piece.get(None)
                else:
                    parent = None
            if parent == p.id:
                parent = None
            pieces[idx] = p.model_copy(update={"parent_segment_id": parent})
        out.extend(pieces)
    return out


__all__ = ["FrameRun", "apply_frames", "detect_frame_runs"]
