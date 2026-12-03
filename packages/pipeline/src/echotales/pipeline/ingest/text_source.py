"""Plain-text ingestion: raw text or stdin into chapters and classified blocks.

Mirrors `runner.ingest_config` and `adapters/base.py` so plain-text sources
produce the exact same `Chapter`, `Block`, and `IngestReport` shapes as EPUBs
without needing an EPUB container or `data/sources.toml` entry.
"""

from __future__ import annotations

import re

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.ingest.classify import ClassifiedBlock, classify_block
from echotales.pipeline.ingest.epub import parse_chapter_label
from echotales.pipeline.ingest.normalize import detect_translator_handoffs
from echotales.pipeline.ingest.runner import IngestReport, _find_gaps, _tally

_CHAPTER_HEADING = re.compile(r"^(?:chapter|ch\.?)\s*\d+", re.IGNORECASE)
_BLANK_LINE_SPLIT = re.compile(r"\n\s*\n")
_WS = re.compile(r"\s+")


def _normalise_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()


def _split_chapters(
    text: str, *, default_chapter: float
) -> list[tuple[float, str, str]]:
    """Split plain text into `(number, title, body)` tuples on chapter headings.

    Lines before the first heading are ignored when headings are present (they
    are typically a cover title or table of contents). When no heading matches,
    the entire text is treated as a single chapter numbered `default_chapter`.
    """
    normalised = text.replace("\r\n", "\n").replace("\r", "\n")
    chapters: list[tuple[float, str, list[str]]] = []
    current_num: float | None = None
    current_title: str = ""
    current_lines: list[str] = []

    for line in normalised.splitlines():
        stripped = line.strip()
        if _CHAPTER_HEADING.match(stripped):
            if current_num is not None:
                chapters.append((current_num, current_title, current_lines))
            parsed = parse_chapter_label(stripped)
            current_num = (
                parsed.number if parsed.number is not None else default_chapter
            )
            current_title = parsed.title
            current_lines = []
        elif current_num is not None:
            current_lines.append(line)

    if current_num is not None:
        chapters.append((current_num, current_title, current_lines))
        return [(num, ch_title, "\n".join(lines)) for num, ch_title, lines in chapters]

    if not normalised.strip():
        return []
    return [(default_chapter, f"Chapter {default_chapter:g}", normalised)]


def _build_blocks(body: str) -> list[Block]:
    """Split a chapter body on blank lines and classify each paragraph block."""
    blocks: list[Block] = []
    # Latch chapter-terminal notes the same way `SourceAdapter.parse_chapter`
    # does so continuation paragraphs after a note header stay out of PROSE.
    in_note = False

    for raw_para in _BLANK_LINE_SPLIT.split(body.strip()):
        para = _normalise_ws(raw_para)
        if not para:
            continue
        if in_note:
            classified = ClassifiedBlock(BlockType.TRANSLATOR_NOTE, para, {})
        else:
            classified = classify_block(para)
            if classified.block_type in (
                BlockType.TRANSLATOR_NOTE,
                BlockType.AUTHOR_NOTE,
            ):
                in_note = True
        blocks.append(
            Block(
                index=len(blocks),
                block_type=classified.block_type,
                text=classified.text,
                italic_ranges=[],
                system_fields=classified.system_fields,
            )
        )
    return blocks


def ingest_text(
    store: Store,
    novel_id: str,
    title: str,
    text: str,
    *,
    chapter: float | int | None = None,
    source_path: str = "<text>",
) -> IngestReport:
    """Ingest plain text into the store as one or more chapters.

    Re-ingesting an existing `(novel_id, chapter)` replaces the chapter row via
    `Store.add_chapter` (`INSERT OR REPLACE` on `(novel_id, number)`) while
    upserting the novel metadata via `Store.add_novel`.
    """
    default_chapter = float(chapter) if chapter is not None else 1.0
    report = IngestReport(novel_id=novel_id)
    store.add_novel(novel_id, title, source_path, "text")

    seen: list[float] = []
    for number, ch_title, body in _split_chapters(
        text, default_chapter=default_chapter
    ):
        blocks = _build_blocks(body)
        if not blocks:
            continue
        ch = Chapter(
            novel_id=novel_id,
            number=number,
            title=ch_title,
            source_href=source_path,
            blocks=blocks,
        )
        store.add_chapter(ch)
        _tally(report, ch)
        seen.append(ch.number)

    store.conn.commit()
    report.chapters = len(seen)
    report.missing_chapters = _find_gaps(seen, None)
    report.handoffs = detect_translator_handoffs(store, novel_id)
    return report
