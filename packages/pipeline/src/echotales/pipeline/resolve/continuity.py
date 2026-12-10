"""Continuity proposer (replan Phase E, "Identity is a graph of continuities", R002/R005/R065).

Writes `continuity_edge` rows with status PROPOSED and nothing else. It never merges two entities, never retargets a
mention and never creates an alias binding: a transmigrated consciousness, an impersonator and a pseudonym each say
how two entities *relate* without saying they are one, and collapsing them into an equality is the error the edge
table exists to prevent (the existing `resolve/transmigration.py` merge is the opposite, stronger claim; this module
is its proposal-only counterpart). A reviewer or a later gate promotes an edge to ACTIVE.

Sources, all generic:
  * transmigration cues in narration (consciousness in another body, "woke up in the body of N", memories of a previous
    life) -> CONTINUITY_OF_SELF from the original self to the body-self, with the same two-independent-evidence
    threshold `transmigration.py` uses for its merge;
  * possession / impersonation / pseudonym constructions naming two resolved entities -> POSSESSES_BODY,
    IMPERSONATES, ASSUMES_DESIGNATION;
  * `detect_reveals.find_reveals`: an unnamed placeholder identified as a known character -> CONTINUITY_OF_SELF
    (placeholder -> revealed);
  * persona events/bindings: a self bound to a second distinct persona -> OCCUPIES_PERSONA.
Evidence strings hold counts and positions only, never passage text.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from echotales.core.enums import (
    AliasType,
    ContinuityKind,
    EdgeStatus,
    EventType,
    TargetKind,
)
from echotales.core.models import DiscoursePosition
from echotales.core.representation import ContinuityEdge
from echotales.core.store import Store
from echotales.pipeline.resolve.detect_reveals import find_reveals
from echotales.pipeline.resolve.transmigration import (
    _BODY,
    _CUE,
    MIN_BODY_BLOCKS,
    MIN_CUE_BLOCKS,
    _longest_name,
    _names,
    _variants,
)

_NAME = r"[A-Z][\w’'-]+(?:\s+[A-Z][\w’'-]+){0,2}"
_WOKE_IN_BODY = re.compile(
    rf"(?P<a>{_NAME})\s+(?:woke|awoke|awakened|came to|opened (?:his|her|their) eyes|found (?:himself|herself|themselves)|"
    rf"discovered (?:himself|herself|themselves))\b[^.!?]{{0,60}}\b(?:in|inside) the body of (?P<b>{_NAME})"
)
_POSSESS = re.compile(
    rf"(?P<a>{_NAME})\s+(?:possessed|had possessed|took over|had taken over|seized control of)\s+(?:the body of\s+)?(?P<b>{_NAME})"
)
_IMPERSONATE = re.compile(
    rf"(?P<a>{_NAME})\s+(?:impersonated|was impersonating|posed as|was posing as|pretended to be|was pretending to be|"
    rf"disguised (?:himself|herself|themselves) as|passed (?:himself|herself|themselves) off as)\s+(?P<b>{_NAME})"
)
_PSEUDONYM = re.compile(
    rf"(?P<a>{_NAME}),?\s+(?:who\s+)?(?:called (?:himself|herself|themselves)|went by the (?:name|alias)|"
    rf"took the (?:name|alias)|wrote under the name|had assumed the name)\s+(?P<b>{_NAME})"
)
_PAIR_CUES: tuple[tuple[re.Pattern[str], ContinuityKind, float], ...] = (
    (_WOKE_IN_BODY, ContinuityKind.CONTINUITY_OF_SELF, 0.7),
    (_POSSESS, ContinuityKind.POSSESSES_BODY, 0.6),
    (_IMPERSONATE, ContinuityKind.IMPERSONATES, 0.65),
    (_PSEUDONYM, ContinuityKind.ASSUMES_DESIGNATION, 0.65),
)


@dataclass(slots=True)
class ContinuityReport:
    novel_id: str
    proposed: int = 0
    skipped_existing: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    edges: list[tuple[str, str, str, str]] = field(default_factory=list)  # (kind, src_id, dst_id, source)


def _emit(store: Store, rep: ContinuityReport, novel_id: str, kind: ContinuityKind, src: str, dst: str, chapter: float, conf: float, evidence: str, source: str, *, dst_kind: TargetKind = TargetKind.SELF) -> None:
    if src == dst:
        return
    if store.list_continuity_edges(novel_id, kind=kind, src_id=src, dst_id=dst):
        rep.skipped_existing += 1
        return
    store.add_continuity_edge(
        novel_id,
        ContinuityEdge(
            kind=kind,
            src_id=src,
            dst_id=dst,
            dst_kind=dst_kind,
            learned_at_pos=DiscoursePosition(chapter=int(chapter)),
            evidence=evidence,
            status=EdgeStatus.PROPOSED,
            confidence=round(conf, 2),
        ),
    )
    rep.proposed += 1
    rep.by_kind[kind.value] = rep.by_kind.get(kind.value, 0) + 1
    rep.edges.append((kind.value, src, dst, source))


def propose_continuity(novel_id: str, store: Store, *, max_chapter: float | None = None) -> ContinuityReport:
    rep = ContinuityReport(novel_id=novel_id)
    names, labels = _names(store, novel_id)
    if names:
        _from_text(store, rep, novel_id, names, labels, max_chapter)
        _from_reveals(store, rep, novel_id, max_chapter)
    _from_personas(store, rep, novel_id)
    store.conn.commit()
    return rep


def _from_text(store: Store, rep: ContinuityReport, novel_id: str, names: dict[str, str], labels: dict[str, str], max_chapter: float | None) -> None:
    patterns = {sid: (lab, re.compile(rf"\b{re.escape(lab)}\b")) for sid, lab in labels.items() if len(lab) > 2}
    cue_blocks: Counter[str] = Counter()
    body: dict[str, Counter[str]] = defaultdict(Counter)
    first_cue: dict[str, float] = {}
    for chapter in store.chapter_numbers(novel_id):
        if max_chapter is not None and chapter > max_chapter:
            continue
        ch = store.get_chapter(novel_id, chapter)
        if ch is None:
            continue
        for block in ch.blocks:
            if not block.block_type.is_story_content:
                continue
            text = block.text
            for pat, kind, conf in _PAIR_CUES:
                for m in pat.finditer(text):
                    a, b = _longest_name(m.group("a"), names), _longest_name(m.group("b"), names)
                    if a and b:
                        _emit(store, rep, novel_id, kind, a, b, chapter, conf, f"cue ch{chapter:g} blk{block.index}", "pair_cue")
            present = [sid for sid, (lab, pat) in patterns.items() if lab in text and pat.search(text)]
            if not present:
                continue
            if _CUE.search(text):
                for sid in present:
                    cue_blocks[sid] += 1
                    first_cue.setdefault(sid, chapter)
            for m in _BODY.finditer(text):
                other = _longest_name(m.group("poss") or m.group("died") or m.group("death"), names)
                if other is None:
                    continue
                for sid in present:
                    if sid != other:
                        body[sid][other] += 1
    for sid, cues in cue_blocks.items():
        if cues < MIN_CUE_BLOCKS:
            continue
        for other, n in body[sid].items():
            if n < MIN_BODY_BLOCKS or other not in labels:
                continue
            conf = min(0.85, 0.5 + 0.03 * (cues + n))
            ev = f"transmigration cue_blocks={cues} body_blocks={n}"
            # `other` and its name variants ("Klein Moretti" / "Klein") are separate entities until the resolver
            # merges them; each gets its own PROPOSED edge, none of them an equality.
            for dst in [other, *_variants(labels, other, exclude=sid)]:
                _emit(store, rep, novel_id, ContinuityKind.CONTINUITY_OF_SELF, sid, dst, first_cue.get(sid, 1.0), conf, ev, "transmigration_aggregate")


def _from_reveals(store: Store, rep: ContinuityReport, novel_id: str, max_chapter: float | None) -> None:
    mentions = store.get_mentions(novel_id)
    by_block: dict[tuple[float, int], list] = defaultdict(list)
    for m in mentions:
        if m.target_id and m.target_kind == TargetKind.SELF:
            by_block[(m.chapter, m.block_index)].append(m)
    for r in find_reveals(store, novel_id):
        if max_chapter is not None and r.chapter > max_chapter:
            continue
        window = [m for b in range(max(0, r.block_index - 4), r.block_index + 1) for m in by_block.get((r.chapter, b), []) if m.target_id != r.target_id]
        counts = Counter(m.target_id for m in window)
        if not counts:
            continue
        ranked = counts.most_common(2)
        top, n = ranked[0]
        if n < 2 or (len(ranked) > 1 and ranked[1][1] * 2 > n):
            continue  # no dominant placeholder: stay silent rather than guess
        if all(m.alias_type is AliasType.RIGID_NAME for m in window if m.target_id == top):
            continue  # a named character being "revealed" as someone else is a different claim from an unknown identified
        _emit(store, rep, novel_id, ContinuityKind.CONTINUITY_OF_SELF, str(top), r.target_id, r.chapter, 0.55, f"reveal ch{r.chapter:g} blk{r.block_index}", "reveal")


def _from_personas(store: Store, rep: ContinuityReport, novel_id: str) -> None:
    """A self that comes to occupy a second distinct persona (a body epoch) is a proposal, never a merge."""
    personas: dict[str, list[tuple[float, str]]] = defaultdict(list)
    ids = {s.id for s in store.all_selves(novel_id)}
    for b in store.get_self_persona_bindings():
        if b.self_id in ids:
            personas[b.self_id].append((float(b.learned_at_pos.chapter), b.persona_id))
    for ev in store.iter_events():
        if ev.type is EventType.PERSONA_BIND and ev.payload.get("self_id") in ids and ev.payload.get("persona_id"):
            personas[str(ev.payload["self_id"])].append((float(ev.cause_pos.chapter), str(ev.payload["persona_id"])))
    for sid, items in personas.items():
        distinct: dict[str, float] = {}
        for ch, pid in sorted(items):
            distinct.setdefault(pid, ch)
        if len(distinct) < 2:
            continue
        for pid, ch in list(distinct.items())[1:]:
            _emit(store, rep, novel_id, ContinuityKind.OCCUPIES_PERSONA, sid, pid, ch, 0.5, f"persona binding ch{ch:g}", "persona", dst_kind=TargetKind.PERSONA)


def run_post_resolve(novel_id: str, store: Store) -> None:
    """The settings-gated hook the pipeline calls right after resolve; a no-op while both settings are False."""
    from echotales.pipeline.config import get_settings

    settings = get_settings()
    if settings.designation_typing:
        from echotales.pipeline.resolve.designations import fill_designation_types

        fill_designation_types(store, novel_id)
    if settings.continuity_proposals:
        propose_continuity(novel_id, store)


__all__ = ["ContinuityReport", "propose_continuity", "run_post_resolve"]
