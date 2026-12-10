"""Chain-nominal attachment: nominal / description mentions inside a coref chain already mapped to an EGIS Self.

Why (measured, replan ITER2_PLAN WP5 diagnostic): after the hybrid pronoun links and the WP5 provisional chains,
3,194 gold person mentions on P&P dev still sat in proposal chains whose *name* mentions EGIS had already linked to a
Self. Pronouns are the hybrid's job and chains with no Self are WP5's; the nominals and descriptions of a Self-mapped
chain ("the old man", "her aunt") were attached by nothing.

Mechanism. For each proposal source (f-coref, BookNLP, ...) and each cluster: the Self-linked *name* mentions inside it
vote; a cluster is used only when exactly one Self is voted (a split cluster is skipped, like the pronoun path:
an external merge error must not propagate). Every non-pronoun span of the cluster that no Self-linked mention covers
becomes an attachment candidate to that Self. The same (span, Self) proposed by several sources is one candidate whose
`sources` lists them, so a caller can demand agreement (`min_sources`).

Checker (a candidate with any violation is recorded REJECTED and never written): the nominal's own honorific/gender
against the Self's, pronoun gender inside the cluster against the Self's, an impersonal pronoun in the cluster,
a span covering a non-person mention, a span longer than `MAX_WORDS` words (f-coref also chains relative clauses and
whole phrases), and a (span, Self) pair whose sources name two different Selves for the same span.

Writes through `Store.promote_hypothesis` with `ResolutionMethod.PROPOSAL_CHAIN`, evidence `rule=chain_attach` and
`chain_self` = the existing Self, so `provisional_chains.retract_provisional_chains` undoes everything (created
mentions deleted, reused ones unresolved, the existing Self untouched). Never creates a Self, never touches
alias_binding (non-negotiables 1, 4, 9). Off by default: `Settings.chain_nominal_attach`.
"""

from __future__ import annotations

