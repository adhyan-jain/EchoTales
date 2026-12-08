"""PDNC (Project Dialogism Novel Corpus; Vishnubhotla et al., LREC 2022) importer.

Reads `character_info.csv`, `quotation_info.csv` / `quotations.csv`, and
`novel_text.txt` / `text.txt` from a local PDNC novel folder and converts
character aliases and within-quote entity mentions to/from EchoTales `GoldSet`
records. PDNC is used for non-commercial research evaluation only and never
committed.
"""

from __future__ import annotations

import ast
import csv
from dataclasses import dataclass, field
from pathlib import Path

from echotales.core.enums import AliasType
from echotales.pipeline.eval.gold import (
    GoldMention,
    GoldSet,
    MentionKind,
    Provenance,
    ReviewDepth,
)
from echotales.pipeline.mentions.alias_type import classify_alias_type

_QUOTE_FILES = ("quotation_info.csv", "quotations.csv")
_TEXT_FILES = ("novel_text.txt", "text.txt")


@dataclass(frozen=True, slots=True)
class PDNCCharacter:
    id: str
    main_name: str
    aliases: tuple[str, ...]
    gender: str
    category: str


@dataclass(slots=True)
class PDNCQuote:
    quote_id: str
    text: str
    speaker: str
    addressees: list[str]
    quote_type: str
    byte_spans: list[tuple[int, int]]
    referring_mentions: list[tuple[int, int, str, str]] = field(default_factory=list)  # (start, end, surface, identity)


@dataclass(slots=True)
class PDNCNovel:
    name: str
    text: str
    characters: dict[str, PDNCCharacter]
    quotes: list[PDNCQuote] = field(default_factory=list)


def _parse_list(raw: str) -> list:  # type: ignore[type-arg]
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        val = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return [raw]
    if isinstance(val, set):
        return sorted(val, key=str)
    return list(val) if isinstance(val, (list, tuple)) else [val]


def _first_file(directory: Path, names: tuple[str, ...]) -> Path:
    for name in names:
        p = directory / name
        if p.exists():
            return p
    raise FileNotFoundError(f"none of {names} found under {directory}")


