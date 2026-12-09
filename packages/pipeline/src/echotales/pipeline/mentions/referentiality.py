"""Channel fusion and referentiality classification for mention proposals (Priority 2).

Merges overlapping proposals across NER, vocative, relational, title/office,
nominal, and pronoun channels; suppresses non-referential exclamations and
comparative predicates; and preserves channel/relation provenance in `evidence_json`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.proposers import MentionProposal, ProposalChannel


class ReferentialClass(StrEnum):
    """Referential status assigned to a merged candidate proposal."""

    PERSON = "person"
    ROLE = "role"
    RELATION = "relation"
    OBJECT = "object"
    AMBIGUOUS = "ambiguous"
    NON_REFERENTIAL = "non_referential"

    @property
    def is_referential(self) -> bool:
        return self not in (ReferentialClass.OBJECT, ReferentialClass.NON_REFERENTIAL)


@dataclass(slots=True)
class MergedProposal:
    """Deduplicated candidate mention carrying merged channel provenance."""

    surface: str
    start: int
    end: int
    entity_label: str
    score: float
    is_address: bool
    channels: tuple[str, ...]
    referentiality: ReferentialClass
    metadata: dict[str, object] = field(default_factory=dict)
    ner_span: object | None = None

    def to_evidence_json(self, base_json: str | None = None) -> str:
        payload: dict[str, object] = {}
        if base_json:
            try:
                loaded = json.loads(base_json)
                if isinstance(loaded, dict):
                    payload.update(loaded)
            except ValueError:
                pass
        payload["channels"] = list(self.channels)
        payload["referentiality"] = self.referentiality.value
        if self.is_address:
            payload["is_address"] = True
        for k, v in self.metadata.items():
            if k not in payload:
                payload[k] = v
        return json.dumps(payload, ensure_ascii=False)


_NON_PERSON_LABELS = frozenset({"item", "location", "place", "organization", "organisation", "loc", "gpe", "fac", "org"})
_EXCLAMATION_RE = re.compile(
    r"^(?:(?:my|good|oh|dear|by|for)\s+)?(?:god|lord|heavens|heaven|gracious)$|"
    r"^(?:lord\s+knows|god\s+knows|thank\s+(?:god|heaven)|dear\s+me)$",
    re.IGNORECASE,
)
_PRECEDING_SIMILE_RE = re.compile(r"\b(?:like|such|what)\s+$", re.IGNORECASE)
_FOLLOWING_LORD_REL_RE = re.compile(r"^(?:knows|willing|forbid)\b", re.IGNORECASE)


def classify_referentiality(
    surface: str,
    *,
    text: str = "",
    start: int = 0,
    end: int = 0,
    entity_label: str = "character",
    channels: Sequence[str] = (),
    is_address: bool = False,
    lexicon: Lexicon | None = None,
) -> ReferentialClass:
    """Classify whether `surface` refers to a character, role, relation, object, or nothing."""
    s = surface.strip()
    if not s:
        return ReferentialClass.NON_REFERENTIAL

    label = (entity_label or "character").strip().lower()
    if label in _NON_PERSON_LABELS:
        return ReferentialClass.OBJECT

    low = s.casefold()
    if _EXCLAMATION_RE.match(low) and not is_address:
        return ReferentialClass.NON_REFERENTIAL

    if text and start >= 0 and end <= len(text):
        before = text[max(0, start - 16) : start]
        after = text[end : min(len(text), end + 16)].lstrip()
        if ProposalChannel.NOMINAL.value in channels and _PRECEDING_SIMILE_RE.search(before):
            return ReferentialClass.NON_REFERENTIAL
        if low in ("lord", "god") and _FOLLOWING_LORD_REL_RE.match(after):
            return ReferentialClass.NON_REFERENTIAL

    ch_set = set(channels)
    if ProposalChannel.RELATIONAL.value in ch_set:
        return ReferentialClass.RELATION
    if ProposalChannel.TITLE_OFFICE.value in ch_set and ProposalChannel.NER.value not in ch_set:
        words = s.split()
        # A qualified title+name ("Lord Vane") or bare capitalized title ("Supreme Elder") could refer to one of
        # several holders unless anchored by a full name.
        if words[0].casefold() in ("the", "this", "that") or (lexicon is not None and lexicon.alias_type_for(s)):
            return ReferentialClass.ROLE
        return ReferentialClass.ROLE
    if ProposalChannel.NOMINAL.value in ch_set and ProposalChannel.NER.value not in ch_set:
        return ReferentialClass.ROLE if low.startswith("the ") else ReferentialClass.AMBIGUOUS
    return ReferentialClass.PERSON


def merge_and_filter_proposals(
    proposals: Sequence[MentionProposal],
    *,
    text: str = "",
    lexicon: Lexicon | None = None,
    keep_nested_pronouns: bool = True,
) -> list[MergedProposal]:
    """Combine exact-span duplicates, suppress non-referentials, and arbitrate overlaps."""
    grouped: dict[tuple[int, int], list[MentionProposal]] = defaultdict(list)
    for prop in proposals:
        if prop.end <= prop.start or not prop.surface.strip():
            continue
        grouped[(prop.start, prop.end)].append(prop)

    merged: list[MergedProposal] = []
    for (start, end), items in grouped.items():
        # Prefer NER label/casing when NER proposed this exact span.
        items_sorted = sorted(items, key=lambda p: (p.channel != ProposalChannel.NER, -p.score))
        lead = items_sorted[0]
        channels = tuple(dict.fromkeys(p.channel.value for p in items))
        is_address = any(p.is_address for p in items)
        meta: dict[str, object] = {}
        ner_span = None
        label = lead.entity_label
        best_score = max(p.score for p in items)
        for p in items:
            if p.ner_span is not None and ner_span is None:
                ner_span = p.ner_span
                label = p.entity_label
            meta.update(p.metadata)

        ref = classify_referentiality(
            lead.surface,
            text=text,
            start=start,
            end=end,
            entity_label=label,
            channels=channels,
            is_address=is_address,
            lexicon=lexicon,
        )
        if not ref.is_referential:
            continue

        merged.append(
            MergedProposal(
                surface=lead.surface,
                start=start,
                end=end,
                entity_label=label,
                score=best_score,
                is_address=is_address,
                channels=channels,
                referentiality=ref,
                metadata=meta,
                ner_span=ner_span,
            )
        )

    # Arbitrate overlaps:
    # - Keep longer/higher-priority non-pronoun spans when two non-pronoun spans overlap.
    # - Keep possessive/nested pronouns when `keep_nested_pronouns=True` and the outer span
    #   is a relational NP ("his" inside "his uncle"), because both refer to distinct entities.
    def _priority(mp: MergedProposal) -> tuple[int, int, float]:
        is_pron_only = mp.channels == (ProposalChannel.PRONOUN.value,)
        has_ner_or_title = bool(
            set(mp.channels) & {ProposalChannel.NER.value, ProposalChannel.GAZETTEER.value, ProposalChannel.TITLE_OFFICE.value, ProposalChannel.VOCATIVE.value}
        )
        tier = 0 if is_pron_only else (2 if has_ner_or_title else 1)
        return (tier, mp.end - mp.start, mp.score)

    non_pron = [mp for mp in merged if mp.channels != (ProposalChannel.PRONOUN.value,)]
    prons = [mp for mp in merged if mp.channels == (ProposalChannel.PRONOUN.value,)]

    kept_non_pron: list[MergedProposal] = []
    for mp in sorted(non_pron, key=_priority, reverse=True):
        overlaps_kept = False
        for k in kept_non_pron:
            if max(mp.start, k.start) < min(mp.end, k.end):
                # Allow a vocative/NER nested inside a longer relational only? No, longest wins cleanly.
                overlaps_kept = True
                break
        if not overlaps_kept:
            kept_non_pron.append(mp)

    kept_prons: list[MergedProposal] = []
    for mp in prons:
        conflict = False
        for k in kept_non_pron:
            if max(mp.start, k.start) < min(mp.end, k.end):
                is_possessive_in_relation = (
                    keep_nested_pronouns
                    and k.referentiality is ReferentialClass.RELATION
                    and mp.start == k.start
                    and mp.end < k.end
                )
                if not is_possessive_in_relation:
                    conflict = True
                    break
        if not conflict:
            kept_prons.append(mp)

    out = kept_non_pron + kept_prons
    out.sort(key=lambda m: (m.start, m.end))
    return out
