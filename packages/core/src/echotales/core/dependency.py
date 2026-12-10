"""Dependency index over hypotheses and the canonical rows they justified (replan Phase J, "Repair by dependency").

A later revelation must find exactly the rows that rested on a corrected guess
and nothing else; a full rebuild is the baseline this index replaces. The
graph is built from two existing tables, so nothing new is stored:

  evidence ref --support--> hypothesis --dependency--> hypothesis
  hypothesis --projection_support--> canonical ref

Edges point from cause to dependent. `hypothesis.dependency_json` lists the
hypotheses a hypothesis was derived from (so the listed id is the cause).
Cycles are legal in stored data (two merges can cite each other) and must not
hang a repair, so traversal keeps a visited set.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field

from echotales.core.representation import Hypothesis


@dataclass(frozen=True, slots=True)
class Descendants:
    """Everything downstream of a seed set, split by node type, seeds excluded unless they are also reached."""

    hypotheses: frozenset[str] = frozenset()
    canonical_refs: frozenset[str] = frozenset()
    evidence_refs: frozenset[str] = frozenset()
    nodes: frozenset[str] = field(default_factory=frozenset)


class DependencyIndex:
    def __init__(self, hypotheses: Iterable[Hypothesis], projection: Iterable[tuple[str, str, str]]) -> None:
        """`projection` rows are (canonical_ref, hypothesis_id, evidence_ref), as stored in projection_support."""
        self._out: dict[str, set[str]] = defaultdict(set)
        self._hyp_ids: set[str] = set()
        self._canonical: set[str] = set()
        for h in hypotheses:
            self._hyp_ids.add(h.id)
            for ev in h.support:
                self._out[ev].add(h.id)
            for dep in h.dependency:
                self._out[dep].add(h.id)
        for canonical_ref, hyp_id, evidence_ref in projection:
            self._canonical.add(canonical_ref)
            self._out[hyp_id].add(canonical_ref)
            if evidence_ref:
                self._out[evidence_ref].add(canonical_ref)

    @classmethod
    def from_store(cls, store: object, novel_id: str) -> DependencyIndex:
        hyps = store.list_hypotheses(novel_id)  # type: ignore[attr-defined]
        ids = {h.id for h in hyps}
        rows = store.conn.execute(  # type: ignore[attr-defined]
            "SELECT canonical_ref, hypothesis_id, evidence_ref FROM projection_support"
        ).fetchall()
        return cls(hyps, [(r["canonical_ref"], r["hypothesis_id"], r["evidence_ref"]) for r in rows if r["hypothesis_id"] in ids])

    def descendants(self, seeds: Iterable[str]) -> Descendants:
        """Breadth-first closure over dependents; cycle-safe, deterministic order irrelevant (sets)."""
        seeds = list(seeds)
        seen: set[str] = set(seeds)
        queue: deque[str] = deque(seeds)
        reached: set[str] = set()
        while queue:
            node = queue.popleft()
            for nxt in self._out.get(node, ()):
                reached.add(nxt)
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        hyps = frozenset(n for n in reached | set(seeds) if n in self._hyp_ids)
        canon = frozenset(n for n in reached if n in self._canonical)
        evid = frozenset(n for n in reached if n not in self._hyp_ids and n not in self._canonical)
        return Descendants(hyps, canon, evid, frozenset(reached))

    def supporters_of(self, canonical_ref: str) -> frozenset[str]:
        """Hypotheses that directly justify a canonical row (reverse of the projection edge)."""
        return frozenset(h for h in self._hyp_ids if canonical_ref in self._out.get(h, ()))


__all__ = ["DependencyIndex", "Descendants"]
