"""Designation typer (replan Phase E, "An alias is not one thing", R004).

`AliasType` says how a surface form behaves for resolution; `DesignationType` says what the form *is* (a title, an
office, a pseudonym, a handle, a kinship description), which decides who may use it and who may know it. This module
fills `alias_binding.designation_type` for bindings that have none, from surface cues and the text around the first
mention. It never changes `alias_type`, never moves a binding to another entity, and never reads a world term: the
word lists are English honorifics, offices and kinship terms plus the repo's existing title lexicon.

The typed value is a refinement of `designation_type_for(alias_type)` (the deterministic default every old row
already reads back as), so a cue that does not fire leaves the default; the typer only ever moves a row to a more
specific type with an anchor (precision over recall).
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field

from echotales.core.enums import AliasType, DesignationType, designation_type_for
from echotales.core.models import AliasBinding
from echotales.core.store import Store
from echotales.pipeline.ingest.normalize import _FAMILY_TITLES, comparison_key
from echotales.pipeline.mentions.alias_type import _TRANSFERABLE_TITLE_NOUNS

_KINSHIP = frozenset(
    ["father", "mother", "brother", "sister", "son", "daughter", "uncle", "aunt", "cousin", "nephew", "niece", "grandfather", "grandmother", "grandson", "granddaughter", "husband", "wife", "spouse", "parent", "child", "sibling", "papa", "mama", "dad", "mom", "stepfather", "stepmother"]
)
_OFFICES = frozenset(
    ["king", "queen", "emperor", "empress", "prince", "princess", "duke", "duchess", "earl", "baron", "baroness", "count", "countess", "governor", "mayor", "captain", "sheriff", "minister", "chancellor", "warden", "bishop", "archbishop", "pope", "abbot", "abbess", "judge", "magistrate", "commander", "general", "admiral", "colonel", "major", "lieutenant", "sergeant", "chief", "president", "premier", "consul", "regent", "steward", "treasurer", "marshal", "constable", "headmaster", "dean", "director", "chairman"]
)
_TITLE_FIRST = _FAMILY_TITLES | frozenset(["dr", "doctor", "professor", "prof", "reverend", "rev", "father", "brother", "sister", "madam", "madame"])

_HANDLE = re.compile(r"^@\w{2,}$|^[a-z][a-z0-9]*[_.-]?[a-z0-9]*\d{2,}$|^\w+_\w+_\w+$|^xx\w+xx$", re.I)
_ANONYMOUS = re.compile(r"^(?:a|an|some|another)\b|\b(?:someone|somebody|stranger|figure|unknown|shadow)\b", re.I)
_GROUP = re.compile(r"^the\s+(?:[a-z]+\s+)?[a-z]{3,}s$")

# Context cues (the text just before/around the first mention). Order is precedence.
_CTX: tuple[tuple[re.Pattern[str], DesignationType], ...] = (
    (re.compile(r"\b(?:impersonat\w+|posed as|posing as|pretended to be|pretending to be|passed (?:himself|herself) off as)\b", re.I), DesignationType.IMPERSONATION),
    (re.compile(r"\b(?:disguised (?:himself|herself|themselves)? ?as|under a false name|false identity|false name)\b", re.I), DesignationType.FALSE_IDENTITY),
    (re.compile(r"\b(?:stage name|performed as|performing as|on stage as)\b", re.I), DesignationType.PERFORMANCE_PERSONA),
    (re.compile(r"\b(?:secret identity|true identity|secretly (?:the|was|is)|in truth (?:he|she|they) (?:was|is))\b", re.I), DesignationType.SECRET_IDENTITY),
    (re.compile(r"\b(?:pen name|nom de plume|alias|under the name|went by the name|called (?:himself|herself|themselves)|calling (?:himself|herself|themselves)|assumed the name)\b", re.I), DesignationType.PSEUDONYM),
    (re.compile(r"\b(?:username|user name|handle|screen name|account name|logged in as|posted as)\b", re.I), DesignationType.ACCOUNT_HANDLE),
    (re.compile(r"\b(?:true name|taboo name|ritual name|name of power|initiation name)\b", re.I), DesignationType.RITUAL_NAME),
    (re.compile(r"\b(?:original owner|this body|the body'?s (?:original|previous)|name of the body)\b", re.I), DesignationType.BODY_NAME),
    (re.compile(r"\b(?:nicknamed|nickname|dubbed|known to (?:his|her|their) friends as|affectionately called)\b", re.I), DesignationType.NICKNAME),
    (re.compile(r"\b(?:succeeded|inherited|inheriting|heir to)\b.{0,40}\b(?:title|throne|seat|crown|dukedom|barony|earldom)\b|\bthe (?:new|late)\b.{0,20}\b(?:duke|duchess|earl|baron|king|queen)\b", re.I), DesignationType.INHERITED_TITLE),
)


def _strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _flat(s: str) -> str:
    return re.sub(r"[\W_]+", "", _strip_accents(s).casefold())


def classify_designation(
    alias: str,
    alias_type: AliasType,
    *,
    context: str = "",
    known_names: tuple[str, ...] = (),
) -> DesignationType:
    """The designation type of one binding. Falls back to `designation_type_for(alias_type)` when no cue fires."""
    default = designation_type_for(alias_type)
    a = alias.strip()
    low = a.casefold()
    words = low.split()

    # Context first, but only for forms that are plausibly a *name-like* designation: a pseudonym cue next to the
    # word "the" would otherwise retype ordinary descriptions.
    if context and alias_type is not AliasType.GENERIC_DESCRIPTOR:
        window = context
        for pat, dtype in _CTX:
            if pat.search(window):
                return dtype
    if _HANDLE.match(a):
        return DesignationType.ACCOUNT_HANDLE
    if alias_type is AliasType.RIGID_NAME:
        # A spelling variant of a name the novel already has: same letters once accents/case/punctuation go.
        flat = _flat(a)
        for known in known_names:
            # Only letters differ (accents, case, hyphens, spacing). `comparison_key` is deliberately not used: it
            # drops honorifics and plurals, which typed "King George III"/"George III" as one spelling of a name.
            if known != a and flat and _flat(known) == flat:
                return DesignationType.ORTHOGRAPHIC_VARIANT
        if words and words[0].rstrip(".") in _TITLE_FIRST and len(words) >= 2:
            return DesignationType.TITLE
        return default
    head = words[-1] if words else ""
    first = words[0].rstrip(".") if words else ""
    stripped = [w for w in words if w not in ("the", "a", "an", "his", "her", "their", "my", "our", "your", "of")]
    relational = alias_type is AliasType.RELATIONAL_DEICTIC or first in ("his", "her", "their", "my", "our", "your")
    if stripped and stripped[0] in _KINSHIP and (relational or len(stripped) == 1):
        return DesignationType.KINSHIP_DESCRIPTION
    if alias_type in (AliasType.EPITHET, AliasType.TAROT_TITLE, AliasType.PATHWAY_TITLE):
        return default  # an epithet that happens to contain an office word ("The Emperor" card) is not an office
    if low in _TRANSFERABLE_TITLE_NOUNS or " ".join(stripped) in _TRANSFERABLE_TITLE_NOUNS:
        return DesignationType.OFFICE
    if (stripped and stripped[0] in _OFFICES) or head in _OFFICES:
        return DesignationType.OFFICE
    if first in _TITLE_FIRST:
        return DesignationType.TITLE
    if alias_type is AliasType.GENERIC_DESCRIPTOR or default is DesignationType.TEMPORARY_DESCRIPTION:
        if _ANONYMOUS.search(low):
            return DesignationType.ANONYMOUS_SLOT
        if _GROUP.match(low):
            return DesignationType.GROUP_LABEL
    return default


@dataclass(slots=True)
class DesignationReport:
    novel_id: str
    bindings_seen: int = 0
    typed: int = 0
    refined: int = 0  # typed to something other than the AliasType default
    by_type: dict[str, int] = field(default_factory=dict)


def type_binding(binding: AliasBinding, *, context: str = "", known_names: tuple[str, ...] = ()) -> AliasBinding:
    """A copy of `binding` with `designation_type` filled when it has none (new-binding entry point)."""
    if binding.designation_type is not None:
        return binding
    dt = classify_designation(binding.alias, binding.alias_type, context=f"{binding.evidence} {context}".strip(), known_names=known_names)
    return binding.model_copy(update={"designation_type": dt})


def _first_mention_context(store: Store, novel_id: str, wanted: set[str], before: int = 70) -> dict[str, str]:
    """Comparison key -> the `before` characters preceding its first mention (one pass over mentions).

    Only the text *before* the form is read: a naming cue ("calling himself", "under the name") introduces the name
    it precedes, and a wider window types a neighbour's pseudonym onto this alias.
    """
    first: dict[str, tuple[float, int, int, int]] = {}
    for m in store.get_mentions(novel_id):
        key = comparison_key(m.text) or m.text.casefold()
        if key in wanted and key not in first:
            first[key] = (m.chapter, m.block_index, m.offset, m.end_offset or m.offset + len(m.text))
    by_chapter: dict[float, list[tuple[str, int, int, int]]] = defaultdict(list)
    for key, (ch, bi, s, e) in first.items():
        by_chapter[ch].append((key, bi, s, e))
    out: dict[str, str] = {}
    for ch, items in by_chapter.items():
        chapter = store.get_chapter(novel_id, ch)
        if chapter is None:
            continue
        blocks = {b.index: b.text for b in chapter.blocks}
        for key, bi, s, _e in items:
            t = blocks.get(bi, "")
            out[key] = t[max(0, s - before): s]
    return out


def fill_designation_types(store: Store, novel_id: str) -> DesignationReport:
    """Type every alias binding of the novel whose `designation_type` is NULL. Existing typed rows are untouched."""
    rep = DesignationReport(novel_id=novel_id)
    rows = list(
        store.conn.execute(
            "SELECT id, alias, alias_type, evidence FROM alias_binding WHERE novel_id=? AND designation_type IS NULL",
            (novel_id,),
        )
    )
    if not rows:
        return rep
    names = tuple(
        {r["alias"] for r in store.conn.execute("SELECT alias FROM alias_binding WHERE novel_id=? AND alias_type='RIGID_NAME'", (novel_id,))}
    )
    ctx = _first_mention_context(store, novel_id, {comparison_key(r["alias"]) or r["alias"].casefold() for r in rows})
    for r in rows:
        rep.bindings_seen += 1
        at = AliasType(r["alias_type"])
        context = f"{r['evidence'] or ''} {ctx.get(comparison_key(r['alias']) or r['alias'].casefold(), '')}"
        dt = classify_designation(r["alias"], at, context=context, known_names=names)
        store.conn.execute("UPDATE alias_binding SET designation_type=? WHERE id=? AND designation_type IS NULL", (dt.value, r["id"]))
        rep.typed += 1
        rep.refined += dt is not designation_type_for(at)
        rep.by_type[dt.value] = rep.by_type.get(dt.value, 0) + 1
    store.conn.commit()
    return rep


__all__ = ["DesignationReport", "classify_designation", "fill_designation_types", "type_binding"]
