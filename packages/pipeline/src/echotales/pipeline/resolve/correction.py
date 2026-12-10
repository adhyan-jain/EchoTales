"""Reversible name-cluster correction: move one surface form from one Self to another.

Why (P&P dev): a shared surname ("Miss Bennet" = Jane or Elizabeth) was absorbed into the wrong
Self, and every later pronoun that used that mention as its antecedent inherited the error. The
existing truth-maintenance cascade (`contradiction.retract_with_truth_maintenance`) clears the
mentions but leaves them unresolved and leaves discourse links built on them standing.

This module reassigns instead of clearing, at mention level (no union-find, no cluster rebuild):
  1. retract the alias binding + dependent attributes/relations, add a cannot_link (existing cascade);
  2. relink only the mentions of that surface bound to the old Self, from `at.chapter` on, to the
     new Self (method DEFERRED_RERESOLVED, prior target kept in the event payload);
  3. recompute PRONOUN_DISCOURSE links only in chapters where a reassignment happened.
Unrelated mentions, attributes, relations and other chapters are untouched.
"""

from __future__ import annotations

from dataclasses import dataclass

from echotales.core.enums import EventType, ResolutionMethod, TargetKind
from echotales.core.models import DiscoursePosition, ResolutionEvent
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import (
    DiscourseConfig,
    link_pronouns_discourse,
    retract_discourse_links,
)
from echotales.pipeline.ingest.normalize import comparison_key
from echotales.pipeline.resolve.contradiction import (
    TruthMaintenanceReport,
    retract_with_truth_maintenance,
)


@dataclass(slots=True)
class CorrectionReport:
    truth: TruthMaintenanceReport
    reassigned: int = 0
    chapters: tuple[float, ...] = ()
    discourse_retracted: int = 0
    discourse_relinked: int = 0


def reassign_surface(
    store: Store,
    novel_id: str,
    surface: str,
    from_id: str,
    to_id: str,
    at: DiscoursePosition,
    *,
    discourse_config: DiscourseConfig | None = None,
    reason: str = "name_cluster_correction",
) -> CorrectionReport:
    key = comparison_key(surface) or surface.casefold()
    moved = [
        m
        for m in store.get_mentions(novel_id)
        if m.target_id == from_id
        and m.target_kind == TargetKind.SELF
        and m.chapter >= at.chapter
        and (comparison_key(m.text) == key or m.text.casefold() == surface.casefold())
    ]
    truth = retract_with_truth_maintenance(
        store, novel_id, from_id, surface, at, other_target_id=to_id, reason=reason
    )
    # The cascade cleared these mentions; below-`at` mentions keep their history untouched.
    group = {m.id: m.local_group_id for m in moved}
    store.conn.executemany(
        "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, method=? WHERE id=?",
        [
            (
                TargetKind.SELF.value,
                to_id,
                group[m.id] or m.id,
                ResolutionMethod.DEFERRED_RERESOLVED.value,
                m.id,
            )
            for m in moved
        ],
    )
    chapters = tuple(sorted({float(m.chapter) for m in moved}))
    seq = store.next_seq()
    store.append_event(
        ResolutionEvent(
            id=f"{novel_id}:{to_id}:reassign:{seq}",
            seq=seq,
            type=EventType.RETRACT,
            payload={
                "action": "reassign_surface",
                "surface": surface,
                "from": from_id,
                "to": to_id,
                "mention_ids": [m.id for m in moved],
                "reason": reason,
            },
            cause_pos=at,
        )
    )
    rep = CorrectionReport(truth=truth, reassigned=len(moved), chapters=chapters)
    if chapters:
        rep.discourse_retracted = retract_discourse_links(store, novel_id, chapters=list(chapters))
        relink = link_pronouns_discourse(
            store, novel_id, chapters=list(chapters), config=discourse_config
        )
        rep.discourse_relinked = relink.linked
    store.conn.commit()
    return rep
