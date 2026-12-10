"""Independent coreference comparison library (fair-comparison audit, protocol B1-B12).

Written by the auditor, deliberately sharing NO scoring code with `coref_score.py`, `scoreboard.py`, the hybrid
runners or the WP5 runners: one alignment, one set of cluster metrics and one pair of exact link counts are applied to
every system, so an asymmetry in an earlier harness cannot leak in.

Data model. A *unit* is the resampling unit (a chapter for P&P, a document for LitBank). Gold is
`{unit: [(start, end, gold_cluster)]}` and a system is `{unit: [(start, end, system_cluster)]}`; cluster ids are unique
across the whole dataset (book-wide for P&P, doc-prefixed for LitBank), so a cluster can span units.

Why exact pairwise links (B4): the majority-gold proxy counts one wrong *mention* per minority mention, so merging two
large true entities is billed as `min(|A|,|B|)` wrong mentions while it creates `|A|*|B|` false links. Pairwise counts
are exact and need no majority rule.
"""

from __future__ import annotations

import bisect
import math
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

GoldSpans = dict[object, list[tuple[int, int, str]]]
SysSpans = dict[object, list[tuple[int, int, str]]]


def chars_to_token_span(token_chars: list[tuple[int, int]], start: int, end: int) -> tuple[int, int] | None:
    """Char span -> (first, last) token index covering it, given each token's (char_start, char_end); None if no token overlaps."""
    starts = [t[0] for t in token_chars]
    i = max(bisect.bisect_right(starts, start) - 1, 0)
    while i < len(token_chars) and token_chars[i][1] <= start:
        i += 1
    j = bisect.bisect_left(starts, end) - 1
    if i >= len(token_chars) or j < i:
        return None
    return i, j


# --------------------------------------------------------------------------------------------------------- alignment
def _iou(a0: int, a1: int, b0: int, b1: int) -> float:
    inter = min(a1, b1) - max(a0, b0)
    if inter <= 0:
        return 0.0
    return inter / (max(a1, b1) - min(a0, b0))


@dataclass
class UnitAlign:
    """One unit after alignment. `sys` entries are `(mention_key, cluster, kind)` with kind exact | partial | lost."""

    gold: list[tuple[object, str]] = field(default_factory=list)  # (gold_key, gold_cluster)
    sys: list[tuple[object, str, str]] = field(default_factory=list)
    gold_kind: Counter = field(default_factory=Counter)  # exact | partial | missed
    sys_spans: list[tuple[int, int]] = field(default_factory=list)  # parallel to `sys`


def align_unit(unit: object, gold: list[tuple[int, int, str]], sys: list[tuple[int, int, str]], *, relaxed: bool = True,
               min_iou: float = 0.5) -> UnitAlign:
    """Exact-span first, then (relaxed only) greedy one-to-one best-IoU >= `min_iou`. The same function serves every system.

    A system mention that aligns takes the gold mention's key, so two systems' clusters are comparable through gold
    keys; an unaligned ("lost") mention gets a unique key and so is a spurious mention in the end-to-end metrics.
    """
    ua = UnitAlign()
    gkeys = [(unit, a, b) for a, b, _ in gold]
    for k, (_, _, gc) in zip(gkeys, gold, strict=True):
        ua.gold.append((k, gc))
    exact: dict[tuple[int, int], int] = {}
    for i, (a, b, _) in enumerate(gold):
        exact.setdefault((a, b), i)
    used_g: set[int] = set()
    assigned: dict[int, tuple[int, str]] = {}  # sys index -> (gold index, kind)
    for j, (a, b, _) in enumerate(sys):
        i = exact.get((a, b))
        if i is not None and i not in used_g:
            used_g.add(i)
            assigned[j] = (i, "exact")
    if relaxed:
        order = sorted(range(len(gold)), key=lambda i: gold[i][0])
        starts = [gold[i][0] for i in order]
        maxlen = max((b - a for a, b, _ in gold), default=0)
        cands: list[tuple[float, int, int]] = []
        for j, (a, b, _) in enumerate(sys):
            if j in assigned:
                continue
            lo = bisect.bisect_left(starts, a - maxlen - 1)
            for p in range(lo, len(order)):
                i = order[p]
                ga, gb, _ = gold[i]
                if ga >= b:
                    break
                if i in used_g:
                    continue
                v = _iou(a, b, ga, gb)
                if v >= min_iou:
                    cands.append((v, j, i))
        for _v, j, i in sorted(cands, key=lambda t: (-t[0], t[1], t[2])):
            if j in assigned or i in used_g:
                continue
            assigned[j] = (i, "partial")
            used_g.add(i)
    ua.sys_spans = [(a, b) for a, b, _ in sys]
    for j, (a, b, sc) in enumerate(sys):
        if j in assigned:
            i, kind = assigned[j]
            ua.sys.append((gkeys[i], sc, kind))
        else:
            ua.sys.append(((unit, "u", j, a, b), sc, "lost"))
    kinds = {i: k for i, k in ((v[0], v[1]) for v in assigned.values())}
    for i in range(len(gold)):
        ua.gold_kind[kinds.get(i, "missed")] += 1
    return ua