def load_pdnc_novel(novel_dir: Path | str, *, name: str | None = None) -> PDNCNovel:
    """Load one novel folder from PDNC."""
    d = Path(novel_dir)
    text = _first_file(d, _TEXT_FILES).read_text(encoding="utf-8", errors="replace")

    characters: dict[str, PDNCCharacter] = {}
    with (d / "character_info.csv").open(encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            main_name = (row.get("Main Name") or "").strip()
            if not main_name:
                continue
            aliases = tuple(str(a).strip() for a in _parse_list(row.get("Aliases", "")) if str(a).strip())
            characters[main_name] = PDNCCharacter(
                id=str(row.get("Character ID", main_name)).strip(),
                main_name=main_name,
                aliases=aliases,
                gender=(row.get("Gender") or "U").strip() or "U",
                category=(row.get("Category") or "").strip(),
            )

    quotes: list[PDNCQuote] = []
    with _first_file(d, _QUOTE_FILES).open(encoding="utf-8", errors="replace") as fh:
        for idx, row in enumerate(csv.DictReader(fh)):
            qid = str(row.get("quoteID") or row.get("quoteId") or f"Q{idx}")
            raw_spans = _parse_list(row.get("quoteByteSpans", ""))
            byte_spans: list[tuple[int, int]] = []
            for pair in raw_spans:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    byte_spans.append((int(pair[0]), int(pair[1])))

            m_texts = _parse_list(row.get("mentionTextsList", ""))
            m_spans = _parse_list(row.get("mentionSpansList", ""))
            m_ents = _parse_list(row.get("mentionEntitiesList", ""))
            refs: list[tuple[int, int, str, str]] = []
            for sub_t, sub_s, sub_e in zip(m_texts, m_spans, m_ents, strict=False):
                for surf, span, ents in zip(sub_t, sub_s, sub_e, strict=False):
                    if not isinstance(span, (list, tuple)) or len(span) != 2:
                        continue
                    ent = str(ents[0]).strip() if isinstance(ents, (list, tuple)) and ents else ""
                    if ent:
                        refs.append((int(span[0]), int(span[1]), str(surf), ent))

            quotes.append(
                PDNCQuote(
                    quote_id=qid,
                    text=(row.get("quoteText") or "").strip(),
                    speaker=(row.get("speaker") or "").strip(),
                    addressees=[str(a).strip() for a in _parse_list(row.get("addressees", "")) if str(a).strip()],
                    quote_type=(row.get("quoteType") or "").strip(),
                    byte_spans=byte_spans,
                    referring_mentions=refs,
                )
            )

    return PDNCNovel(name=name or d.name, text=text, characters=characters, quotes=quotes)


def _offset_to_chapter(offset: int, chapter_starts: list[tuple[float, int]]) -> tuple[float, int]:
    if not chapter_starts:
        return 1.0, offset
    chosen_ch, chosen_base = chapter_starts[0]
    for ch, base in chapter_starts:
        if base <= offset:
            chosen_ch, chosen_base = ch, base
        else:
            break
    return chosen_ch, offset - chosen_base


def pdnc_to_gold_set(
    novel: PDNCNovel,
    *,
    novel_id: str,
    chapter_starts: list[tuple[float, int]] | None = None,
    confirmed_by: str = "PDNC-LREC2022",
) -> GoldSet:
    """Convert PDNC within-quote entity mentions into EchoTales `GoldSet` records."""
    mentions: list[GoldMention] = []
    seen_keys = set()
    starts = chapter_starts or [(1.0, 0)]

    for quote in novel.quotes:
        for start, end, surface, identity in quote.referring_mentions:
            ch_num, local_off = _offset_to_chapter(start, starts)
            atype, _conf = classify_alias_type(surface)
            words = surface.strip().casefold().split()
            if words and words[0] in {"i", "me", "my", "you", "your", "he", "him", "his", "she", "her", "it", "they", "them", "their"}:
                atype = AliasType.RELATIONAL_DEICTIC if len(words) > 1 else AliasType.GENERIC_DESCRIPTOR
            ctx_lo = max(0, start - 40)
            ctx_hi = min(len(novel.text), end + 40)
            gm = GoldMention(
                novel_id=novel_id,
                chapter=ch_num,
                offset=local_off,
                surface=surface,
                identity=identity,
                kind=MentionKind.CHARACTER,
                alias_type=atype,
                context=novel.text[ctx_lo:ctx_hi],
                provenance=Provenance.HUMAN,
                confirmed=True,
                confirmed_by=confirmed_by,
                review_depth=ReviewDepth.PER_RECORD,
                note=f"pdnc:{quote.quote_id}:{quote.quote_type}",
            )
            if gm.key not in seen_keys:
                seen_keys.add(gm.key)
                mentions.append(gm)

    return GoldSet(novel_id=novel_id, mentions=mentions)


def pdnc_from_gold_set(
    gold: GoldSet,
    novel: PDNCNovel,
) -> list[dict[str, object]]:
    """Round-trip `GoldSet` mentions back into PDNC quote-grouped mention records."""
    by_qid: dict[str, list[tuple[str, str]]] = {}
    for m in gold.mentions:
        if m.note.startswith("pdnc:"):
            parts = m.note.split(":", 2)
            if len(parts) >= 2:
                by_qid.setdefault(parts[1], []).append((m.surface, m.identity))

    out: list[dict[str, object]] = []
    for quote in novel.quotes:
        if quote.quote_id in by_qid:
            out.append(
                {
                    "quoteID": quote.quote_id,
                    "speaker": quote.speaker,
                    "addressees": quote.addressees,
                    "quoteType": quote.quote_type,
                    "mentions": by_qid[quote.quote_id],
                }
            )
    return out
