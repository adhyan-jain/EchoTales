"""BookCoref (Martinelli et al., ACL 2025; CC BY-NC-SA 4.0) importer and scorer.

BookCoref provides full-book human-annotated coreference clusters over Project
Gutenberg novels (e.g. Pride and Prejudice, gutenberg_key="1342"). Like
`eval/litbank.py`, this module keeps the BookCoref JSONL representation separate
from EchoTales' database and maps cleanly to/from `GoldSet` so importers and
round-trip conversions stay testable without redistributing copyrighted text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from echotales.core.enums import AliasType, BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.eval.coref_score import MetricScore, b_cubed, ceafe, conll_f1, lea, muc
from echotales.pipeline.eval.gold import (
    GoldMention,
    GoldSet,
    MentionKey,
    MentionKind,
    Provenance,
    ReviewDepth,
)
from echotales.pipeline.mentions.alias_type import classify_alias_type

Span = tuple[float, int, int]  # (chapter, start, end)

_PRONOUNS = frozenset({
    "i", "me", "my", "mine", "myself",
    "we", "us", "our", "ours", "ourselves",
    "you", "your", "yours", "yourself", "yourselves",
    "he", "him", "his", "himself",
    "she", "her", "hers", "herself",
    "it", "its", "itself",
    "they", "them", "their", "theirs", "themselves",
    "who", "whom", "whose", "whoever", "whomever",
})

_DETERMINERS = frozenset({
    "the", "a", "an", "this", "that", "these", "those",
    "some", "any", "no", "every", "each", "another", "other",
    "such", "many", "few", "several", "all", "both", "half", "one", "two", "three",
})

_POSSESSIVES = frozenset({"my", "your", "his", "her", "our", "their"})

_HONORIFIC_RE = re.compile(
    r"^(?:mr|mrs|ms|miss|lady|sir|lord|dr|colonel|captain|major|general|rev|father|mother)\.?$",
    re.IGNORECASE,
)

_ROMAN_OR_INT_RE = re.compile(r"^(?:[IVXLCDM]+|\d+)\.?$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class BookCorefDoc:
    """In-memory BookCoref document with flattened token list."""

    doc_key: str
    gutenberg_key: str
    tokens: list[str]
    characters: list[dict[str, object]]
    clusters: list[list[list[int]]]


@dataclass(frozen=True, slots=True)
class BookCorefMentionMeta:
    """Per-mention metadata preserved across `GoldSet` conversion."""

    mention_type: str  # PROP | NOM | PRON
    alias_type: AliasType
    token_start: int
    token_end: int


def _roman_to_int(raw: str) -> int | None:
    cleaned = raw.rstrip(".").upper()
    if cleaned.isdigit():
        return int(cleaned)
    vals = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    if not cleaned or any(ch not in vals for ch in cleaned):
        return None
    total = 0
    prev = 0
    for ch in reversed(cleaned):
        v = vals[ch]
        total = total - v if v < prev else total + v
        prev = v
    return total


def load_bookcoref_record(
    gold_jsonl: Path | str,
    *,
    doc_key: str,
    sentences_jsonl: Path | str | None = None,
) -> BookCorefDoc:
    """Load one document from BookCoref JSONL, resolving tokens from `sentences_jsonl` if omitted."""
    target: dict[str, object] | None = None
    for line in Path(gold_jsonl).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("doc_key") == doc_key:
            target = row
            break
    if target is None:
        raise KeyError(f"doc_key {doc_key!r} not found in {gold_jsonl}")

    sentences = target.get("sentences")
    if not sentences and sentences_jsonl is not None:
        for line in Path(sentences_jsonl).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("doc_key") == doc_key:
                sentences = row.get("sentences")
                break
    if not sentences:
        raise ValueError(f"no tokenized sentences available for {doc_key!r}")

    tokens = [tok for sent in sentences for tok in sent]  # type: ignore[union-attr]
    return BookCorefDoc(
        doc_key=str(target["doc_key"]),
        gutenberg_key=str(target.get("gutenberg_key", "")),
        tokens=tokens,
        characters=list(target.get("characters", [])),  # type: ignore[arg-type]
        clusters=list(target.get("clusters", [])),  # type: ignore[arg-type]
    )


def split_into_chapters(
    tokens: list[str],
) -> list[tuple[float, int, int, str, list[tuple[int, int]]]]:
    """Split flattened tokens at `CHAPTER <ROMAN|INT>` headers and join each chapter with spaces."""
    starts: list[tuple[float, int]] = []
    for i in range(len(tokens) - 1):
        if tokens[i].upper() == "CHAPTER" and _ROMAN_OR_INT_RE.match(tokens[i + 1]):
            num = _roman_to_int(tokens[i + 1])
            if num is not None:
                starts.append((float(num), i))

    if not starts:
        starts = [(1.0, 0)]

    chapters: list[tuple[float, int, int, str, list[tuple[int, int]]]] = []
    for idx, (ch_num, tok_start) in enumerate(starts):
        tok_end = starts[idx + 1][1] if idx + 1 < len(starts) else len(tokens)
        spans: list[tuple[int, int]] = []
        parts: list[str] = []
        pos = 0
        for tok in tokens[tok_start:tok_end]:
            if parts:
                parts.append(" ")
                pos += 1
            parts.append(tok)
            spans.append((pos, pos + len(tok)))
            pos += len(tok)
        chapters.append((ch_num, tok_start, tok_end, "".join(parts), spans))
    return chapters


def classify_mention_type(surface: str) -> str:
    """Classify a mention span as PROP, NOM, or PRON."""
    words = [w for w in re.split(r"\s+", surface.strip()) if w]
    if not words:
        return "NOM"
    lowered = surface.strip().casefold()
    if len(words) == 1 and lowered in _PRONOUNS:
        return "PRON"

    first = words[0].casefold()
    has_cap = any(
        any(ch.isupper() for ch in w) and w.rstrip(".,!?;:'\"").casefold() != "i"
        for w in words
    )
    if not has_cap:
        return "NOM"

    if first in _DETERMINERS or first in _POSSESSIVES:
        # Check whether a proper name sits inside a vocative/appositive phrase ("My dear Mr. Bennet").
        tail_caps = [
            w for w in words[1:]
            if w and w[0].isupper() and w.rstrip(".,!?;:'\"").casefold() not in {"i", "god"}
        ]
        if any(_HONORIFIC_RE.match(w) for w in words[1:]) and tail_caps:
            return "PROP"
        if first in _POSSESSIVES and len(tail_caps) >= 1 and words[1].casefold() in {"dear", "dearest"}:
            return "PROP"
        if first == "the" and len(words) == 2 and tail_caps and not _HONORIFIC_RE.match(words[1]):
            # e.g. "the Bennets" / "the Gardiners"
            return "PROP" if words[1].endswith("s") else "NOM"
        return "NOM"

    return "PROP"


def classify_gold_alias_type(surface: str, mention_type: str) -> AliasType:
    """Map a BookCoref mention into EchoTales' `AliasType` taxonomy."""
    if mention_type == "PRON":
        return AliasType.GENERIC_DESCRIPTOR
    detected, _conf = classify_alias_type(surface)
    if mention_type == "NOM":
        if detected in (AliasType.RELATIONAL_DEICTIC, AliasType.TRANSFERABLE_TITLE):
            return detected
        # Catch possessive relational phrases like "his wife", "her sister", "my uncle".
        words = surface.strip().casefold().split()
        if words and words[0] in _POSSESSIVES:
            return AliasType.RELATIONAL_DEICTIC
        return AliasType.GENERIC_DESCRIPTOR
    return detected


