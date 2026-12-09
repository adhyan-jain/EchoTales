"""Standalone mention-detection metrics and False Merge Propagation Rate (FMPR).

Separates mention detection from identity resolution so mention recall loss
(`not_detected`) and false-person rate are measured independently of coreference
linking, and quantifies downstream graph contamination (`FMPR`) caused when one
system `Self` entity absorbs multiple distinct gold identities.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from echotales.core.enums import AliasType, TargetKind
from echotales.core.models import Block, Mention
from echotales.core.store import Store
from echotales.pipeline.eval.gold import GoldMention, GoldSet, MentionCategory, MentionKind

_PERSON_LABELS = frozenset({"", "character", "person"})
_PRONOUN_SURFACES = frozenset(
    {
        "i",
        "me",
        "my",
        "mine",
        "myself",
        "you",
        "your",
        "yours",
        "yourself",
        "he",
        "him",
        "his",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
    }
)
_POSSESSIVE_REL_RE = re.compile(
    r"^(?:my|your|our|his|her|their|[A-Z][\w'-]*'s)\s+\w+",
)
_VOCATIVE_HINT_RE = re.compile(r"^(?:dear|oh|hey|ah|my dear)\s+", re.I)

STANDARD_CATEGORIES = (
    MentionCategory.PROPER.value,
    MentionCategory.TITLE.value,
    MentionCategory.RELATIONAL.value,
    MentionCategory.VOCATIVE.value,
    MentionCategory.PRONOUN.value,
    MentionCategory.NOMINAL.value,
)


@dataclass(frozen=True, slots=True)
class SystemMentionSpan:
    """Normalized system mention span in chapter-level story coordinates."""

    chapter: float
    start: int
    end: int
    surface: str
    entity_label: str = "character"
    cluster_id: str = ""
    alias_type: AliasType | None = None
    is_address: bool = False
    is_person_target: bool = True


@dataclass(slots=True)
class CategoryRecall:
    """Detection counts for one mention category."""

    category: str
    gold: int = 0
    exact_matched: int = 0
    partial_matched: int = 0

    @property
    def exact_recall(self) -> float:
        return self.exact_matched / self.gold if self.gold else 0.0

    @property
    def partial_recall(self) -> float:
        return self.partial_matched / self.gold if self.gold else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "category": self.category,
            "gold": self.gold,
            "exact_matched": self.exact_matched,
            "partial_matched": self.partial_matched,
            "exact_recall": round(self.exact_recall, 4),
            "partial_recall": round(self.partial_recall, 4),
        }


@dataclass(slots=True)
class MentionDetectionReport:
    """Standalone exact and partial mention-detection metrics + category breakdown."""

    gold_entities: int = 0
    system_person_mentions: int = 0
    exact_matches: int = 0
    partial_matches: int = 0
    false_person_on_not_entity: int = 0
    unmatched_system_mentions: int = 0
    by_category: dict[str, CategoryRecall] = field(default_factory=dict)

    @property
    def exact_precision(self) -> float:
        return self.exact_matches / self.system_person_mentions if self.system_person_mentions else 0.0

    @property
    def exact_recall(self) -> float:
        return self.exact_matches / self.gold_entities if self.gold_entities else 0.0

    @property
    def exact_f1(self) -> float:
        p, r = self.exact_precision, self.exact_recall
        return (2 * p * r / (p + r)) if (p + r) else 0.0

    @property
    def partial_precision(self) -> float:
        return self.partial_matches / self.system_person_mentions if self.system_person_mentions else 0.0

    @property
    def partial_recall(self) -> float:
        return self.partial_matches / self.gold_entities if self.gold_entities else 0.0

    @property
    def partial_f1(self) -> float:
        p, r = self.partial_precision, self.partial_recall
        return (2 * p * r / (p + r)) if (p + r) else 0.0

    @property
    def false_person_rate(self) -> float:
        return (
            self.false_person_on_not_entity / self.system_person_mentions
            if self.system_person_mentions
            else 0.0
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "gold_entities": self.gold_entities,
            "system_person_mentions": self.system_person_mentions,
            "exact_matches": self.exact_matches,
            "partial_matches": self.partial_matches,
            "exact_precision": round(self.exact_precision, 4),
            "exact_recall": round(self.exact_recall, 4),
            "exact_f1": round(self.exact_f1, 4),
            "partial_precision": round(self.partial_precision, 4),
            "partial_recall": round(self.partial_recall, 4),
            "partial_f1": round(self.partial_f1, 4),
            "false_person_on_not_entity": self.false_person_on_not_entity,
            "false_person_rate": round(self.false_person_rate, 4),
            "unmatched_system_mentions": self.unmatched_system_mentions,
            "by_category": {k: v.to_dict() for k, v in sorted(self.by_category.items())},
        }


@dataclass(slots=True)
class FMPRReport:
    """Downstream graph contamination caused by false entity merges."""

    false_merge_clusters: int = 0
    merged_gold_identities: int = 0
    wrong_merge_mentions: int = 0
    linked_matched_mentions: int = 0
    corrupted_alias_bindings: int = 0
    corrupted_relations: int = 0
    corrupted_attributes: int = 0
    corrupted_speaker_spans: int = 0
    total_active_downstream_records: int = 0
    corrupted_cluster_ids: list[str] = field(default_factory=list)

    @property
    def corrupted_total(self) -> int:
        return (
            self.corrupted_alias_bindings
            + self.corrupted_relations
            + self.corrupted_attributes
            + self.corrupted_speaker_spans
        )

    @property
    def fmpr(self) -> float:
        return (
            self.corrupted_total / self.total_active_downstream_records
            if self.total_active_downstream_records
            else 0.0
        )

    @property
    def corrupted_per_false_merge(self) -> float:
        return self.corrupted_total / self.false_merge_clusters if self.false_merge_clusters else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "false_merge_clusters": self.false_merge_clusters,
            "merged_gold_identities": self.merged_gold_identities,
            "wrong_merge_mentions": self.wrong_merge_mentions,
            "linked_matched_mentions": self.linked_matched_mentions,
            "corrupted_alias_bindings": self.corrupted_alias_bindings,
            "corrupted_relations": self.corrupted_relations,
            "corrupted_attributes": self.corrupted_attributes,
            "corrupted_speaker_spans": self.corrupted_speaker_spans,
            "corrupted_total": self.corrupted_total,
            "total_active_downstream_records": self.total_active_downstream_records,
            "fmpr": round(self.fmpr, 4),
            "corrupted_per_false_merge": round(self.corrupted_per_false_merge, 4),
            "corrupted_cluster_ids": list(self.corrupted_cluster_ids),
        }


def infer_gold_category(m: GoldMention) -> str:
    """Resolve explicit `mention_category` or infer a clean fallback bucket."""
    if m.mention_category:
        return m.mention_category.strip().lower()
    low = m.surface.strip().casefold()
    if low in _PRONOUN_SURFACES:
        return MentionCategory.PRONOUN.value
    if m.alias_type is AliasType.TRANSFERABLE_TITLE:
        return MentionCategory.TITLE.value
    if m.alias_type is AliasType.RELATIONAL_DEICTIC or _POSSESSIVE_REL_RE.match(m.surface.strip()):
        return MentionCategory.RELATIONAL.value
    if m.alias_type in (AliasType.RIGID_NAME, AliasType.EPITHET, AliasType.PATHWAY_TITLE, AliasType.TAROT_TITLE):
        return MentionCategory.PROPER.value
    if _VOCATIVE_HINT_RE.match(m.surface.strip()):
        return MentionCategory.VOCATIVE.value
    return MentionCategory.NOMINAL.value


def chapter_block_starts(blocks: Sequence[Block]) -> dict[int, int]:
    """Compute chapter story-text start offsets matching `Chapter.story_text` (`\\n\\n` join)."""
    starts: dict[int, int] = {}
    pos = 0
    seen = False
    for b in blocks:
        if not b.block_type.is_story_content:
            continue
        if seen:
            pos += 2
        starts[b.index] = pos
        pos += len(b.text)
        seen = True
    return starts


def mentions_to_system_spans(
    store: Store,
    novel_id: str,
    *,
    chapters: Sequence[float] | None = None,
) -> list[SystemMentionSpan]:
    """Read `Mention` rows from `store` and project them into chapter story offsets."""
    blocks_by_ch: dict[float, dict[int, int]] = {}
    for ch in store.iter_chapters(novel_id):
        if chapters is not None and ch.number not in chapters:
            continue
        blocks_by_ch[ch.number] = chapter_block_starts(ch.blocks)

    out: list[SystemMentionSpan] = []
    target_chs = chapters if chapters is not None else sorted(blocks_by_ch)
    for ch_num in target_chs:
        starts = blocks_by_ch.get(ch_num, {})
        for m in store.get_mentions(novel_id, ch_num):
            base = starts.get(m.block_index, 0)
            st = base + m.offset
            en = st + len(m.text)
            is_person = (m.entity_label or "").casefold() in _PERSON_LABELS and (
                m.target_kind is None or m.target_kind is TargetKind.SELF
            )
            out.append(
                SystemMentionSpan(
                    chapter=m.chapter,
                    start=st,
                    end=en,
                    surface=m.text,
                    entity_label=m.entity_label or "character",
                    cluster_id=m.target_id or "",
                    alias_type=m.alias_type,
                    is_address=bool(getattr(m, "is_address", False)),
                    is_person_target=is_person,
                )
            )
    return out


def _as_spans(
    items: Sequence[Mention | SystemMentionSpan],
    *,
    block_starts_by_chapter: Mapping[float, Mapping[int, int]] | None = None,
) -> list[SystemMentionSpan]:
    out: list[SystemMentionSpan] = []
    for item in items:
        if isinstance(item, SystemMentionSpan):
            out.append(item)
        else:
            starts = block_starts_by_chapter.get(item.chapter, {}) if block_starts_by_chapter else {}
            base = starts.get(item.block_index, 0)
            st = base + item.offset
            is_person = (item.entity_label or "").casefold() in _PERSON_LABELS and (
                item.target_kind is None or item.target_kind is TargetKind.SELF
            )
            out.append(
                SystemMentionSpan(
                    chapter=item.chapter,
                    start=st,
                    end=st + len(item.text),
                    surface=item.text,
                    entity_label=item.entity_label or "character",
                    cluster_id=item.target_id or "",
                    alias_type=item.alias_type,
                    is_address=bool(getattr(item, "is_address", False)),
                    is_person_target=is_person,
                )
            )
    return out


def evaluate_mentions(
    gold: GoldSet,
    system: Sequence[Mention | SystemMentionSpan],
    *,
    persons_only: bool = True,
    block_starts_by_chapter: Mapping[float, Mapping[int, int]] | None = None,
) -> MentionDetectionReport:
    """Evaluate standalone mention detection (exact, partial, per-category recall, false-person rate)."""
    spans = [
        s
        for s in _as_spans(system, block_starts_by_chapter=block_starts_by_chapter)
        if not persons_only or s.is_person_target
    ]
    gold_entities = [
        g
        for g in gold.mentions
        if g.kind.is_entity and (not persons_only or g.kind is MentionKind.CHARACTER)
    ]
    not_entities = [g for g in gold.mentions if not g.kind.is_entity]

    report = MentionDetectionReport(
        gold_entities=len(gold_entities),
        system_person_mentions=len(spans),
        by_category={cat: CategoryRecall(category=cat) for cat in STANDARD_CATEGORIES},
    )

    sys_by_ch: dict[float, list[tuple[int, SystemMentionSpan]]] = defaultdict(list)
    for idx, sp in enumerate(spans):
        sys_by_ch[sp.chapter].append((idx, sp))

    not_ent_by_ch: dict[float, list[tuple[int, int]]] = defaultdict(list)
    for ng in not_entities:
        not_ent_by_ch[ng.chapter].append((ng.offset, ng.offset + len(ng.surface)))

    for sp in spans:
        for lo, hi in not_ent_by_ch.get(sp.chapter, ()):
            if max(sp.start, lo) < min(sp.end, hi):
                report.false_person_on_not_entity += 1
                break

    used: set[int] = set()
    unmatched_gold: list[tuple[GoldMention, str]] = []
    # Pass 1: exact span matches claim system spans exclusively before partial overlaps.
    for g in gold_entities:
        cat = infer_gold_category(g)
        bucket = report.by_category.setdefault(cat, CategoryRecall(category=cat))
        bucket.gold += 1
        g_start, g_end = g.offset, g.offset + len(g.surface)

        exact_hit: int | None = None
        for idx, sp in sys_by_ch.get(g.chapter, ()):
            if idx not in used and sp.start == g_start and sp.end == g_end:
                exact_hit = idx
                break
        if exact_hit is not None:
            used.add(exact_hit)
            report.exact_matches += 1
            report.partial_matches += 1
            bucket.exact_matched += 1
            bucket.partial_matched += 1
        else:
            unmatched_gold.append((g, cat))

    # Pass 2: overlap greedy fallback ordered by highest IoU with remaining system spans.
    for g, cat in unmatched_gold:
        bucket = report.by_category[cat]
        g_start, g_end = g.offset, g.offset + len(g.surface)
        best_idx: int | None = None
        best_iou = 0.0
        for idx, sp in sys_by_ch.get(g.chapter, ()):
            if idx in used:
                continue
            ov = min(sp.end, g_end) - max(sp.start, g_start)
            if ov > 0:
                union = max(sp.end, g_end) - min(sp.start, g_start)
                iou = ov / union if union else 0.0
                if iou > best_iou:
                    best_iou = iou
                    best_idx = idx
        if best_idx is not None:
            used.add(best_idx)
            report.partial_matches += 1
            bucket.partial_matched += 1

    report.unmatched_system_mentions = max(0, len(spans) - len(used))
    return report


def evaluate_fmpr(
    gold: GoldSet,
    system: Sequence[Mention | SystemMentionSpan],
    *,
    store: Store | None = None,
    novel_id: str = "",
    block_starts_by_chapter: Mapping[float, Mapping[int, int]] | None = None,
) -> FMPRReport:
    """Measure false entity merges and the downstream graph records corrupted by them."""
    spans = [s for s in _as_spans(system, block_starts_by_chapter=block_starts_by_chapter) if s.is_person_target]
    gold_by_span: dict[tuple[float, int, int], str] = {}
    gold_by_ch: dict[float, list[tuple[int, int, str]]] = defaultdict(list)
    for g in gold.mentions:
        if g.kind is MentionKind.CHARACTER and g.identity and not g.is_unresolved_gold:
            lo, hi = g.offset, g.offset + len(g.surface)
            gold_by_span[(g.chapter, lo, hi)] = g.identity
            gold_by_ch[g.chapter].append((lo, hi, g.identity))

    cluster_identities: dict[str, list[str]] = defaultdict(list)
    for sp in spans:
        if not sp.cluster_id:
            continue
        gid = gold_by_span.get((sp.chapter, sp.start, sp.end))
        if gid is None:
            for lo, hi, cand_id in gold_by_ch.get(sp.chapter, ()):
                if max(sp.start, lo) < min(sp.end, hi):
                    gid = cand_id
                    break
        if gid:
            cluster_identities[sp.cluster_id].append(gid)

    rep = FMPRReport()
    corrupted_ids: set[str] = set()
    for cid, gids in cluster_identities.items():
        if len(gids) < 2:
            continue
        rep.linked_matched_mentions += len(gids)
        distinct = set(gids)
        if len(distinct) >= 2:
            rep.false_merge_clusters += 1
            rep.merged_gold_identities += len(distinct)
            top_count = max(gids.count(x) for x in distinct)
            rep.wrong_merge_mentions += len(gids) - top_count
            corrupted_ids.add(cid)

    rep.corrupted_cluster_ids = sorted(corrupted_ids)
    if store is None or not novel_id:
        return rep

    conn = store.conn
    total_ab = conn.execute(
        "SELECT COUNT(*) FROM alias_binding WHERE novel_id=? AND retracted_chapter IS NULL",
        (novel_id,),
    ).fetchone()[0]
    total_rel = conn.execute(
        "SELECT COUNT(*) FROM relation WHERE novel_id=? AND retracted_chapter IS NULL",
        (novel_id,),
    ).fetchone()[0]
    total_attr = conn.execute(
        "SELECT COUNT(*) FROM attribute WHERE novel_id=? AND retracted_chapter IS NULL",
        (novel_id,),
    ).fetchone()[0]
    total_span = conn.execute(
        "SELECT COUNT(*) FROM span WHERE novel_id=? AND speaker_self_id IS NOT NULL",
        (novel_id,),
    ).fetchone()[0]
    rep.total_active_downstream_records = int(total_ab + total_rel + total_attr + total_span)

    if corrupted_ids:
        placeholders = ",".join("?" for _ in corrupted_ids)
        params = [novel_id, *corrupted_ids]
        rep.corrupted_alias_bindings = int(
            conn.execute(
                f"SELECT COUNT(*) FROM alias_binding WHERE novel_id=? AND retracted_chapter IS NULL "
                f"AND target_id IN ({placeholders})",
                params,
            ).fetchone()[0]
        )
        rep.corrupted_relations = int(
            conn.execute(
                f"SELECT COUNT(*) FROM relation WHERE novel_id=? AND retracted_chapter IS NULL "
                f"AND (src_self IN ({placeholders}) OR dst_self IN ({placeholders}))",
                [novel_id, *corrupted_ids, *corrupted_ids],
            ).fetchone()[0]
        )
        rep.corrupted_attributes = int(
            conn.execute(
                f"SELECT COUNT(*) FROM attribute WHERE novel_id=? AND retracted_chapter IS NULL "
                f"AND target_id IN ({placeholders})",
                params,
            ).fetchone()[0]
        )
        rep.corrupted_speaker_spans = int(
            conn.execute(
                f"SELECT COUNT(*) FROM span WHERE novel_id=? AND speaker_self_id IN ({placeholders})",
                params,
            ).fetchone()[0]
        )
    return rep
