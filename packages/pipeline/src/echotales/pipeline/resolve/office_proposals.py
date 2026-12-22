"""Draft faction office annotations for Studio import using the offline dependency parser."""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from echotales.core.enums import EntityStatus, TargetKind
from echotales.core.models import DiscoursePosition
from echotales.core.state import StateResolver
from echotales.core.store import normalize_alias
from echotales.pipeline.bible.world_style import _QUOTED
from echotales.pipeline.eval.annotation_records import STATUS_MACHINE
from echotales.pipeline.segment.presence import _parser
from echotales.pipeline.storyboard.group_evidence import _ORGANISATIONS, _named_kinds

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from echotales.core.store import Store
    from spacy.tokens import Span, Token

_GROUP_ROLES = {
    "captain",
    "councillor",
    "councilor",
    "deacon",
    "delegate",
    "director",
    "elder",
    "magistrate",
    "officer",
    "trustee",
}
_PLURALS = {f"{role}s": role for role in _GROUP_ROLES}
_UNASSERTED = re.compile(
    r"\b(?:no|not|never|neither|nor|or|without|if|unless|whether|perhaps|maybe|possibly|"
    r"den(?:y|ies|ied|ying|ial)|alleg(?:e[sd]?|ing|edly)|pretend\w*|hypothetical)\b|n['’]t\b|\?",
    re.I,
)
_NAME_MODIFIERS = {"compound", "flat", "amod", "nmod"}


def normalize_office_type(title: str) -> str:
    name = normalize_alias(title)
    return _PLURALS.get(name, name)


def is_group_office(title: str) -> bool:
    return normalize_office_type(title) in _GROUP_ROLES


class _OfficeEntities:
    def __init__(self, store: Store, novel_id: str) -> None:
        self.resolver = StateResolver(store, novel_id)
        self.kinds: dict[str, TargetKind] = {}
        self.labels: dict[tuple[TargetKind, str], set[str]] = defaultdict(set)
        for entity in store.all_selves(novel_id):
            if entity.status != EntityStatus.MERGED:
                self.kinds[entity.id] = entity.kind
                self.labels[entity.kind, normalize_alias(entity.canonical_label)].add(entity.id)

    def matches(
        self, surface: str, kind: TargetKind, chapter: float, position: DiscoursePosition
    ) -> set[str]:
        if not surface:
            return set()
        ids = self.labels.get((kind, normalize_alias(surface)), set())
        aliases = self.resolver.resolve_alias(surface, position=chapter, knowledge_pos=position)
        return ids | {target for _, target, _ in aliases if self.kinds.get(target) == kind}


def _of_objects(head: Token) -> list[Token]:
    return [
        obj
        for prep in head.children
        if prep.dep_ == "prep" and prep.lower_ == "of"
        for obj in prep.children
        if obj.dep_ == "pobj"
    ]


def _owner_heads(head: Token, title: Token) -> list[Token]:
    return _of_objects(head) + [
        child
        for child in head.children
        if child != title
        and (child.dep_ == "poss" or (child.dep_ in {"compound", "nmod"} and child.i < title.i))
    ]


def _name_start(head: Token, after: int = -1) -> int:
    return min(
        (_name_start(t, after) for t in head.lefts if after < t.i and t.dep_ in _NAME_MODIFIERS),
        default=head.i,
    )


def _owner_span(head: Token) -> Span | None:
    if head.dep_ == "conj" or any(t != head and t.dep_ in {"conj", "poss"} for t in head.subtree):
        return None
    start = _name_start(head)
    end = head.i + 1
    # Some faction names contain an internal of-phrase. Looking up only the
    # head would collapse distinct names which share the same institutional noun.
    while objects := _of_objects(head):
        if len(objects) != 1 or objects[0].i <= head.i:
            return None
        head = objects[0]
        end = head.i + 1
    return head.doc[start:end]


def _holder_and_owners(title: Token) -> tuple[Span | None, list[Token]]:
    owners = _owner_heads(title, title)
    head = title.head
    if head.pos_ != "PROPN" or title == head:
        return None, owners
    if title.dep_ == "appos":
        return head.doc[_name_start(head) : head.i + 1], owners
    if title.dep_ in _NAME_MODIFIERS and title.i < head.i:
        name = head.doc[_name_start(head, after=title.i) : head.i + 1]
        if name.start == title.i + 1:
            return name, owners + _owner_heads(head, title)
    return None, owners


def _span(span: Span) -> list[int]:
    return [span.start_char, span.end_char]