def to_gold_set(
    doc: BookCorefDoc,
    *,
    novel_id: str,
    confirmed_by: str = "BookCoref-ACL2025",
) -> tuple[GoldSet, dict[MentionKey, BookCorefMentionMeta]]:
    """Convert a BookCoref document into chapter-scoped EchoTales `GoldSet` records."""
    chapters = split_into_chapters(doc.tokens)
    mentions: list[GoldMention] = []
    meta: dict[MentionKey, BookCorefMentionMeta] = {}
    seen_keys: set[MentionKey] = set()

    char_clusters: list[tuple[str, list[list[int]]]] = []
    if doc.characters:
        for ch in doc.characters:
            char_clusters.append((str(ch["name"]), list(ch["mentions"])))  # type: ignore[arg-type]
    else:
        for idx, cl in enumerate(doc.clusters):
            char_clusters.append((f"cluster_{idx}", cl))

    # Map token_idx -> chapter entry by binary search / scan
    for identity, spans in char_clusters:
        for tok_start, tok_end in spans:
            if tok_start < 0 or tok_end >= len(doc.tokens) or tok_start > tok_end:
                continue
            ch_entry = None
            for entry in chapters:
                if entry[1] <= tok_start < entry[2]:
                    ch_entry = entry
                    break
            if ch_entry is None:
                continue
            ch_num, ch_tok_start, ch_tok_end, text, char_spans = ch_entry
            if tok_end >= ch_tok_end:
                continue
            local_start = tok_start - ch_tok_start
            local_end = tok_end - ch_tok_start
            char_start = char_spans[local_start][0]
            char_end = char_spans[local_end][1]
            surface = text[char_start:char_end]
            mtype = classify_mention_type(surface)
            atype = classify_gold_alias_type(surface, mtype)
            ctx_lo = max(0, char_start - 50)
            ctx_hi = min(len(text), char_end + 50)
            gm = GoldMention(
                novel_id=novel_id,
                chapter=ch_num,
                offset=char_start,
                surface=surface,
                identity=identity,
                kind=MentionKind.CHARACTER,
                alias_type=atype,
                context=text[ctx_lo:ctx_hi],
                provenance=Provenance.HUMAN,
                confirmed=True,
                confirmed_by=confirmed_by,
                review_depth=ReviewDepth.PER_RECORD,
                note=f"bookcoref:{mtype}",
            )
            if gm.key in seen_keys:
                continue
            seen_keys.add(gm.key)
            mentions.append(gm)
            meta[gm.key] = BookCorefMentionMeta(
                mention_type=mtype,
                alias_type=atype,
                token_start=tok_start,
                token_end=tok_end,
            )

    return GoldSet(novel_id=novel_id, mentions=mentions), meta


