"""Deterministic lettering condensation.

The 21% lettering defect was measured as verbatim source-sentence dumps and
clipped balloons (Q1). This module keeps the source words and metadata, but
turns long lines into clause-sized follow-up balloons without an LLM.
"""

from __future__ import annotations

import re

TARGET_WORDS = 12
HARD_WORDS = 20

_CLAUSE_END = re.compile(r"(?<=[,;:!?])\s+|\s+(?=(?:and|but|so|because|while|when|then)\s+)", re.IGNORECASE)


def _word_chunks(words: list[str], limit: int) -> list[str]:
    return [" ".join(words[i : i + limit]) for i in range(0, len(words), limit)]


def condense_text(text: str, *, target: int = TARGET_WORDS, hard_cap: int = HARD_WORDS) -> list[str]:
    """Split text at clauses, then carry every remainder into another chunk.

    Quoted text stays byte-for-byte in order: Q1's measured clipping defect
    must not turn a long spoken line into a different line or lose its tail.
    """
    clean = " ".join(text.split())
    if not clean:
        return []
    limit = min(target, hard_cap)
    clauses = [p.strip() for p in _CLAUSE_END.split(clean) if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    for clause in clauses:
        words = clause.split()
        if len(words) > limit:
            if current:
                chunks.append(" ".join(current))
                current = []
            chunks.extend(_word_chunks(words, limit))
            continue
        if current and len(current) + len(words) > limit:
            chunks.append(" ".join(current))
            current = []
        current.extend(words)
        if len(current) >= limit:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks or _word_chunks(clean.split(), limit)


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

