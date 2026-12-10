"""Repair by dependency when a later chapter overturns an earlier guess (replan Phase J, "Repair by dependency").

The failure this module exists to avoid is the full rebuild: when chapter 190
reveals that two characters are one person, re-running 189 chapters changes
rows that never depended on the old guess and throws away review decisions.
Instead `apply_revelation` walks the dependency index (core/dependency.py),
retracts only the canonical rows whose every justification fell, re-projects
only the rows that have a surviving alternative, and leaves everything else,
including every `epistemic_state` row, untouched: what a character believed at
the time was true of that character, and a revelation does not rewrite it.

Six revelation kinds share one mechanism because each is "a hypothesis that was
promoted is now contradicted"; they differ only in which hypothesis kind they
touch and, for claims and frames, one extra step (see `RevelationKind`).

Promotion gate (the only tuned quantity, documented here and nowhere else): an
alternative is scored by the Laplace-smoothed support ratio (s+1)/(s+c+2) over
its support and contradiction evidence; it is promoted only if that score is at
least PROMOTE_MIN and beats the runner-up by at least PROMOTE_MARGIN. Anything
else is deferred, never guessed, because a wrong re-projection is the harm the
benchmark counts as an incorrect row. The stored hypothesis score is the
tie-break between equal evidence ratios, nothing more.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from echotales.core.dependency import DependencyIndex
from echotales.core.enums import EventType, HypothesisStatus
from echotales.core.models import DiscoursePosition, ResolutionEvent
from echotales.core.representation import Hypothesis, claim_projectable_to_world
from echotales.core.store import Store

#: Largest uncertainty component repaired automatically. Larger means the revelation touches so much that
#: an automatic repair would be a rebuild by another name; it goes to review instead (replan "bounded").
MAX_COMPONENT = 20
PROMOTE_MIN = 0.6
PROMOTE_MARGIN = 0.15
#: Promotion of the wrong guess superseded its siblings (store.promote_hypothesis), so the true alternative is
#: usually SUPERSEDED, not ACTIVE, when the revelation arrives; REJECTED ones were refuted and stay out.
_REVIVABLE = (HypothesisStatus.ACTIVE, HypothesisStatus.SUPERSEDED)


class RevelationKind(StrEnum):
    IDENTITY_REVELATION = "identity_revelation"  # two names were one person
    FALSE_IDENTITY = "false_identity"  # a merge was wrong; they are distinct (or one impersonates)
    TITLE_HOLDER_CHANGED = "title_holder_changed"  # the title belonged to someone else
    CLAIM_CONTRADICTED = "claim_contradicted"  # a historical claim treated as true is refuted
    EVENT_REINTERPRETED = "event_reinterpreted"  # the same event means something else
    FRAME_REASSIGNED = "frame_reassigned"  # a "world" event was a memory, dream, letter...


@dataclass(slots=True)
class Revelation:
    kind: RevelationKind
    at: DiscoursePosition
    evidence_ref: str
    #: Promoted or active hypotheses the new evidence refutes.
    contradicts: list[str] = field(default_factory=list)
    #: Hypotheses the new evidence supports (alternatives), usually already in the table.
    supports: list[str] = field(default_factory=list)
    claim_id: str | None = None
    #: For FRAME_REASSIGNED: the frame type the event actually belongs to.
    target_frame_type: str | None = None


@dataclass(slots=True)
class RepairResult:
    status: str  # "repaired" | "deferred" | "noop"
    reason: str = ""
    component_size: int = 0
    rejected_hypotheses: list[str] = field(default_factory=list)
    retracted_refs: list[str] = field(default_factory=list)
    projected_refs: list[str] = field(default_factory=list)
    deferred_hypotheses: list[str] = field(default_factory=list)
    unhandled_refs: list[str] = field(default_factory=list)
    invalidated_artifacts: int = 0


#: kind -> writer. A writer writes the canonical row through existing store APIs and returns its ref, or None when
#: the alternative has no world projection (a memory-frame event is recorded, not projected).
Writer = Callable[[Hypothesis], "str | None"]


def _laplace(h: Hypothesis) -> float:
    return (len(h.support) + 1) / (len(h.support) + len(h.contradict) + 2)


def _retract_ref(store: Store, ref: str, at: DiscoursePosition) -> bool:
    prefix, _, rest = ref.partition(":")
    if not rest.isdigit():
        return False
    rid = int(rest)
    if prefix == "attr":
        store.retract_attribute(rid, at)
    elif prefix == "rel":
        store.retract_relation(rid, at)
    elif prefix == "alias":
        store.retract_alias(rid, at)
    else:
        return False
    return True


def apply_revelation(
    store: Store,
    novel_id: str,
    event: Revelation,
    *,
    writers: dict[str, Writer],
    retractors: dict[str, Callable[[str], None]] | None = None,
) -> RepairResult:
    idx = DependencyIndex.from_store(store, novel_id)
    live = {h.id: h for h in store.list_hypotheses(novel_id)}
    seeds = [h for h in event.contradicts if h in live]
    if not seeds and not event.claim_id:
        return RepairResult("noop", "no known hypothesis is contradicted")

    desc = idx.descendants(seeds)
    rejected = set(desc.hypotheses) | set(seeds)
    # Alternatives per (kind, subject): siblings that are not rejected plus the ones the evidence names.
    keys = {(live[h].kind, live[h].subject_id) for h in rejected}
    alternatives = {
        h.id
        for h in live.values()
        if (h.kind, h.subject_id) in keys and h.id not in rejected and h.status in _REVIVABLE
    } | {s for s in event.supports if s in live and s not in rejected}
    component = rejected | set(desc.canonical_refs) | alternatives
    if len(component) > MAX_COMPONENT:
        return RepairResult("deferred", f"component {len(component)} > {MAX_COMPONENT}", component_size=len(component),
                            deferred_hypotheses=sorted(rejected))

    res = RepairResult("repaired", component_size=len(component))
    with store.transaction():
        # 1. Record evidence on both sides, then reject.
        for hid in seeds:
            h = live[hid]
            store.revise_hypothesis(hid, score=_laplace(h.model_copy(update={"contradict": [*h.contradict, event.evidence_ref]})),
                                    at=event.at, contradict=[*h.contradict, event.evidence_ref])
        for hid in event.supports:
            if hid in live:
                h = live[hid]
                sup = [*h.support, event.evidence_ref]
                store.revise_hypothesis(hid, score=_laplace(h.model_copy(update={"support": sup})), at=event.at, support=sup)
        for hid in sorted(rejected):
            store.set_hypothesis_status(hid, HypothesisStatus.REJECTED, event.at)
        res.rejected_hypotheses = sorted(rejected)
        if event.claim_id:
            store.refute_claim(event.claim_id, event.at, event.evidence_ref)

        # 2. Retract only rows whose every justification is rejected.
        for ref in sorted(desc.canonical_refs):
            if not idx.supporters_of(ref) <= rejected:
                continue
            custom = (retractors or {}).get(ref.partition(":")[0])
            if custom is not None:
                custom(ref)
            elif not _retract_ref(store, ref, event.at):
                res.unhandled_refs.append(ref)
                continue
            res.retracted_refs.append(ref)
            _log(store, EventType.RETRACT, event, {"canonical_ref": ref})

        # 3. Re-project, per (kind, subject) group, only where a surviving alternative passes the gate. A candidate
        # whose own dependency (a cause hypothesis) is not PROMOTED is not eligible: re-projecting a dependent of a
        # deferred cause is the error the benchmark's tied-evidence worlds caught.
        pending = sorted(keys)
        progress = True
        while pending and progress:
            progress = False
            for key in list(pending):
                kind = key[0]
                cands = [store.get_hypothesis(a) for a in sorted(alternatives)]
                cands = [c for c in cands if c and (c.kind, c.subject_id) == key and c.status in _REVIVABLE]
                eligible = [c for c in cands if _deps_promoted(store, c)]
                if cands and not eligible and any(_dep_pending(store, c, rejected) for c in cands):
                    continue  # its cause is still being decided in another group
                pending.remove(key)
                progress = True
                eligible.sort(key=lambda c: (_laplace(c), c.score), reverse=True)
                if not eligible:
                    res.deferred_hypotheses.extend(h for h in rejected if (live[h].kind, live[h].subject_id) == key)
                    continue
                best = eligible[0]
                runner = _laplace(eligible[1]) if len(eligible) > 1 else 0.0
                if _laplace(best) < PROMOTE_MIN or _laplace(best) - runner < PROMOTE_MARGIN:
                    res.deferred_hypotheses.append(best.id)
                    continue
                if event.kind is RevelationKind.FRAME_REASSIGNED and not _world_projectable(event):
                    store.set_hypothesis_status(best.id, HypothesisStatus.PROMOTED, event.at)  # frame recorded, nothing projected
                    continue
                store.set_hypothesis_status(best.id, HypothesisStatus.ACTIVE, event.at)
                writer = writers.get(kind)
                if writer is None:
                    res.deferred_hypotheses.append(best.id)
                    continue
                ref = store.promote_hypothesis(best.id, lambda h, w=writer: w(h) or f"frame:{h.id}", event.at)
                if not ref.startswith("frame:"):
                    res.projected_refs.append(ref)
                    _log(store, EventType.REBIND, event, {"canonical_ref": ref, "hypothesis": best.id})
        res.deferred_hypotheses.extend(f"{k[0]}:{k[1]}" for k in pending)

        # 4. Invalidate only caches that read a changed fact.
        changed = [*res.retracted_refs, *res.projected_refs, *(live[h].subject_id for h in rejected)]
        if event.claim_id:
            changed.append(event.claim_id)
        res.invalidated_artifacts = store.invalidate_by_facts(changed)
    return res


def _deps_promoted(store: Store, h: Hypothesis) -> bool:
    for d in h.dependency:
        dh = store.get_hypothesis(d)
        if dh is not None and dh.status is not HypothesisStatus.PROMOTED:
            return False
    return True


def _dep_pending(store: Store, h: Hypothesis, rejected: set[str]) -> bool:
    """True when a dependency is an unpromoted hypothesis that is itself waiting on this revelation's repair."""
    for d in h.dependency:
        dh = store.get_hypothesis(d)
        if dh is not None and dh.status in _REVIVABLE:
            return True
    return False


def _world_projectable(event: Revelation) -> bool:
    from echotales.core.enums import Modality

    return event.target_frame_type is None or claim_projectable_to_world(Modality.ASSERTED, event.target_frame_type)


def _log(store: Store, etype: EventType, event: Revelation, payload: dict[str, object]) -> None:
    seq = store.next_seq()
    store.append_event(
        ResolutionEvent(
            id=f"revelation:{seq}",
            seq=seq,
            type=etype,
            payload={"revelation": event.kind.value, "evidence": event.evidence_ref, **payload},
            cause_pos=event.at,
        )
    )


__all__ = ["MAX_COMPONENT", "PROMOTE_MARGIN", "PROMOTE_MIN", "RepairResult", "Revelation", "RevelationKind", "apply_revelation"]