def propose_offices(
    store: Store,
    novel_id: str,
    chapters: Sequence[float] | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield Studio import rows. Offsets in the named spans are block-relative."""
    parser = _parser()
    if parser is None:
        return
    entities = _OfficeEntities(store, novel_id)
    for number in chapters if chapters is not None else store.chapter_numbers(novel_id):
        chapter = store.get_chapter(novel_id, number)
        if chapter is None:
            continue
        block_start = 0
        # kind -> named organisations of that kind the chapter's narration has given so far ("the Gu Yue clan").
        named: dict[str, set[str]] = defaultdict(set)
        # One card per office and holder per chapter: RI ch20 named "the academy elder" seven times.
        seen: set[tuple[str, str, str]] = set()
        for block in chapter.blocks:
            if not block.block_type.is_story_content:
                continue
            position = DiscoursePosition(chapter=int(number), offset=block.index)
            quotes = [match.span() for match in _QUOTED.finditer(block.text)]
            for sentence in parser(block.text).sents:
                # Speech is not narration: on RI ch1-20 the only proposal was a vocative, "Sir elder".
                if any(start < sentence.end_char and end > sentence.start_char for start, end in quotes):
                    continue
                for kind, name in _named_kinds(sentence):
                    named[kind].add(name)
                if _UNASSERTED.search(sentence.text) or any(
                    t.tag_ == "MD" or t.dep_ == "neg" for t in sentence
                ):
                    continue
                for title in sentence:
                    if not is_group_office(title.lower_):
                        continue
                    holder, owners = _holder_and_owners(title)
                    if len(owners) != 1 or (org := _owner_span(owners[0])) is None:
                        continue
                    org_text = org.text
                    if org_text.casefold() in _ORGANISATIONS:
                        # A bare kind ("the clan's elders", "clan elders") names the one organisation of that kind
                        # the chapter has named so far; with none or two, nothing is proposed.
                        if len(named[org_text.casefold()]) != 1:
                            continue
                        org_text = next(iter(named[org_text.casefold()]))
                    org_ids = entities.matches(org_text, TargetKind.ORGANIZATION, number, position)
                    if len(org_ids) > 1 or (
                        not org_ids and not any(t.pos_ == "PROPN" for t in org) and org_text == org.text
                    ):
                        continue
                    key = (normalize_office_type(title.text), org_text.casefold(),
                           holder.text.casefold() if holder is not None else "")
                    if key in seen:
                        continue
                    seen.add(key)
                    holder_ids = entities.matches(
                        holder.text if holder is not None else "", TargetKind.SELF, number, position
                    )
                    yield {
                        "layer": "offices",
                        "status": STATUS_MACHINE,
                        "truth_status": STATUS_MACHINE,
                        "model_id": "offline-dependency-parser",
                        "chapter": number,
                        "evidence_chapter": number,
                        "observed_at_chapter": number,
                        "block_index": block.index,
                        "evidence_quote": sentence.text,
                        "evidence_start": block_start + sentence.start_char,
                        "evidence_end": block_start + sentence.end_char,
                        "title": title.text,
                        "title_span": _span(title.doc[title.i : title.i + 1]),
                        "org": org_text,
                        "org_id": next(iter(org_ids), None),
                        "org_span": _span(org),
                        "holder": holder.text if holder is not None else "",
                        "holder_self_id": next(iter(holder_ids)) if len(holder_ids) == 1 else None,
                        "holder_span": _span(holder) if holder is not None else None,
                        "single_holder": False,
                        "valid_from": None,
                        "valid_until": None,
                        "learned_at_pos": position.model_dump(),
                    }
            # Studio offsets are measured against Chapter.story_text.
            block_start += len(block.text) + 2


def main(argv: Sequence[str] | None = None) -> int:
    from echotales.pipeline.knowledge.breakdown.context_pack import open_readonly_store
    from echotales.pipeline.knowledge.common import parse_range
    from echotales.pipeline.paths import db_path

    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--novel", required=True)
    cli.add_argument("--db", type=Path)
    cli.add_argument("--chapters", required=True, help="Inclusive chapter range, e.g. 1-10.")
    cli.add_argument("--output", type=Path, required=True, help="JSONL for Studio import.")
    args = cli.parse_args(argv)
    db = args.db or db_path(args.novel)
    if not db.is_file():
        cli.error(f"Store database does not exist at {db}")
    if args.output.resolve() == db.resolve() or (args.output.exists() and args.output.samefile(db)):
        cli.error("--output must be a separate JSONL file")
    if _parser() is None:
        cli.error("the offline en_core_web_sm dependency parser is unavailable")
    with open_readonly_store(db) as store:
        try:
            chapters = parse_range(args.chapters, store.chapter_numbers(args.novel))
        except ValueError as exc:
            cli.error(f"invalid --chapters range ({exc})")
        with args.output.open("w", encoding="utf-8") as output:
            for row in propose_offices(store, args.novel, chapters):
                output.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
