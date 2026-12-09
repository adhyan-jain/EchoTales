"""Negative identity evidence extraction and hard cannot-link enforcement (EGIS Priority 3B).

Distinguishes hard logical impossibility (`cannot_link` from simultaneous distinct
presence, direct speaker->addressee dialogue, explicit coordination/contrast, or
single-holder office clashes) from soft negative evidence (incompatible faction or
appearance attributes, which never permanently block disguised identities).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Sequence

from echotales.core.enums import (
    EventType,
    ReferenceMode,
    SpanType,
    TargetKind,
)
from echotales.core.models import (
    MAIN_TIMELINE,
    CannotLinkConstraint,
    DiscoursePosition,
    Mention,
    ResolutionEvent,
    Span,
    StateOfResult,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store

_COORD_GAP_RE = re.compile(r"^\s*(?:,|and|with|versus|vs\.?|against|or|beside|facing|unlike)\s+$", re.I)


def _pair_id(novel_id: str, self_a: str, self_b: str, reason: str) -> str:
    a, b = sorted((self_a, self_b))
    digest = hashlib.sha1(f"{novel_id}|{a}|{b}|{reason}".encode()).hexdigest()[:12]
    return f"{novel_id}:cl:{digest}"


def record_cannot_link(
    store: Store,
    novel_id: str,
    self_a: str,
    self_b: str,
    *,
    reason: str,
    hard: bool = True,
    chapter: float | None = None,
    confidence: float = 1.0,
    evidence: str = "",
    append_event: bool = True,
) -> CannotLinkConstraint | None:
    """Persist a symmetric cannot-link constraint between two distinct Selves."""
    if not self_a or not self_b or self_a == self_b:
        return None
    a, b = sorted((self_a, self_b))
    if hard and store.is_cannot_link(novel_id, a, b, hard_only=True):
        return None
    constraint = CannotLinkConstraint(
        id=_pair_id(novel_id, a, b, reason),
        novel_id=novel_id,
        self_a=a,
        self_b=b,
        reason=reason,
        hard=hard,
        chapter=chapter,
        confidence=confidence,
        evidence=evidence[:200],
    )
    store.add_cannot_link(constraint)
    if append_event:
        ch_num = int(chapter) if chapter is not None else 0
        store.append_event(
            ResolutionEvent(
                id=f"{constraint.id}:ev:{store.next_seq()}",
                novel_id=novel_id,
                seq=store.next_seq(),
                type=EventType.CANNOT_LINK,
                cause_pos=DiscoursePosition(chapter=ch_num),
                target_kind=TargetKind.SELF,
                target_id=a,
                reason=reason,
                confidence=confidence,
                payload={"self_a": a, "self_b": b, "hard": hard, "evidence": evidence[:160]},
            )
        )
    return constraint


def _same_entity_or_concurrent_persona(
    resolver: StateResolver | None,
    self_a: str,
    self_b: str,
    chapter: float,
) -> bool:
    if self_a == self_b:
        return True
    if resolver is None:
        return False
    # If either entity is currently flagged as MERGED into the other, they are already one Self.
    sa = resolver.store.get_self(self_a)
    sb = resolver.store.get_self(self_b)
    if sa and sa.merged_into == self_b:
        return True
    return bool(sb and sb.merged_into == self_a)


def extract_chapter_negatives(
    store: Store,
    novel_id: str,
    chapter_num: float,
    *,
    resolver: StateResolver | None = None,
    mentions: Sequence[Mention] | None = None,
    spans: Sequence[Span] | None = None,
) -> list[CannotLinkConstraint]:
    """Harvest hard cannot-link constraints from simultaneous presence, dialogue, coordination, and offices."""
    res = resolver or StateResolver(store, novel_id)
    ch_mentions = list(mentions if mentions is not None else store.get_mentions(novel_id, chapter_num))
    ch_spans = list(spans if spans is not None else store.get_spans(novel_id, chapter_num))
    ch_obj = store.get_chapter(novel_id, chapter_num)
    block_texts = {b.index: b.text for b in ch_obj.blocks} if ch_obj else {}

    created: list[CannotLinkConstraint] = []

    # 1. Simultaneous distinct PRESENT presence in the same block
    by_block_present: dict[int, list[Mention]] = defaultdict(list)
    by_block_resolved: dict[int, list[Mention]] = defaultdict(list)
    for m in ch_mentions:
        if not m.target_id or m.target_kind is not TargetKind.SELF:
            continue
        by_block_resolved[m.block_index].append(m)
        if m.reference_mode is ReferenceMode.PRESENT:
            by_block_present[m.block_index].append(m)

    for bi, ms in by_block_present.items():
        distinct_ids = sorted({m.target_id for m in ms if m.target_id})
        for i, a in enumerate(distinct_ids):
            for b in distinct_ids[i + 1 :]:
                if _same_entity_or_concurrent_persona(res, a, b, chapter_num):
                    continue
                if cl := record_cannot_link(
                    store,
                    novel_id,
                    a,
                    b,
                    reason="simultaneous_distinct_presence",
                    chapter=chapter_num,
                    evidence=f"block {bi} simultaneous PRESENT mentions",
                ):
                    created.append(cl)

    # 2. Direct speaker -> addressee in dialogue spans
    for sp in ch_spans:
        if sp.span_type is not SpanType.DIALOGUE or not sp.speaker_self_id:
            continue
        speaker_id = sp.speaker_self_id
        for m in by_block_resolved.get(sp.block_index, ()):
            if not m.target_id or m.target_id == speaker_id:
                continue
            m_end = m.end_offset or (m.offset + len(m.text))
            if not (sp.start <= m.offset and m_end <= sp.end):
                continue
            is_addr = False
            if m.evidence_json:
                try:
                    is_addr = bool(json.loads(m.evidence_json).get("is_address"))
                except ValueError:
                    is_addr = False
            if is_addr and (
                cl := record_cannot_link(
                    store,
                    novel_id,
                    speaker_id,
                    m.target_id,
                    reason="dialogue_speaker_addresses_other",
                    chapter=chapter_num,
                    evidence=sp.text[:140],
                )
            ):
                created.append(cl)

    # 3. Explicit "A and B" coordination / contrast within a block
    for bi, ms in by_block_resolved.items():
        btxt = block_texts.get(bi, "")
        if not btxt or len(ms) < 2:
            continue
        ordered = sorted(ms, key=lambda x: x.offset)
        for idx in range(len(ordered) - 1):
            m1, m2 = ordered[idx], ordered[idx + 1]
            if not m1.target_id or not m2.target_id or m1.target_id == m2.target_id:
                continue
            end1 = m1.end_offset or (m1.offset + len(m1.text))
            gap = btxt[end1 : m2.offset]
            if _COORD_GAP_RE.match(gap) and (
                cl := record_cannot_link(
                    store,
                    novel_id,
                    m1.target_id,
                    m2.target_id,
                    reason="explicit_coordination_or_contrast",
                    chapter=chapter_num,
                    evidence=f"{m1.text}{gap}{m2.text}",
                )
            ):
                created.append(cl)

    # 4. Incompatible single-holder office occupancy at overlapping story intervals
    for office in store.list_offices(novel_id):
        if not office.single_holder:
            continue
        occs = store.get_office_holders(novel_id, office.id, timeline_id=MAIN_TIMELINE)
        for i, oa in enumerate(occs):
            for ob in occs[i + 1 :]:
                if oa.holder_self_id == ob.holder_self_id:
                    continue
                a_end = oa.valid_until if oa.valid_until is not None else float("inf")
                b_end = ob.valid_until if ob.valid_until is not None else float("inf")
                if max(oa.valid_from, ob.valid_from) < min(a_end, b_end) and (
                    cl := record_cannot_link(
                        store,
                        novel_id,
                        oa.holder_self_id,
                        ob.holder_self_id,
                        reason="incompatible_single_holder_office",
                        chapter=chapter_num,
                        evidence=f"office {office.name} concurrent holders",
                    )
                ):
                    created.append(cl)

    return created


def has_hard_cannot_link(
    store: Store,
    novel_id: str,
    self_a: str,
    self_b: str,
) -> bool:
    """True when `self_a` and `self_b` have an established hard cannot-link constraint."""
    return store.is_cannot_link(novel_id, self_a, self_b, hard_only=True)


def filter_candidates_by_cannot_link(
    store: Store,
    novel_id: str,
    co_present_self_ids: Sequence[str],
    candidate_ids: Sequence[str],
) -> list[str]:
    """Exclude any candidate hard-blocked by a cannot-link constraint with a co-present entity."""
    if not co_present_self_ids:
        return list(candidate_ids)
    kept: list[str] = []
    for cid in candidate_ids:
        blocked = any(
            cp != cid and store.is_cannot_link(novel_id, cp, cid, hard_only=True)
            for cp in co_present_self_ids
        )
        if not blocked:
            kept.append(cid)
    return kept


def soft_negative_penalty(
    state_a: StateOfResult | None,
    state_b: StateOfResult | None,
) -> tuple[float, list[str]]:
    """Compute bounded [0.0, 0.8] soft negative evidence without creating a hard block."""
    if state_a is None or state_b is None:
        return 0.0, []
    penalty = 0.0
    reasons: list[str] = []

    g_a = state_a.attributes.get("gender", "").strip().lower()
    g_b = state_b.attributes.get("gender", "").strip().lower()
    if g_a and g_b and g_a != g_b and g_a in ("male", "female") and g_b in ("male", "female"):
        penalty += 0.45
        reasons.append(f"gender_clash:{g_a}!={g_b}")

    for key in ("faction", "clan"):
        f_a = state_a.attributes.get(key, "").strip().casefold()
        f_b = state_b.attributes.get(key, "").strip().casefold()
        if f_a and f_b and f_a != f_b:
            penalty += 0.30
            reasons.append(f"{key}_clash:{f_a}!={f_b}")
            break

    return min(0.8, penalty), reasons