@dataclass
class Aligned:
    """A whole dataset x system after alignment and the declared scope rule (see `apply_scope`)."""

    units: dict[object, UnitAlign]
    drop_system_singletons: bool = True
    in_scope: set[str] | None = None  # system clusters kept; None = no scope filter

    def unit_ids(self) -> list[object]:
        return list(self.units)


def align_dataset(gold: GoldSpans, sys: SysSpans, *, relaxed: bool = True) -> dict[object, UnitAlign]:
    return {u: align_unit(u, gold.get(u, []), sys.get(u, []), relaxed=relaxed) for u in gold}


def anchored_scope(units: dict[object, UnitAlign]) -> set[str]:
    """Declared scope rule: a predicted cluster is in scope iff at least one of its mentions aligned to gold.

    Why cluster-level and gold-anchored: gold annotates one entity class (BOOKCOREF characters, LitBank persons) while
    systems differ in what they emit (BookNLP persons, Maverick/f-coref every class). Dropping whole out-of-gold-scope
    clusters is the same rule for every system and never edits a cluster that does contain gold mentions.
    """
    keep: set[str] = set()
    for ua in units.values():
        for _k, sc, kind in ua.sys:
            if kind != "lost":
                keep.add(sc)
    return keep


GENDERED_PRONOUNS = frozenset({"he", "she", "him", "her", "his", "hers", "himself", "herself"})


def shared_person_scope(units: dict[object, UnitAlign], tag) -> set[str]:
    """Gold-free scope rule, identical for every system: keep a cluster iff it holds a PERSON-tagged mention or a gendered
    personal pronoun and no non-person NER tag dominates (non-person-tagged mentions <= person evidence).

    `tag(unit, start, end) -> label | None` comes from ONE shared NER pass over the common text; gold is never read,
    so a system cannot have its spurious out-of-scope clusters deleted for free (the gold-anchored rule does that).
    """
    person: Counter = Counter()
    other: Counter = Counter()
    seen: set[str] = set()
    for u, ua in units.items():
        for (a, b), (_k, sc, _kind) in zip(ua.sys_spans, ua.sys, strict=True):
            seen.add(sc)
            t = tag(u, a, b)
            if t in ("PERSON", "PRON"):
                person[sc] += 1
            elif t is not None:
                other[sc] += 1
    return {c for c in seen if person[c] >= 1 and other[c] <= person[c]}


def alignment_coverage(units: dict[object, UnitAlign]) -> dict[str, float]:
    sc: Counter = Counter()
    gc: Counter = Counter()
    for ua in units.values():
        for _k, _c, kind in ua.sys:
            sc[kind] += 1
        gc.update(ua.gold_kind)
    ns, ng = max(sum(sc.values()), 1), max(sum(gc.values()), 1)
    return {
        "pred_mentions": sum(sc.values()), "pred_exact_pct": round(100 * sc["exact"] / ns, 2),
        "pred_partial_pct": round(100 * sc["partial"] / ns, 2), "pred_lost_pct": round(100 * sc["lost"] / ns, 2),
        "gold_mentions": sum(gc.values()), "gold_exact_pct": round(100 * gc["exact"] / ng, 2),
        "gold_partial_pct": round(100 * gc["partial"] / ng, 2), "gold_missed_pct": round(100 * gc["missed"] / ng, 2),
    }


