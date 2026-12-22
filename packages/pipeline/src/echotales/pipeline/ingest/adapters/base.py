"""Source adapter protocol and shared HTML walking.

Every source formats its EPUB differently, and those differences are exactly
what a general-purpose reader library would flatten away. An adapter's job is
to know one source's quirks -- which element holds the chapter body, whether
the title is repeated as a paragraph, which CSS class marks emphasis -- and to
hand back uniform `Block` objects.

Adding a novel is then a `data/sources.toml` entry naming an adapter, not a
code change.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from echotales.core.enums import BlockType
from echotales.core.models import Block, Chapter
from echotales.pipeline.ingest.classify import (
    ClassifiedBlock,
    classify_block,
    is_appendix_heading,
)
from echotales.pipeline.ingest.epub import Epub, TocEntry, parse_chapter_label
from lxml import etree
from lxml import html as lxml_html

#: Inline elements whose text is emphasised in the source. Preserved as
#: character ranges because emphasis is an independent inner-monologue signal
#: that survives only because ingestion is EPUB-based -- a PDF loses it.
EMPHASIS_TAGS = frozenset({"i", "em"})

#: Elements that separate scenes. Worth keeping: a scene break is free evidence
#: for Phase 2 segmentation, which otherwise has to infer boundaries from prose.
BREAK_TAGS = frozenset({"hr"})

BLOCK_TAGS = frozenset(
    {"p", "div", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "li", "pre"}
)

_WS = re.compile(r"\s+")


@dataclass(slots=True)
class RawBlock:
    """A block of text plus the structural evidence the markup carried."""

    text: str
    tag: str
    css_classes: tuple[str, ...] = ()
    italic_ranges: list[tuple[int, int]] = field(default_factory=list)
    is_break: bool = False


def _normalise_ws(text: str) -> str:
    return _WS.sub(" ", text).strip()


def extract_block(
    element: etree._Element, *, italic_classes: frozenset[str] = frozenset()
) -> RawBlock:
    """Flatten one block element to text, recording emphasised character ranges.

    Offsets are computed against the *normalised* text so they stay valid
    against what actually gets stored. `italic_classes` catches emphasis some
    sources apply via a whole-block CSS class (e.g. calibre's auto-numbered
    `block_6`) rather than an inline `<i>`/`<em>` tag, which the tag check
    alone would miss entirely.
    """
    parts: list[str] = []
    italics: list[tuple[int, int]] = []

    def walk(node: etree._Element, emphasised: bool) -> None:
        tag = etree.QName(node).localname.lower() if node.tag is not etree.Comment else ""
        node_classes = (node.get("class") or "").split() if isinstance(node.tag, str) else ()
        here = (
            emphasised
            or tag in EMPHASIS_TAGS
            or any(c in italic_classes for c in node_classes)
        )

        if node.text:
            start = sum(len(p) for p in parts)
            parts.append(node.text)
            if here:
                italics.append((start, start + len(node.text)))

        for child in node:
            walk(child, here)
            if isinstance(child.tag, str) and etree.QName(child).localname.lower() == "br":
                # "line one<br/>line two" came out "line oneline two" (found by the flow auditor).
                parts.append(" ")
            if child.tail:
                start = sum(len(p) for p in parts)
                parts.append(child.tail)
                # A tail belongs to the parent's emphasis state, not the child's.
                if emphasised:
                    italics.append((start, start + len(child.tail)))

    walk(element, False)
    raw = "".join(parts)
    text = _normalise_ws(raw)

    # Carry each range through a raw-to-normalised index map. `text.find(fragment)` put a range on the first
    # occurrence of its words, which misplaced 173 of 999 RI emphasis blocks and 102 of 357 in P&P.
    collapsed = _WS.sub(" ", raw)
    lead = len(collapsed) - len(collapsed.lstrip())
    pos: list[int] = []
    n = 0
    in_ws = False
    for ch in raw:
        if ch.isspace():
            if not in_ws:
                n += 1
            in_ws = True
            pos.append(n - 1)
        else:
            n += 1
            in_ws = False
            pos.append(n - 1)
    mapped: list[tuple[int, int]] = []
    if italics and text:
        for start, end in italics:
            while start < end and raw[start].isspace():
                start += 1
            while end > start and raw[end - 1].isspace():
                end -= 1
            if start < end:
                mapped.append((pos[start] - lead, pos[end - 1] + 1 - lead))

    tag_name = etree.QName(element).localname.lower()
    classes = tuple((element.get("class") or "").split())
    return RawBlock(
        text=text,
        tag=tag_name,
        css_classes=classes,
        italic_ranges=_merge_ranges(mapped),
        is_break=tag_name in BREAK_TAGS,
    )


def _merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not ranges:
        return []
    ordered = sorted(ranges)
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


#: epub:type / role values that mark a translator's footnote or endnote.
_NOTE_TYPES = frozenset({"footnote", "endnote", "rearnote", "doc-footnote", "doc-endnote"})


#: The link a numbered footnote marker makes: `<a href="#id_C0001">[1]</a>`.
_MARKER_TEXT = re.compile(r"\s*\[\d{1,3}\]\s*")


def _is_footnote_item(element: etree._Element) -> bool:
    """A list item that a "[1]" link in the same document points at.

    The LotM volume keeps its 30 translator notes in plain `<ol><li id>` lists with no epub:type, so ch1's note on a
    proverb was stored as the last paragraph of the story and its subject, "Lord Ye", joined the cast. The link is
    the evidence: an ordinary list in the story has none.
    """
    anchor = element.get("id")
    return bool(anchor) and any(
        _MARKER_TEXT.fullmatch("".join(link.itertext()))
        for link in element.getroottree().iterfind(".//{*}a")
        if link.get("href") == f"#{anchor}"
    )


def is_note_element(element: etree._Element) -> bool:
    """A footnote: an ORV `<aside>` (572 words over 22 chapters were dropped) or a linked LotM list item."""
    if not isinstance(element.tag, str):
        return False
    name = etree.QName(element).localname.lower()
    if name == "li":
        return _is_footnote_item(element)
    if name != "aside":
        return False
    kinds = f"{element.get('epub:type') or ''} {element.get('role') or ''}".lower().split()
    return any(k in _NOTE_TYPES for k in kinds)


def _is_block(element: etree._Element) -> bool:
    if not isinstance(element.tag, str):
        return False
    return etree.QName(element).localname.lower() in BLOCK_TAGS or is_note_element(element)


def _has_block_descendant(element: etree._Element) -> bool:
    return any(_is_block(d) for d in element.iterdescendants())


@dataclass(slots=True)
class StrayText:
    """Text a block container holds directly beside its block children, and where it sits in the document."""

    element: etree._Element  # a synthetic <p> carrying the text and any inline markup
    container: etree._Element
    after: etree._Element | None  # the block child this text follows; None when it opens the container


def _run_element(items: list[str | etree._Element]) -> etree._Element | None:
    holder = etree.Element("p")
    for item in items:
        if isinstance(item, str):
            if len(holder):
                holder[-1].tail = (holder[-1].tail or "") + item
            else:
                holder.text = (holder.text or "") + item
        else:
            holder.append(copy.deepcopy(item))
    return holder if "".join(holder.itertext()).strip() else None


def iter_block_items(root: etree._Element) -> Iterator[etree._Element | StrayText]:
    """`iter_block_elements` plus a container's own text and tails as `StrayText`, in document order.

    `iter_block_elements` skipped a container in favour of its children and so dropped any text sitting directly
    beside them."""

    def walk(element: etree._Element) -> Iterator[etree._Element | StrayText]:
        if not isinstance(element.tag, str):
            return
        tag = etree.QName(element).localname.lower()
        if tag in BREAK_TAGS or is_note_element(element):
            yield element
            return
        if tag not in BLOCK_TAGS:
            for child in element:
                yield from walk(child)
            return
        if not _has_block_descendant(element):
            yield element
            return
        items: list[str | etree._Element] = [element.text] if element.text else []
        after: etree._Element | None = None
        for child in element:
            if _is_block(child) or (isinstance(child.tag, str) and (
                etree.QName(child).localname.lower() in BREAK_TAGS or _has_block_descendant(child)
            )):
                holder = _run_element(items)
                if holder is not None:
                    yield StrayText(holder, element, after)
                yield from walk(child)
                items = [child.tail] if child.tail else []
                after = child
            elif isinstance(child.tag, str):
                items.append(child)
            elif child.tail:
                items.append(child.tail)
        holder = _run_element(items)
        if holder is not None:
            yield StrayText(holder, element, after)

    yield from walk(root)


def iter_block_elements(root: etree._Element) -> Iterator[etree._Element]:
    """Yield leaf-ish block elements in document order.

    A container that holds other block elements is skipped in favour of its
    children, so a wrapper `<div>` does not swallow the paragraphs inside it.
    """
    for item in iter_block_items(root):
        if not isinstance(item, StrayText):
            yield item


#: "*** END OF THE PROJECT GUTENBERG EBOOK ... ***" and its older spellings; everything after it is licence text.
_GUTENBERG_END = re.compile(r"^\W*end of (the |this )?project gutenberg", re.IGNORECASE)


def _anchor_window(tree: etree._Element, entry: TocEntry):  # type: ignore[no-untyped-def]
    """A predicate keeping only the block elements between this entry's anchor and the next entry's anchor, or None
    when the entry points at a whole file (or at an anchor that is not in the document: then the whole file is the
    safest reading, as before). An entry with no start anchor but an end anchor is the head of a file that continues
    the previous chapter: everything before the end anchor.

    The block holding an anchor counts as on its own side of it: the chapter heading `<h2><a id=.../>CHAPTER II.</h2>`
    belongs to the chapter it starts and not to the previous one."""
    if not entry.fragment and not entry.end_fragment:
        return None

    def find(fragment: str):  # type: ignore[no-untyped-def]
        hits = tree.xpath("//*[@id=$f or @name=$f]", f=fragment)
        return hits[0] if hits else None

    start = find(entry.fragment) if entry.fragment else None
    if entry.fragment and start is None:
        return None
    end = find(entry.end_fragment) if entry.end_fragment else None
    if start is None and end is None:
        return None
    order = {element: i for i, element in enumerate(tree.iter())}
    start_i = order[start] if start is not None else -1
    end_i = order[end] if end is not None else None
    start_ancestors = {start, *start.iterancestors()} if start is not None else set()
    end_ancestors = {end, *end.iterancestors()} if end is not None else set()

    def keep(element: etree._Element) -> bool:
        i = order.get(element)
        if i is None:
            return True
        after_start = i >= start_i or element in start_ancestors
        before_end = end_i is None or (i < end_i and element not in end_ancestors)
        return after_start and before_end

    def keep_stray(stray: StrayText) -> bool:
        # A container's loose text has no element of its own: place it just after its container's start tag or
        # after the block child it follows, so a title-page line before the first anchor is not pulled into chapter 1.
        last = list(stray.after.iter())[-1] if stray.after is not None else stray.container
        i = order.get(last)
        if i is None:
            return False
        return i + 0.5 >= start_i and (end_i is None or i + 0.5 < end_i)

    keep.stray = keep_stray  # type: ignore[attr-defined]
    return keep


class SourceAdapter:
    """Turns one source's EPUB into `Chapter` objects.

    Not an ABC: every hook has a working default, so the base class alone
    ingests a generic EPUB. Subclasses override only the quirks of their
    source, which is what keeps adding a novel a config change.
    """

    #: Name used in data/sources.toml.
    name: str = "generic"

    def __init__(self, epub: Epub, novel_id: str) -> None:
        self.epub = epub
        self.novel_id = novel_id

    # ---- hooks ---------------------------------------------------------

    def content_root(self, tree: etree._Element) -> etree._Element:
        """Element containing the chapter body. Defaults to the whole document."""
        return tree

    def should_skip_block(self, block: RawBlock, index: int) -> bool:
        """Per-source suppression of redundant markup."""
        return False

    # ---- chapter enumeration -----------------------------------------------

    def toc_entries(self) -> list[TocEntry]:
        return self.epub.toc()

    def chapters(self, wanted: ChapterRange | None = None) -> Iterator[Chapter]:
        """Stream chapters, optionally limited to a numeric range.

        Chapter numbers come from the TOC label, never the filename.
        """
        in_appendix = False
        seen_a_chapter = False
        entries = self.toc_entries()
        spine = self.epub.spine()
        for position, entry in enumerate(entries):
            # Where this chapter stops inside a shared file: at the next entry's anchor in the same file. Project
            # Gutenberg's Pride and Prejudice has 61 chapters in 15 files, and every chapter in a file was ingested
            # as the whole file (chapters 2 and 3 were byte-identical, 145 blocks each).
            if entry.fragment:
                entry = replace(entry, end_fragment=next(
                    (
                        later.fragment
                        for later in entries[position + 1:]
                        if later.path == entry.path and later.fragment and later.fragment != entry.fragment
                    ),
                    "",
                ))
            entry = replace(entry, continues=_continuation(entries, position, spine))
            parsed = parse_chapter_label(entry.label)

            if parsed.number is None:
                # Back matter latches only *after* the first real chapter.
                # Several of these headings ("Table of Contents", "Copyright",
                # "Front Cover") also appear as front matter, and latching on
                # those would skip the entire novel.
                if seen_a_chapter and is_appendix_heading(entry.label):
                    in_appendix = True
                continue

            # Once in back matter, stop. The publisher volume ends with
            # Pathways/Characters/Locations, which describe end-of-volume
            # state and would leak knowledge the reader does not hold at any
            # point inside the story.
            if in_appendix:
                continue
            seen_a_chapter = True

            if wanted is not None and parsed.number not in wanted:
                continue

            chapter = self.parse_chapter(entry, parsed.number, parsed.title)
            if chapter is not None:
                yield chapter

    def parse_chapter(self, entry: TocEntry, number: float, title: str) -> Chapter | None:
        # The entry's own file from its anchor, then each continuation file up to the next entry's anchor. A part is a
        # TocEntry so `_anchor_window` cuts it the same way it cuts the first.
        parts = [(entry.path, entry)] + [
            (path, TocEntry(label=entry.label, href=path, play_order=entry.play_order, end_fragment=end))
            for path, end in entry.continues
        ]
        blocks: list[Block] = []
        italic_classes = self.epub.italic_classes()
        # Once a translator's/author's note starts, every remaining block in
        # the chapter is back matter too -- `classify_block` only recognises
        # the *labelled* block ("TL Note:"), and its own continuation
        # paragraphs and footnotes carry no such marker, so without this they
        # were re-entering the story as ordinary PROSE and picking up
        # resolved speakers and mentions from meta-text. In this corpus a
        # translator's note is always chapter-terminal, so latching to the
        # end of the chapter (rather than un-latching at the next `* * *`)
        # is the correct, not merely convenient, boundary -- a footnote can
        # sit on the far side of a second separator from the note label
        # itself and is still back matter.
        in_note = False
        for path, part in parts:
            try:
                raw = self.epub.read(path)
            except KeyError:
                if path == entry.path:
                    return None
                continue
            tree = lxml_html.fromstring(raw)
            root = self.content_root(tree)
            window = _anchor_window(tree, part)
            for item in iter_block_items(root):
                if isinstance(item, StrayText):
                    if window is not None and not window.stray(item):
                        continue
                    element = item.element
                else:
                    element = item
                    if window is not None and not window(element):
                        continue
                raw_block = extract_block(element, italic_classes=italic_classes)
                if _GUTENBERG_END.match(raw_block.text or ""):
                    # the licence footer after the last chapter is not story, nor is anything after it
                    return self._finish(entry, number, title, blocks)
                if raw_block.is_break:
                    # Scene break: zero-width marker that Phase 2 can key on.
                    blocks.append(
                        Block(index=len(blocks), block_type=BlockType.NON_DIEGETIC, text="* * *")
                    )
                    continue
                if not raw_block.text:
                    continue
                if self.should_skip_block(raw_block, len(blocks)):
                    continue

                if in_note or is_note_element(element):
                    classified = ClassifiedBlock(BlockType.TRANSLATOR_NOTE, raw_block.text.strip(), {})
                else:
                    classified = classify_block(
                        raw_block.text,
                        tag=raw_block.tag,
                        css_classes=raw_block.css_classes,
                    )
                    if classified.block_type in (BlockType.TRANSLATOR_NOTE, BlockType.AUTHOR_NOTE):
                        in_note = True
                blocks.append(
                    Block(
                        index=len(blocks),
                        block_type=classified.block_type,
                        text=classified.text,
                        italic_ranges=raw_block.italic_ranges,
                        system_fields=classified.system_fields,
                    )
                )
        return self._finish(entry, number, title, blocks)

    def _finish(self, entry: TocEntry, number: float, title: str, blocks: list[Block]) -> Chapter | None:
        if not blocks:
            return None
        return Chapter(
            novel_id=self.novel_id,
            number=number,
            title=title,
            source_href=entry.path,
            blocks=blocks,
        )


def _continuation(entries: list[TocEntry], position: int, spine: list[str]) -> tuple[tuple[str, str], ...]:
    """The spine files this entry's text runs on into, as (path, end anchor): every file between its own and the next
    entry's that no entry points at, then the next entry's file up to that entry's anchor. Text before a file's first
    anchor belongs to the previous chapter. Nothing after the last entry: that is licence or colophon, not story."""
    entry = entries[position]
    nxt = next((e for e in entries[position + 1:] if (e.path, e.fragment) != (entry.path, entry.fragment)), None)
    if nxt is None or nxt.path == entry.path or entry.path not in spine or nxt.path not in spine:
        return ()
    here, there = spine.index(entry.path), spine.index(nxt.path)
    if there <= here:
        return ()
    listed = {e.path for e in entries}
    parts = [(path, "") for path in spine[here + 1 : there] if path not in listed]
    if nxt.fragment:
        parts.append((nxt.path, nxt.fragment))
    return tuple(parts)


@dataclass(frozen=True, slots=True)
class ChapterRange:
    """An inclusive chapter range, e.g. ``1-199``.

    Inclusive at both ends because that is how a reader states it, and
    float-valued so split chapters land naturally: 45.1 falls inside ``1-199``
    without needing a special case.
    """

    start: float
    end: float

    def __contains__(self, number: object) -> bool:
        if not isinstance(number, int | float):
            return False
        return self.start <= float(number) <= self.end

    @classmethod
    def parse(cls, spec: str) -> ChapterRange:
        """Parse ``"1-199"``, ``"1"``, or ``"5-"``."""
        text = spec.strip()
        if "-" not in text:
            value = float(text)
            return cls(value, value)
        lo, _, hi = text.partition("-")
        return cls(
            float(lo) if lo.strip() else float("-inf"),
            float(hi) if hi.strip() else float("inf"),
        )

    def __str__(self) -> str:
        return f"{self.start:g}-{self.end:g}"
