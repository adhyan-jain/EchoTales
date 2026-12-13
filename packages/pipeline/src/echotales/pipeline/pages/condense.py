"""Deterministic lettering condensation.

The 21% lettering defect was measured as verbatim source-sentence dumps and
clipped balloons (Q1). This module keeps the source words and metadata, but
turns long lines into clause-sized follow-up balloons without an LLM.
"""

from __future__ import annotations

import re
import string

TARGET_WORDS = 12
HARD_WORDS = 20

_CLAUSE_END = re.compile(r"(?<=[,;:!?])\s+|\s+(?=(?:and|but|so|because|while|when|then)\s+)", re.IGNORECASE)
_FUNCTION_WORDS = frozenset(["a", "an", "the", "of", "to", "and", "in", "on", "at", "his", "her", "my", "your", "their", "with", "for", "that", "as", "by", "like", "from", "into", "than", "or", "but", "if", "is", "was", "are"])  # "like" dangled at a balloon end in the LotM ch1 page check (data/eval/q1/page_level_lotm_ch1_ch2.json)


def _word_chunks(words: list[str], limit: int, hard_cap: int) -> list[list[str]]:
    count = (len(words) + limit - 1) // limit
    # A cap of two cannot partition an odd number of words without a singleton.
    minimum = 1 if len(words) < count * 2 else 2
    chunks = []
    start = 0
    for index in range(1, count):
        ideal = round(index * len(words) / count)
        remaining = count - index
        low = max(start + minimum, len(words) - remaining * hard_cap, ideal - 3)
        high = min(start + hard_cap, len(words) - remaining * minimum, ideal + 3)
        # Prefer a natural ending near the balanced cut while leaving room for
        # every remaining piece under the hard cap.
        cut = min(
            range(low, high + 1),
            key=lambda pos: (words[pos - 1].strip(string.punctuation).lower() in _FUNCTION_WORDS, abs(pos - ideal)),
        )
        chunks.append(words[start:cut])
        start = cut
    chunks.append(words[start:])
    return chunks


def condense_text(text: str, *, target: int = TARGET_WORDS, hard_cap: int = HARD_WORDS) -> list[str]:
    """Split text at clauses, then carry every remainder into another chunk.

    Quoted text stays byte-for-byte in order: Q1's measured clipping defect
    must not turn a long spoken line into a different line or lose its tail.
    """
    clean = " ".join(text.split())
    if not clean:
        return []
    limit = min(target, hard_cap)
    if limit < 2:
        raise ValueError("target and hard_cap must be at least 2")
    clauses = [p.strip() for p in _CLAUSE_END.split(clean) if p.strip()]
    chunks: list[list[str]] = []
    current: list[str] = []
    for clause in clauses:
        words = clause.split()
        if len(words) > limit:
            if current:
                chunks.append(current)
                current = []
            chunks.extend(_word_chunks(words, limit, hard_cap))
            continue
        if current and len(current) + len(words) > limit:
            chunks.append(current)
            current = []
        current.extend(words)
        if len(current) >= limit:
            chunks.append(current)
            current = []
    if current:
        chunks.append(current)
    # Clause boundaries can leave a singleton even when long clauses are balanced.
    for index in range(len(chunks) - 1, -1, -1):
        if len(chunks[index]) != 1 or len(chunks) == 1:
            continue
        neighbour = index - 1 if index else 1
        if len(chunks[neighbour]) < hard_cap:
            if neighbour < index:
                chunks[neighbour].extend(chunks.pop(index))
            else:
                chunks[neighbour][:0] = chunks.pop(index)
        elif len(chunks[neighbour]) > 2:
            if neighbour < index:
                chunks[index].insert(0, chunks[neighbour].pop())
            else:
                chunks[index].append(chunks[neighbour].pop(0))
    return [" ".join(chunk) for chunk in chunks]


def condense_storyboard(storyboard):
    """Return a storyboard copy with letter metadata unchanged and text split."""
    panels = []
    for panel in storyboard.panels:
        letters = []
        for letter in panel.letters:
            for text in condense_text(letter.text):
                # Follow-up balloons remain evidence for the same source span;
                # inventing a suffixed id would make the graph coverage audit
                # report a dropped beat even though every word was retained.
                letters.append(letter.model_copy(update={"text": text}))
        panels.append(panel.model_copy(update={"letters": letters}))
    return storyboard.model_copy(update={"panels": panels})

