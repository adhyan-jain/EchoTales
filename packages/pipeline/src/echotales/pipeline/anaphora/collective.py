"""Phase H (WP13): bounded collective inference over pronoun-to-Self proposals.

`proposal_checker.apply_proposals` decides each pronoun alone (argmax over its checked candidates, promoted at
`p >= min_p`). Here the uncertain mentions that interact are decided jointly, inside connected components of at most
`max_nodes` nodes, with three decoders: `independent` (the baseline, identical to the per-mention rule), `greedy`
(single-node repair until no change improves the total) and `beam`.

Each node chooses a candidate Self, UNRESOLVED (no link) or NEW_ENTITY (no link either: a Self outside the candidate
set; kept as its own option so a later provisional-entity pass can read it, and priced slightly below UNRESOLVED).

Factors, all in log-odds units so the local score stays the anchor:
  local        logit(p) - logit(min_p) for a candidate, 0 for UNRESOLVED, -`new_cost` for NEW_ENTITY
  support      `w_support` * min(3, independent contexts)/3, contexts counted with `count_independent_contexts` over
               the candidate's name mentions in the preceding window, so one passage is one context
  agree        `w_agree` when two nodes that one system placed in one chain take the same Self, minus `w_agree` when they
               take two different Selves; each (system, chain) counts once per pair (dependency lineage), and a pair whose
               only common support is the chain that already produced both candidates earns nothing twice
  cannot_link  `-w_cannot` for two chain-mates assigned to Selves joined by a hard cannot-link edge
  exclusion    `-w_exclude` when a first-person and a second-person pronoun a short span apart take the same Self

Off by default (`Settings.collective_inference`); the measured outcome is in data/eval/replan/collective_inference_ablation.json.
"""

from __future__ import annotations

import collections
import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.resolve.evidence import count_independent_contexts

UNRESOLVED = "__UNRESOLVED__"
NEW_ENTITY = "__NEW_ENTITY__"
_FIRST = {"i", "me", "my", "mine", "myself", "we", "us", "our", "ours", "ourselves"}
_SECOND = {"you", "your", "yours", "yourself", "yourselves", "thou", "thee", "thy"}


@dataclass(slots=True)
class Weights:
    w_support: float = 0.0
    w_agree: float = 0.0
    w_cannot: float = 3.0
    w_exclude: float = 1.0
    new_cost: float = 0.25
    window: int = 500  # characters within which two nodes interact
    support_window: int = 2000
    uncertain_hi: float = 0.9  # a mention whose best candidate is above this and has no competitor is decided alone


@dataclass(slots=True)
class Node:
    mention_id: str
    chapter: float
    pos: int
    person: int  # 1, 2 or 3
    options: list[tuple[str, float, Any]]  # (self_id, p, proposal)
    chains: frozenset[str] = frozenset()
    support: dict[str, int] = field(default_factory=dict)  # self_id -> independent contexts in the window


def _logit(p: float) -> float:
    p = min(1 - 1e-6, max(1e-6, p))
    return math.log(p / (1 - p))


def build_nodes(
    scored: dict[str, list[tuple[float, Any]]],
    *,
    name_contexts: Callable[[float, str, int, int], list[tuple[float, int]]] | None = None,
    support_window: int = 2000,
) -> list[Node]:
    """One node per mention. `name_contexts(chapter, self_id, lo, hi)` lists (chapter, segment) of that Self's names."""
    nodes: list[Node] = []
    for mid, lst in scored.items():
        m = lst[0][1].mention
        low = m.text.casefold()
        person = 1 if low in _FIRST else 2 if low in _SECOND else 3
        chains = frozenset(s for _p, pr in lst for s in pr.sources if s.split(":")[0] in ("fcoref", "booknlp"))
        n = Node(mid, float(m.chapter), int(m.offset), person, [(pr.self_id, p, pr) for p, pr in lst], chains)
        if name_contexts is not None:
            for sid, _p, _pr in n.options:
                n.support[sid] = count_independent_contexts(name_contexts(n.chapter, sid, n.pos - support_window, n.pos))
        nodes.append(n)
    nodes.sort(key=lambda n: (n.chapter, n.pos))
    return nodes


def _best_alone(n: Node, min_p: float) -> tuple[str, float, Any] | None:
    best = max(n.options, key=lambda o: (o[1], o[0]))
    return best if best[1] >= min_p else None