# ---------------------------------------------------------------------------------------------------- cluster maps
def build_maps(units: dict[object, UnitAlign], chosen: Iterable[object], *, scope: set[str] | None,
               drop_sys_singletons: bool, drop_gold_singletons: bool, conditioned: bool = False
               ) -> tuple[dict, dict, dict]:
    """(gold_map, sys_map, gold_all) over the chosen units: mention_key -> cluster.

    `gold_all` keeps gold singletons for the pairwise counts (a singleton has no gold pair, but a system mention aligned
    to one that is merged into another entity is still a false link). `conditioned` keeps only aligned system mentions
    (gold-mention-conditioned scoring, B8). Scope and singleton rules are applied to the *chosen* units' clusters, so a
    resample behaves like a smaller dataset.
    """
    gold_all: dict = {}
    sys_all: dict = {}
    for u in chosen:
        ua = units[u]
        for k, gc in ua.gold:
            gold_all[k] = gc
        for k, sc, kind in ua.sys:
            if scope is not None and sc not in scope:
                continue
            if conditioned and kind == "lost":
                continue
            sys_all[k] = sc
    gsize = Counter(gold_all.values())
    gold_map = {k: c for k, c in gold_all.items() if not (drop_gold_singletons and gsize[c] < 2)}
    ssize = Counter(sys_all.values())
    sys_map = {k: c for k, c in sys_all.items() if not (drop_sys_singletons and ssize[c] < 2)}
    return gold_map, sys_map, gold_all


def _clusters(m: dict) -> dict[str, set]:
    out: dict[str, set] = defaultdict(set)
    for k, c in m.items():
        out[c].add(k)
    return out


# --------------------------------------------------------------------------------------------------------- metrics
def _prf(p: float, r: float) -> float:
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def _link(n: int) -> float:
    return n * (n - 1) / 2 if n > 1 else 1.0


def lea(gold_map: dict, sys_map: dict) -> tuple[float, float, float]:
    """LEA (Moosavi & Strube 2016): entity importance = size, resolution = fraction of links recovered."""
    gc, sc = _clusters(gold_map), _clusters(sys_map)

    def one_side(key: dict[str, set], resp: dict[str, set], resp_map: dict) -> float:
        num = den = 0.0
        for ms in key.values():
            n = len(ms)
            ov = Counter(resp_map[m] for m in ms if m in resp_map)
            res = 0.0
            for rc, c in ov.items():
                if c > 1 or (n == 1 and len(resp[rc]) == 1):
                    res += _link(c)
            num += n * res / _link(n)
            den += n
        return num / den if den else 0.0

    r = one_side(gc, sc, sys_map)
    p = one_side(sc, gc, gold_map)
    return p, r, _prf(p, r)


def muc(gold_map: dict, sys_map: dict) -> tuple[float, float, float]:
    def recall(key: dict[str, set], resp_map: dict) -> float:
        num = den = 0
        for ms in key.values():
            parts = {resp_map[m] for m in ms if m in resp_map}
            missing = sum(1 for m in ms if m not in resp_map)
            num += len(ms) - (len(parts) + missing)
            den += len(ms) - 1
        return num / den if den else 0.0

    r = recall(_clusters(gold_map), sys_map)
    p = recall(_clusters(sys_map), gold_map)
    return p, r, _prf(p, r)


def b_cubed(gold_map: dict, sys_map: dict) -> tuple[float, float, float]:
    """B-cubed with twinless mentions scoring 0 (end-to-end convention)."""

    def side(key_map: dict, resp_map: dict) -> float:
        kc, rc = _clusters(key_map), _clusters(resp_map)
        tot = 0.0
        for m, c in key_map.items():
            r = resp_map.get(m)
            if r is not None:
                tot += len(kc[c] & rc[r]) / len(kc[c])
        return tot / len(key_map) if key_map else 0.0

    r = side(gold_map, sys_map)
    p = side(sys_map, gold_map)
    return p, r, _prf(p, r)


def ceafe(gold_map: dict, sys_map: dict) -> tuple[float, float, float]:
    gc, sc = _clusters(gold_map), _clusters(sys_map)
    if not gc or not sc:
        return 0.0, 0.0, 0.0
    gl, sl = list(gc), list(sc)
    mat = np.zeros((len(gl), len(sl)))
    s_index = {c: j for j, c in enumerate(sl)}
    for i, c in enumerate(gl):
        ov = Counter(sys_map[m] for m in gc[c] if m in sys_map)
        for rc, n in ov.items():
            mat[i, s_index[rc]] = 2 * n / (len(gc[c]) + len(sc[rc]))
    ri, ci = linear_sum_assignment(-mat)
    tot = float(mat[ri, ci].sum())
    p, r = tot / len(sl), tot / len(gl)
    return p, r, _prf(p, r)