import collections
import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from echotales.core.enums import (
    AliasType,
    HypothesisStatus,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import DiscoursePosition, Mention
from echotales.core.representation import Hypothesis
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import _gender_of_surface
from echotales.pipeline.anaphora.fcoref_evidence import _story_block_layout
from echotales.pipeline.anaphora.proposal_checker import (
    PRONOUNS,
    Cluster,
    _Chapter,
    _gender_of_pronoun,
    _overlaps,
    _upsert,
)
from echotales.pipeline.anaphora.provisional_chains import (
    _PERSON_LABELS,
    IMPERSONAL,
    PERSON_PRONOUNS,
)

KIND = "MENTION_ENTITY"
MAX_WORDS = 6


@dataclass(slots=True)
class Attachment:
    chapter: float
    span: tuple[int, int]
    text: str
    mention_id: str | None  # an existing unresolved mention the span covers, None -> a mention is created
    self_id: str
    sources: list[str] = field(default_factory=list)  # distinct source names that proposed this (span, Self)
    violations: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{int(self.chapter) if float(self.chapter).is_integer() else self.chapter}:{self.span[0]}:{self.span[1]}"


@dataclass(slots=True)
class AttachReport:
    clusters: int = 0
    used_clusters: int = 0
    skipped_split: int = 0
    candidates: int = 0
    rejected: int = 0
    violations: dict[str, int] = field(default_factory=dict)
    promoted: int = 0
    mentions_created: int = 0
    mentions_linked: int = 0


def build_attachments(
    store: Store,
    novel_id: str,
    sources: dict[str, dict[float, Sequence[Cluster]]],
    *,
    chapters: Sequence[float] | None = None,
) -> tuple[list[Attachment], AttachReport]:
    """Checked attachment candidates from every source's Self-mapped clusters (`violations` filled, never dropped)."""
    if chapters is None:
        chapters = [float(r["number"]) for r in store.conn.execute("SELECT number FROM chapter WHERE novel_id=? ORDER BY number", (novel_id,))]
    out: list[Attachment] = []
    rep = AttachReport()
    for c in chapters:
        obj = store.get_chapter(novel_id, c)
        if obj is None:
            continue
        text, _ranges = _story_block_layout(obj.blocks)
        ch = _Chapter(store, novel_id, float(c))
        by_key: dict[tuple[tuple[int, int], str], Attachment] = {}
        for name, per_ch in sources.items():
            for cl in per_ch.get(float(c), ()):
                rep.clusters += 1
                votes = {t for span in cl for a, b, t, _m in ch.names if _overlaps(span, (a, b))}
                if not votes:
                    continue
                if len(votes) > 1:
                    rep.skipped_split += 1
                    continue
                rep.used_clusters += 1
                (sid,) = votes
                cluster_viol = _cluster_violations(ch, text, cl, sid)
                for span in cl:
                    low = text[span[0]:span[1]].casefold().strip()
                    if low in PRONOUNS or low in PERSON_PRONOUNS or low in IMPERSONAL:
                        continue
                    if any(_overlaps(span, (a, b)) for a, b, _t, _m in ch.names):
                        continue
                    hit = _mention_at(ch, span)
                    if hit is not None and hit.target_id:
                        continue
                    key = (span, sid)
                    att = by_key.get(key)
                    if att is None:
                        att = Attachment(float(c), span, text[span[0]:span[1]], hit.id if hit else None, sid,
                                         violations=_span_violations(ch, text, span, sid, hit) + cluster_viol)
                        by_key[key] = att
                    if name not in att.sources:
                        att.sources.append(name)
        # the same span claimed for two different Selves is a source conflict: reject every claimant
        claimed: dict[tuple[int, int], set[str]] = collections.defaultdict(set)
        for (span, sid) in by_key:
            claimed[span].add(sid)
        for (span, _sid), att in by_key.items():
            if len(claimed[span]) > 1:
                att.violations.append("source_conflict")
            rep.candidates += 1
            if att.violations:
                rep.rejected += 1
                for v in att.violations:
                    rep.violations[v] = rep.violations.get(v, 0) + 1
            out.append(att)
    return out, rep


def _mention_at(ch: _Chapter, span: tuple[int, int]) -> Mention | None:
    for m in ch.mentions:
        a = ch.pos(m)
        if a >= span[1]:
            continue
        if _overlaps(span, (a, a + len(m.text))):
            return m
    return None


def _cluster_violations(ch: _Chapter, text: str, cl: Cluster, sid: str) -> list[str]:
    genders = {g for span in cl if (g := _gender_of_pronoun(text[span[0]:span[1]].casefold().strip()))}
    sg = ch.gender.get(sid)
    if sg:
        genders.add(sg)
    v = []
    if len(genders) > 1:
        v.append("chain_gender")
    if any(text[a:b].casefold().strip() in IMPERSONAL for a, b in cl):
        v.append("impersonal_pronoun")
    return v


def _span_violations(ch: _Chapter, text: str, span: tuple[int, int], sid: str, hit: Mention | None) -> list[str]:
    s = text[span[0]:span[1]]
    v = []
    g, sg = _gender_of_surface(s), ch.gender.get(sid)
    if g and sg and g != sg:
        v.append("gender")
    if len(s.split()) > MAX_WORDS:
        v.append("too_long")
    if hit is not None and hit.entity_label not in _PERSON_LABELS:
        v.append("non_person_mention")
    return v


def apply_attachments(store: Store, novel_id: str, atts: Sequence[Attachment], *, min_sources: int = 1) -> AttachReport:
    """Record every candidate; write the unrejected ones backed by >= `min_sources` distinct sources."""
    rep = AttachReport(candidates=len(atts))
    layouts: dict[float, tuple[dict[int, int], list[tuple[int, int, int]], list]] = {}
    for att in atts:
        at = DiscoursePosition(chapter=int(att.chapter), offset=att.span[0])
        hid = f"hyp:attach:{att.key}:{att.self_id}"
        support = [f"{s}:attach:{att.key}" for s in att.sources]
        if att.violations:
            rep.rejected += 1
            for x in att.violations:
                rep.violations[x] = rep.violations.get(x, 0) + 1
            _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=f"attach:{att.key}", candidate_id=att.self_id, score=0.0,
                                      status=HypothesisStatus.REJECTED, support=support, contradict=att.violations, created_pos=at))
            continue
        score = float(len(att.sources))
        _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=f"attach:{att.key}", candidate_id=att.self_id, score=score,
                                  support=support, created_pos=at))
        if len(att.sources) < min_sources:
            continue
        if att.chapter not in layouts:
            obj = store.get_chapter(novel_id, att.chapter)
            _t, ranges = _story_block_layout(obj.blocks) if obj else ("", [])
            layouts[att.chapter] = ({bi: s for s, _e, bi in ranges}, ranges, store.get_segments(novel_id, att.chapter))

        def writer(h: Hypothesis, att=att, hid=hid) -> str:
            made = _write(store, novel_id, att, h.id, layouts[att.chapter])
            rep.mentions_created += made
            rep.mentions_linked += 1 - made
            return att.self_id

        store.promote_hypothesis(hid, writer, at)
        rep.promoted += 1
    store.conn.commit()
    return rep


def _write(store: Store, novel_id: str, att: Attachment, hid: str, layout: tuple) -> int:
    block_start, ranges, segments = layout
    ev = json.dumps({"rule": "chain_attach", "chain_self": att.self_id, "sources": att.sources, "hypothesis": hid}, sort_keys=True)
    conf = round(min(1.0, 0.5 * len(att.sources)), 2)
    if att.mention_id is not None:
        store.conn.execute(
            "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, confidence=?, method=?, evidence_json=? WHERE id=?",
            (TargetKind.SELF.value, att.self_id, att.self_id, conf, ResolutionMethod.PROPOSAL_CHAIN.value, ev, att.mention_id),
        )
        return 0
    a, b = att.span
    bi = next((bi for s, e, bi in ranges if s <= a and b <= e), None)
    if bi is None:
        return 0  # spans a block break
    seg = next((s.id for s in segments if s.offset_from <= bi <= s.offset_to), segments[0].id if segments else "")
    store.add_mentions([Mention(
        id=f"attach:{novel_id}:{att.key}", novel_id=novel_id, segment_id=seg, chapter=att.chapter, offset=a - block_start[bi], text=att.text,
        alias_type=AliasType.GENERIC_DESCRIPTOR, span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
        target_kind=TargetKind.SELF, target_id=att.self_id, local_group_id=att.self_id, confidence=conf, method=ResolutionMethod.PROPOSAL_CHAIN,
        block_index=bi, entity_label="character", end_offset=a - block_start[bi] + len(att.text), detector="proposal_chain", evidence_json=ev,
    )])
    return 1