def from_gold_set(
    gold: GoldSet,
    chapters: list[tuple[float, int, int, str, list[tuple[int, int]]]],
) -> dict[str, object]:
    """Round-trip a `GoldSet` back into BookCoref `characters` / `clusters` token spans."""
    by_chapter = {c[0]: c for c in chapters}
    by_identity: dict[str, list[list[int]]] = {}

    for m in gold.mentions:
        if not m.identity or m.chapter not in by_chapter:
            continue
        _ch_num, ch_tok_start, _ch_tok_end, _text, char_spans = by_chapter[m.chapter]
        char_start = m.offset
        char_end = m.offset + len(m.surface)
        t_start = t_end = None
        for idx, (cs, ce) in enumerate(char_spans):
            if cs == char_start and t_start is None:
                t_start = ch_tok_start + idx
            if ce == char_end:
                t_end = ch_tok_start + idx
                break
        if t_start is not None and t_end is not None:
            by_identity.setdefault(m.identity, []).append([t_start, t_end])

    characters = [
        {"name": name, "mentions": sorted(spans)}
        for name, spans in by_identity.items()
    ]
    clusters = [c["mentions"] for c in characters]
    return {"characters": characters, "clusters": clusters}


def ingest_bookcoref_chapters(
    store: Store,
    novel_id: str,
    chapters: list[tuple[float, int, int, str, list[tuple[int, int]]]],
) -> None:
    """Ingest BookCoref's exact tokenized chapters into `store` (one PROSE block each)."""
    store.add_novel(novel_id, novel_id, "bookcoref", "generic")
    for ch_num, _ts, _te, text, _spans in chapters:
        store.add_chapter(
            Chapter(
                novel_id=novel_id,
                number=ch_num,
                title=f"Chapter {int(ch_num)}",
                source_href="bookcoref",
                blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)],
            )
        )
    store.conn.commit()


def system_mentions_from_store(
    store: Store,
    novel_id: str,
    *,
    persons_only: bool = True,
) -> list[tuple[float, int, int, str]]:
    """Extract `(chapter, start, end, cluster)` for all system mentions in `store`."""
    out: list[tuple[float, int, int, str]] = []
    for m in store.get_mentions(novel_id):
        if persons_only and m.entity_label not in (None, "", "character", "person"):
            continue
        cluster = m.target_id or f"__single__{m.id}"
        out.append((m.chapter, m.offset, m.offset + len(m.text), cluster))
    return out


def score_bookcoref(
    gold: GoldSet,
    meta: dict[MentionKey, BookCorefMentionMeta],
    sys_mentions: Iterable[tuple[float, int, int, str]],
    *,
    mention_types: set[str] | None = None,
    key_restricted: bool = True,
) -> dict[str, float]:
    """Score system spans against BookCoref gold using MUC/B3/CEAFe/LEA/CoNLL.

    Clusters span the entire book (`identity` is book-wide, not chapter-scoped),
    matching BookCoref's full-book evaluation.
    """
    gold_map: dict[Span, str] = {}
    for m in gold.mentions:
        if not m.identity:
            continue
        m_meta = meta.get(m.key)
        if mention_types is not None and (m_meta is None or m_meta.mention_type not in mention_types):
            continue
        gold_map[(m.chapter, m.offset, m.offset + len(m.surface))] = m.identity

    sys_map: dict[Span, str] = {}
    for ch, start, end, cluster in sys_mentions:
        span = (ch, start, end)
        if key_restricted and span not in gold_map:
            continue
        sys_map[span] = cluster

    conll_scores: list[MetricScore] = [
        muc(gold_map, sys_map),
        b_cubed(gold_map, sys_map),
        ceafe(gold_map, sys_map),
    ]
    scores: list[MetricScore] = [*conll_scores, lea(gold_map, sys_map)]
    out: dict[str, float] = {
        f"{s.name}_{k}": round(v * 100, 2)
        for s in scores
        for k, v in (("P", s.precision), ("R", s.recall), ("F1", s.f1))
    }
    out["CoNLL_F1"] = round(conll_f1(*conll_scores) * 100, 2)
    out["gold_mentions"] = len(gold_map)
    out["system_mentions"] = len(sys_map)
    out["exact_span_matches"] = len(set(gold_map) & set(sys_map))
    return out