def pairwise(gold_all: dict, sys_map: dict) -> dict[str, float]:
    """Exact pairwise link counts via contingency (no majority rule).

    predicted links = pairs of *aligned* system mentions in one system cluster (an unaligned mention has no gold entity
    to be right or wrong about, so its links are counted separately as `links_with_unaligned`). A predicted link whose
    two mentions have different gold clusters is a false merge. A gold link absent from the prediction is a split;
    a gold mention the system never produced therefore splits all its gold links.
    """
    per: dict[str, Counter] = defaultdict(Counter)
    size_all: Counter = Counter()
    for k, sc in sys_map.items():
        size_all[sc] += 1
        g = gold_all.get(k)
        if g is not None:
            per[sc][g] += 1
    pred = correct = 0
    unal = 0
    for sc, cnt in per.items():
        n = sum(cnt.values())
        pred += n * (n - 1) // 2
        correct += sum(c * (c - 1) // 2 for c in cnt.values())
        extra = size_all[sc] - n
        unal += extra * (extra - 1) // 2 + extra * n
    gsize = Counter(gold_all.values())
    gold_pairs = sum(n * (n - 1) // 2 for n in gsize.values())
    false = pred - correct
    split = gold_pairs - correct
    # Linking coverage: gold mentions aligned and sharing a system cluster with at least one other aligned mention.
    linked = sum(sum(cnt.values()) for cnt in per.values() if sum(cnt.values()) > 1)
    return {
        "pred_links": pred, "false_merge_links": false, "gold_links": gold_pairs, "split_links": split,
        "false_merge_per_100_pred_links": round(100 * false / pred, 3) if pred else 0.0,
        "split_per_100_gold_links": round(100 * split / gold_pairs, 3) if gold_pairs else 0.0,
        "links_with_unaligned": unal, "linked_aligned_mentions": linked, "n_gold_mentions": len(gold_all),
        "linking_coverage_pct": round(100 * linked / max(len(gold_all), 1), 2),
    }


def majority_proxy(gold_all: dict, sys_map: dict) -> dict[str, float]:
    """The old secondary 'wrong merge' proxy: in each system cluster, mentions outside its majority gold entity."""
    per: dict[str, Counter] = defaultdict(Counter)
    for k, sc in sys_map.items():
        g = gold_all.get(k)
        if g is not None:
            per[sc][g] += 1
    linked = wrong = 0
    for cnt in per.values():
        n = sum(cnt.values())
        if n > 1:
            linked += n
            wrong += n - max(cnt.values())
    return {"proxy_wrong_mentions": wrong, "proxy_linked_mentions": linked,
            "proxy_wrong_per_100_linked": round(100 * wrong / linked, 3) if linked else 0.0}


def full_metrics(al: dict[object, UnitAlign], chosen: Iterable[object], *, scope: set[str] | None,
                 drop_sys_singletons: bool, drop_gold_singletons: bool, with_ceafe: bool = True) -> dict:
    chosen = list(chosen)
    gm, sm, ga = build_maps(al, chosen, scope=scope, drop_sys_singletons=drop_sys_singletons,
                            drop_gold_singletons=drop_gold_singletons)
    out: dict = {}
    for name, fn in (("LEA", lea), ("MUC", muc), ("B3", b_cubed), *((("CEAFe", ceafe),) if with_ceafe else ())):
        p, r, f = fn(gm, sm)
        out[f"{name}_P"], out[f"{name}_R"], out[f"{name}_F1"] = round(100 * p, 2), round(100 * r, 2), round(100 * f, 2)
    if with_ceafe:
        out["CoNLL_F1"] = round((out["MUC_F1"] + out["B3_F1"] + out["CEAFe_F1"]) / 3, 2)
    out.update(pairwise(ga, sm))
    out.update(majority_proxy(ga, sm))
    cgm, csm, _ = build_maps(al, chosen, scope=scope, drop_sys_singletons=drop_sys_singletons,
                             drop_gold_singletons=drop_gold_singletons, conditioned=True)
    cp, cr, cf = lea(cgm, csm)
    out["conditioned_LEA_P"], out["conditioned_LEA_R"], out["conditioned_LEA_F1"] = round(100 * cp, 2), round(100 * cr, 2), round(100 * cf, 2)
    out["n_system_mentions_scored"], out["n_gold_entities_scored"] = len(sm), len(set(gm.values()))
    return out


def light_metrics(al: dict[object, UnitAlign], chosen: Iterable[object], *, scope: set[str] | None,
                  drop_sys_singletons: bool, drop_gold_singletons: bool) -> dict[str, float]:
    """The statistics used in resampling: LEA F1, the two exact link rates and conditioned LEA F1 (no CEAFe)."""
    chosen = list(chosen)
    gm, sm, ga = build_maps(al, chosen, scope=scope, drop_sys_singletons=drop_sys_singletons,
                            drop_gold_singletons=drop_gold_singletons)
    pw = pairwise(ga, sm)
    cgm, csm, _ = build_maps(al, chosen, scope=scope, drop_sys_singletons=drop_sys_singletons,
                             drop_gold_singletons=drop_gold_singletons, conditioned=True)
    return {"LEA_F1": 100 * lea(gm, sm)[2], "false_merge_per_100_pred_links": pw["false_merge_per_100_pred_links"],
            "split_per_100_gold_links": pw["split_per_100_gold_links"], "conditioned_LEA_F1": 100 * lea(cgm, csm)[2]}


# --------------------------------------------------------------------------------------------------------- statistics
def halfsample_paired(stat_a, stat_b, units: list, draws: int, seed: int = 11) -> dict[str, dict]:
    """Paired half-sample CI. `stat_x(chosen_units) -> {metric: value}`; both systems see the same unit draws.

    Spread = stdev of the paired half-sample differences x sqrt(0.5) (half-sampling without replacement understates
    the full-sample variance by that factor), centred on the full-sample difference, never on the resample mean.
    """
    rng = random.Random(seed)
    full_a, full_b = stat_a(units), stat_b(units)
    diffs: dict[str, list[float]] = {m: [] for m in full_a}
    for _ in range(draws):
        keep = rng.sample(units, len(units) // 2)
        a, b = stat_a(keep), stat_b(keep)
        for m in full_a:
            diffs[m].append(a[m] - b[m])
    out = {}
    for m, d in diffs.items():
        sd = statistics.stdev(d) * math.sqrt(0.5)
        pt = full_a[m] - full_b[m]
        out[m] = {"point_diff": round(pt, 3), "sd": round(sd, 3), "ci95": [round(pt - 1.96 * sd, 3), round(pt + 1.96 * sd, 3)]}
    return out


def jackknife_pseudovalues(stat, units: list) -> dict[str, dict]:
    """Leave-one-unit-out pseudo-values `n*M(all) - (n-1)*M(all minus u)` of a *pooled* metric.

    Why: LEA / pairwise link rates are book-wide (a cluster spans chapters), so a per-chapter score measures
    chapter-local coreference and is not additive (measured: per-chapter mean LEA differs from the pooled LEA by 30+
    points for f-coref). Pseudo-values keep the pooled metric's meaning and are additive across units, so a paired
    sign-flip test on pseudo-value differences tests the pooled-metric difference. `stat(chosen)` -> {metric: value}.
    """
    n = len(units)
    full = stat(units)
    out: dict[str, dict] = {m: {} for m in full}
    for u in units:
        part = stat([x for x in units if x != u])
        for m in full:
            out[m][u] = n * full[m] - (n - 1) * part[m]
    return out


def sign_flip_p(per_unit_diff: list[float], draws: int = 2000, seed: int = 5) -> dict[str, float]:
    """Paired sign-flip permutation test on the mean per-unit difference (two-sided, add-one)."""
    obs = statistics.fmean(per_unit_diff)
    rng = random.Random(seed)
    hits = 0
    for _ in range(draws):
        s = statistics.fmean(d if rng.random() < 0.5 else -d for d in per_unit_diff)
        if abs(s) >= abs(obs) - 1e-12:
            hits += 1
    return {"mean_unit_diff": round(obs, 4), "n_units": len(per_unit_diff), "p_two_sided": round((1 + hits) / (draws + 1), 4), "draws": draws}


def holm(pvals: dict[str, float]) -> dict[str, float]:
    """Holm-Bonferroni adjusted p-values (monotone step-down)."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items)
    adj: dict[str, float] = {}
    run = 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, (m - i) * p))
        adj[k] = run
    return adj