def components(nodes: Sequence[Node], w: Weights, min_p: float, max_nodes: int = 20) -> tuple[list[list[Node]], list[Node]]:
    """(uncertain components of <= max_nodes, nodes decided alone).

    Uncertain: two or more candidates, or one candidate within one logit of the threshold on either side. Two uncertain
    nodes are linked when they are within `w.window` characters in one chapter and share a candidate Self or a chain.
    Oversized components are cut into consecutive position-ordered chunks, so the cap is a hard bound on search size.
    """
    def uncertain(n: Node) -> bool:
        top = max(o[1] for o in n.options)
        return len(n.options) > 1 or abs(_logit(top) - _logit(min_p)) < 1.0 or top < w.uncertain_hi

    unc = [n for n in nodes if uncertain(n)]
    in_unc = {n.mention_id for n in unc}
    alone = [n for n in nodes if n.mention_id not in in_unc]
    parent = list(range(len(unc)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, a in enumerate(unc):
        for j in range(i + 1, len(unc)):
            b = unc[j]
            if b.chapter != a.chapter or b.pos - a.pos > w.window:
                break
            if {o[0] for o in a.options} & {o[0] for o in b.options} or a.chains & b.chains:
                parent[find(i)] = find(j)
    groups: dict[int, list[Node]] = collections.defaultdict(list)
    for i, n in enumerate(unc):
        groups[find(i)].append(n)
    out: list[list[Node]] = []
    for g in groups.values():
        g.sort(key=lambda n: (n.chapter, n.pos))
        out.extend(g[k:k + max_nodes] for k in range(0, len(g), max_nodes))
    return out, alone


class Scorer:
    """Total score of an assignment {node index: option id} for one component."""

    def __init__(self, comp: Sequence[Node], w: Weights, min_p: float, store: Store | None, novel_id: str,
                 fixed: dict[int, str] | None = None) -> None:
        self.comp, self.w = comp, w
        self.fixed = fixed or {}  # node index -> its single allowed option (confident neighbours kept as context)
        thr = _logit(min_p)
        self.unary: list[dict[str, float]] = []
        for n in comp:
            u = {UNRESOLVED: 0.0, NEW_ENTITY: -w.new_cost}
            for sid, p, _pr in n.options:
                u[sid] = _logit(p) - thr + w.w_support * min(3, n.support.get(sid, 0)) / 3.0
            self.unary.append(u)
        self.pairs: list[tuple[int, int]] = []
        self._cl: dict[tuple[str, str], bool] = {}
        self.store, self.novel_id = store, novel_id
        for i, j in itertools.combinations(range(len(comp)), 2):
            a, b = comp[i], comp[j]
            if abs(b.pos - a.pos) <= w.window and a.chapter == b.chapter:
                self.pairs.append((i, j))

    def _cannot(self, x: str, y: str) -> bool:
        if self.store is None:
            return False
        k = (x, y) if x < y else (y, x)
        if k not in self._cl:
            self._cl[k] = bool(self.store.is_cannot_link(self.novel_id, x, y))
        return self._cl[k]

    def pair(self, i: int, j: int, x: str, y: str) -> float:
        a, b, w = self.comp[i], self.comp[j], self.w
        s = 0.0
        real_x, real_y = x not in (UNRESOLVED, NEW_ENTITY), y not in (UNRESOLVED, NEW_ENTITY)
        if not (real_x and real_y):
            return 0.0
        shared = a.chains & b.chains
        if shared:
            s += w.w_agree if x == y else -w.w_agree
            if x != y and self._cannot(x, y):
                s -= w.w_cannot
        if {a.person, b.person} == {1, 2} and x == y and abs(a.pos - b.pos) <= 150:
            s -= w.w_exclude
        return s

    def total(self, assign: Sequence[str]) -> float:
        s = sum(self.unary[i][assign[i]] for i in range(len(assign)))
        return s + sum(self.pair(i, j, assign[i], assign[j]) for i, j in self.pairs if i < len(assign) and j < len(assign))

    def options(self, i: int) -> list[str]:
        if i in self.fixed:
            return [self.fixed[i]]
        return [UNRESOLVED, NEW_ENTITY, *(o[0] for o in self.comp[i].options)]


def decode_independent(sc: Scorer) -> list[str]:
    return [max(sc.options(i), key=lambda o: (sc.unary[i][o], o)) for i in range(len(sc.comp))]


def decode_greedy(sc: Scorer, max_sweeps: int = 20) -> list[str]:
    a = decode_independent(sc)
    cur = sc.total(a)
    for _ in range(max_sweeps):
        best_gain, best = 1e-9, None
        for i in range(len(a)):
            for o in sc.options(i):
                if o == a[i]:
                    continue
                t = [*a[:i], o, *a[i + 1:]]
                g = sc.total(t) - cur
                if g > best_gain:
                    best_gain, best = g, t
        if best is None:
            break
        a, cur = best, cur + best_gain
    return a


def decode_beam(sc: Scorer, width: int = 8) -> list[str]:
    beam: list[tuple[float, list[str]]] = [(0.0, [])]
    for i in range(len(sc.comp)):
        nxt = []
        for _s, a in beam:
            for o in sc.options(i):
                t = [*a, o]
                nxt.append((sc.total(t), t))
        nxt.sort(key=lambda x: (-x[0], x[1]))
        beam = nxt[:width]
    return beam[0][1]


ANCHOR_ROOM = 6  # of the 20-node bound, at most this many are fixed confident neighbours

DECODERS: dict[str, Callable[[Scorer], list[str]]] = {"independent": decode_independent, "greedy": decode_greedy, "beam": decode_beam}


def _anchors_for(comp: Sequence[Node], alone: Sequence[Node], w: Weights, min_p: float, room: int) -> list[tuple[Node, str]]:
    """Confident neighbours (decided alone) within the window of a component member, held fixed as context."""
    if room <= 0:
        return []
    near = [n for n in alone if any(n.chapter == c.chapter and abs(n.pos - c.pos) <= w.window for c in comp)]
    near.sort(key=lambda n: min(abs(n.pos - c.pos) for c in comp if c.chapter == n.chapter))
    out = []
    for n in near[:room]:
        b = _best_alone(n, min_p)
        out.append((n, b[0] if b else UNRESOLVED))
    return sorted(out, key=lambda t: (t[0].chapter, t[0].pos))


def make_chooser(
    mode: str,
    *,
    max_nodes: int = 20,
    weights: Weights | None = None,
    store: Store | None = None,
    novel_id: str = "",
    name_contexts: Callable[[float, str, int, int], list[tuple[float, int]]] | None = None,
    stats: dict | None = None,
) -> Callable[[dict[str, list[tuple[float, Any]]], float], dict[str, tuple[float, Any] | None]]:
    """A chooser for `apply_proposals(chooser=...)`: {mention id: [(p, proposal)]} -> {mention id: (p, proposal) | None}."""
    w = weights or Weights()
    if mode == "independent":  # the baseline is the local score alone: no support bonus, no pairwise terms are decoded
        w = Weights(**{**{k: getattr(w, k) for k in w.__slots__}, "w_support": 0.0})
    dec = DECODERS[mode]

    def choose(scored: dict[str, list[tuple[float, Any]]], min_p: float) -> dict[str, tuple[float, Any] | None]:
        nodes = build_nodes(scored, name_contexts=name_contexts, support_window=w.support_window)
        comps, alone = components(nodes, w, min_p, max_nodes - ANCHOR_ROOM)
        out: dict[str, tuple[float, Any] | None] = {}
        for n in alone:
            b = _best_alone(n, min_p)
            out[n.mention_id] = (b[1], b[2]) if b else None
        sizes = []
        changed = 0
        for comp in comps:
            anchors = _anchors_for(comp, alone, w, min_p, max_nodes - len(comp))
            full = [n for n, _o in anchors] + list(comp)
            fixed = {i: o for i, (_n, o) in enumerate(anchors)}
            off = len(anchors)
            sc = Scorer(full, w, min_p, store, novel_id, fixed)
            ind = decode_independent(sc)
            assign = ind if mode == "independent" else dec(sc)
            sizes.append(len(comp))
            for k, n in enumerate(comp):
                a, base = assign[off + k], ind[off + k]
                changed += int(a != base)
                pick = next(((p, pr) for sid, p, pr in n.options if sid == a), None)
                out[n.mention_id] = pick if a not in (UNRESOLVED, NEW_ENTITY) else None
        if stats is not None:
            stats["components"] = stats.get("components", 0) + len(comps)
            stats["nodes_in_components"] = stats.get("nodes_in_components", 0) + sum(sizes)
            stats["max_component"] = max([stats.get("max_component", 0), *sizes])
            stats["nodes_changed_vs_independent"] = stats.get("nodes_changed_vs_independent", 0) + changed
            stats["nodes_alone"] = stats.get("nodes_alone", 0) + len(alone)
        return out

    return choose
