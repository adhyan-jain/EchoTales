"""Source-bounded ownership and wardrobe for anonymous groups."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import TYPE_CHECKING

from echotales.pipeline.bible.world_style import _QUOTED
from echotales.pipeline.render.subjects import is_anonymous
from echotales.pipeline.segment.presence import _parser

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from echotales.pipeline.storyboard.schema import CastMember, Panel, Segment, Storyboard
    from spacy.tokens import Doc, Span, Token

# A clan's elders needed a hand-written reviewed rule to render their white
# ceremonial robes. Bind wardrobe to the stated group before prompt assembly.
_GROUPS = {
    "acolytes", "apprentices", "attendants", "captains", "delegates", "disciples", "elders",
    "guards", "initiates", "knights", "members", "monks", "novices", "nuns", "officers",
    "pilgrims", "priests", "recruits", "sailors", "servants", "soldiers", "students",
    "volunteers", "warriors", "workers", "worshippers",
}
_ORGANISATIONS = {
    "abbey", "academy", "alliance", "army", "assembly", "association", "battalion", "brigade",
    "brotherhood", "church", "clan", "college", "committee", "company", "congregation", "corps",
    "council", "court", "coven", "crew", "cult", "delegation", "department", "dynasty", "faction",
    "fellowship", "fleet", "guild", "house", "legion", "league", "monastery", "order",
    "regiment", "school", "sect", "sisterhood", "society", "temple", "tribe", "union",
}
_GARMENT = re.compile(
    # "garments" is how RI ch1 dresses its clan elders ("loose white ceremonial garments").
    r"(?:apparel|armbands?|armor|armour|attire|belts?|boots?|caps?|cloaks?|clothes|clothing|coats?|cords?|crowns?|cuffs?|"
    r"garbs?|garments?|livery|raiment|"
    r"dress(?:es)?|gloves?|gowns?|hats?|headbands?|helmets?|hoods?|jackets?|masks?|"
    r"robes?|sandals?|sash(?:es)?|scar(?:f|ves)|shawls?|shirts?|shoes?|skirts?|trousers|"
    r"tunics?|uniforms?|veils?|vestments?|vests?)"
)
_UNASSERTED = re.compile(
    r"\b(?:if|unless|whether|would|could|should|might|may|will|perhaps|maybe|possibly|apparently|"
    r"imagin\w*|dream\w*|wish\w*|seem\w*|den(?:y|ies|ied|ying|ial)|"
    r"no|not|never|without|neither|nor|or|respectively)\b|n['’]t\b",
    re.I,
)
_WEAR = {"wear", "wears", "wearing", "wore", "worn"}
_DRESS = {"dress", "dresses", "dressing", "dressed"}
_IN_WARDROBE = re.compile(
    r"be|is|are|was|were|been|being|arriv\w*|appear\w*|come[sn]?|came|enter\w*|gather\w*|"
    r"kneel\w*|knelt|march\w*|sit\w*|sat|stand\w*|stood|wait\w*|walk\w*"
)
_SUBJECT = {"nsubj", "nsubjpass"}


@dataclass(frozen=True)
class SourceSpan:
    block: int
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class GroupEvidence:
    group: SourceSpan
    owner: SourceSpan | None
    clothing: tuple[SourceSpan, ...] = ()
    # A name stated directly or the sole name given for a bare kind such as "the clan".
    named_owner: str = ""
    asserted: bool = True


@lru_cache(maxsize=256)
def _parse(text: str) -> Doc | None:
    parser = _parser()
    return parser(text) if parser is not None else None


def _is_group(token: Token) -> bool:
    return token.lower_ in _GROUPS and token.pos_ in {"NOUN", "PROPN"} and token.dep_ != "compound"


def _of_objects(head: Token) -> list[Token]:
    return [
        obj for prep in head.children if prep.dep_ == "prep" and prep.lower_ == "of"
        for obj in prep.children if obj.dep_ == "pobj"
    ]


def _owner_heads(group: Token) -> list[Token]:
    return [
        child for child in group.children
        if child.dep_ == "poss" or (
            child.dep_ in {"compound", "nmod"}
            and (child.pos_ == "PROPN" or child.lower_ in _ORGANISATIONS)
        )
    ] + _of_objects(group)


def _phrase(head: Token, modifiers: set[str]) -> Span:
    start = min((t.left_edge.i for t in head.lefts if t.dep_ in modifiers), default=head.i)
    return head.doc[start:head.i + 1]


def _owner(heads: list[Token]) -> Span | None:
    if len(heads) != 1:
        return None
    head = heads[0]
    if head.lower_ not in _ORGANISATIONS or any(t.dep_ in {"conj", "poss"} for t in head.children):
        return None
    phrase = _phrase(head, {"amod", "compound", "flat"})
    names = _of_objects(head)
    if not names:
        return phrase
    # Keep titles such as "Order of the Red Rose" whole. The kind word alone
    # would give differently named organisations the same wardrobe key.
    if len(names) != 1 or names[0].pos_ != "PROPN" or any(
        token.dep_ in {"conj", "poss", "prep"} for token in names[0].children
    ):
        return None
    return head.doc[phrase.start:names[0].i + 1]


def _span(block: int, phrase: Span) -> SourceSpan:
    return SourceSpan(block, phrase.start_char, phrase.end_char, phrase.text)


def _wearer(garment: Token) -> Token | None:
    noun = garment
    while noun.dep_ == "conj":
        noun = noun.head
    verb = noun.head
    if noun.dep_ == "pobj" and verb.lower_ in {"in", "with"}:
        prep, verb = verb, verb.head
        if _is_group(verb):
            return verb
        if prep.lower_ != "in" or any(t.dep_ == "dobj" for t in verb.children):
            return None
        if verb.lower_ not in _DRESS and not _IN_WARDROBE.fullmatch(verb.lower_):
            return None
    elif noun.dep_ != "dobj" or verb.lower_ not in _WEAR:
        return None
    subjects = [t for t in verb.children if t.dep_ in _SUBJECT]
    if len(subjects) == 1 and not any(t.dep_ == "conj" for t in subjects[0].children):
        return subjects[0]
    if not subjects and verb.dep_ == "acl" and verb.lower_ in _WEAR | _DRESS:
        return verb.head
    return None


def _predicate_group(verb: Token) -> Token | None:
    # "They wore white garments, and were all the clan's elders": the copula conjunct says who "they" are.
    attrs = [
        attr for conj in verb.children if conj.dep_ == "conj" and conj.lemma_ == "be"
        for attr in conj.children if attr.dep_ == "attr" and _is_group(attr)
    ]
    return attrs[0] if len(attrs) == 1 else None


def _named_kinds(sentence: Span) -> list[tuple[str, str]]:
    # "the head of the Gu Yue clan": a kind word carrying a proper-name compound names one organisation.
    # A list, not a dict: one sentence can name two clans, and both must make the bare kind ambiguous.
    return [
        (token.lower_, _phrase(token, {"compound", "flat"}).text) for token in sentence
        if token.lower_ in _ORGANISATIONS and any(
            child.dep_ in {"compound", "flat"} and child.pos_ == "PROPN" for child in token.children
        )
    ]


def _antecedents(block: int, tokens: Iterable[Token]) -> list[tuple[int, int]]:
    # No coreference pass. A competing plural or coordinated nominal blocks “they”.
    return [
        (block, t.i) for t in tokens if t.dep_ not in {"compound", "poss"} and (
            (t.tag_ in {"NNS", "NNPS"} and not _GARMENT.fullmatch(t.lower_))
            or t.lower_ == "they"
            or (t.dep_ == "conj" and t.pos_ in {"NOUN", "PROPN"})
        )
    ]


def extract_group_evidence(source_blocks: dict[int, str]) -> tuple[GroupEvidence, ...]:
    """Read disclosed scene blocks, retaining offsets into the original text."""
    evidence: dict[tuple[int, int], GroupEvidence] = {}
    previous: list[tuple[int, int]] = []
    # kind -> named organisations of that kind seen so far in the scene's narration (never in quoted speech).
    named: dict[str, set[str]] = {}
    last_block = None
    for block, text in sorted(source_blocks.items()):
        doc = _parse(text)
        if doc is None or not doc:
            previous = []
            continue
        if last_block != block - 1:
            previous = []
        last_block = block
        quotes = [match.span() for match in _QUOTED.finditer(text)]
        for sentence in doc.sents:
            if any(start < sentence.end_char and end > sentence.start_char for start, end in quotes):
                previous = []
                continue
            for kind, name in _named_kinds(sentence):
                named.setdefault(kind, set()).add(name)
            asserted = not _UNASSERTED.search(sentence.text)
            for group in filter(_is_group, sentence):
                # A partitive ("one of the elders") cannot speak for the whole group.
                owner = None if group.dep_ == "pobj" and group.head.lower_ == "of" else _owner(_owner_heads(group))
                # A bare kind ("the clan's elders") refers to the one named organisation of that kind the scene
                # has given; with two (a visiting clan), it stays the bare kind.
                kind_names = named.get(owner.text.casefold(), set()) if owner is not None else set()
                named_owner = ""
                if owner is not None and any(t.pos_ == "PROPN" and t.lower_ not in _ORGANISATIONS for t in owner):
                    named_owner = owner.text
                elif len(kind_names) == 1:
                    named_owner = next(iter(kind_names))
                evidence[block, group.i] = GroupEvidence(
                    _span(block, doc[group.i:group.i + 1]),
                    _span(block, owner) if owner is not None else None,
                    named_owner=named_owner,
                    asserted=asserted,
                )
            if not asserted:
                previous = []
                continue
            for token in sentence:
                if not _GARMENT.fullmatch(token.lower_) or (wearer := _wearer(token)) is None:
                    continue
                wearer_key = (block, wearer.i)
                if wearer.lower_ == "they" and (predicate := _predicate_group(wearer.head)) is not None:
                    wearer_key = (block, predicate.i)
                elif wearer.lower_ == "they":
                    candidates = _antecedents(block, doc[sentence.start:wearer.i]) or previous
                    if len(candidates) != 1:
                        continue
                    wearer_key = candidates[0]
                if (group := evidence.get(wearer_key)) is not None and group.owner is not None:
                    garment = _span(block, _phrase(token, {"amod", "compound", "nummod"}))
                    evidence[wearer_key] = replace(group, clothing=(*group.clothing, garment))
            previous = _antecedents(block, sentence)
    return tuple(evidence.values())


def _matching_groups(name: str, evidence: tuple[GroupEvidence, ...]) -> tuple[GroupEvidence, ...]:
    doc = _parse(name)
    heads = [token for token in doc if _is_group(token)] if doc is not None else []
    if len(heads) != 1:
        return ()
    head = heads[0]
    owner_heads = _owner_heads(head)
    owner = _owner(owner_heads)
    if owner_heads and owner is None:
        return ()
    return tuple(
        row for row in evidence if row.owner is not None and row.group.text.casefold() == head.lower_
        and (owner is None or owner.text.casefold() == row.owner.text.casefold())
    )


def _clauses(name: str, evidence: tuple[GroupEvidence, ...]) -> tuple[str, ...]:
    matching = _matching_groups(name, evidence)
    if len({row.owner.text.casefold() for row in matching if row.owner}) != 1:
        return ()
    return tuple(dict.fromkeys(
        f"the {row.named_owner or row.owner.text} {row.group.text.casefold()} wear {garment.text}"
        for row in matching if row.owner is not None for garment in row.clothing
    ))


def _panel_group_evidence(
    board: Storyboard, source_blocks: dict[int, str],
) -> Iterator[tuple[Panel, Segment, list[CastMember], tuple[GroupEvidence, ...]]]:
    segments = {segment.segment_id: segment for segment in board.segments}
    withheld = {block for panel in board.panels if panel.withheld for block in panel.source_blocks}
    scenes = {}
    for panel in board.panels:
        segment = segments.get(panel.segment_id)
        first = min(panel.source_blocks, default=-1)
        if (
            panel.withheld or segment is None or segment.chapter != board.chapter
            or panel.layer != segment.layer or panel.layer in {"imagined", "dream"}
            or first not in source_blocks or not segment.block_from <= first <= segment.block_to
        ):
            continue
        members = [member for member in panel.cast if is_anonymous(member.entity_id)]
        if not members:
            continue
        if segment.segment_id not in scenes:
            scenes[segment.segment_id] = extract_group_evidence({
                block: source_blocks[block] for block in range(segment.block_from, segment.block_to + 1)
                if block in source_blocks and block not in withheld
            })
        yield panel, segment, members, scenes[segment.segment_id]


def project_groups(board: Storyboard, source_blocks: dict[int, str]) -> dict[str, tuple[str, ...]]:
    """Project wardrobe onto the visible anonymous cast of each disclosed scene."""
    return {
        panel.panel_id: tuple(dict.fromkeys(
            clause for member in members for clause in _clauses(member.name, evidence)
        ))
        for panel, _, members, evidence in _panel_group_evidence(board, source_blocks)
    }


def group_office_candidates(
    board: Storyboard, source_blocks: dict[int, str],
) -> Iterator[tuple[Panel, Segment, str, str, str]]:
    """Yield anonymous cast labels with a single source-attested named owner."""
    for panel, segment, members, evidence in _panel_group_evidence(board, source_blocks):
        for member in members:
            owners = {}
            for row in _matching_groups(member.name, evidence):
                if not row.asserted:
                    continue
                # An unresolved kind is still a competing reading of the cast label.
                if not row.named_owner:
                    break
                owners[row.named_owner.casefold()] = (row.named_owner, row.group.text)
            else:
                if len(owners) == 1:
                    owner, role = next(iter(owners.values()))
                    yield panel, segment, member.entity_id, owner, role
