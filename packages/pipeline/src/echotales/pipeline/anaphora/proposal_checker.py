"""Runnable hybrid pronoun linking: external coreference clusters as *proposals*, EGIS as the checker.

Why (replan WP1 `proposal_overlap_dev.json`, Gate B): EGIS-experimental and f-coref (MIT, CPU) fail on different
pronouns (wrong-set Jaccard 0.18-0.31). Where both agree precision is 85.0 against 80.2 for the best single
system, and the union lifts recall by 11.9. So the f-coref clusters are not trusted as clusters; each pronoun
gets at most a few (pronoun -> Self) candidates from two sources, the checker removes the impossible ones, and
a logistic scorer decides which survive at a fixed operating point.

Sources of a candidate for a still-unresolved pronoun:
  * `fcoref`: the f-coref cluster holding the pronoun, mapped to an EGIS Self by the EGIS-linked *name* mentions
    inside it. A cluster whose names map to more than one Self is split: the pronoun takes the Self of the
    nearest preceding name in the cluster (an external merge error cannot propagate).
  * `discourse`: what `discourse.py` (speaker/addressee + salience, ungated) would link it to, with its route,
    depth and calibrated confidence as features. Its links are retracted straight away; only the proposal stays.

Checker (`violations`, a candidate with any is recorded as a REJECTED hypothesis and never linked):
  gender (pronoun vs the Self's honorific / unanimous linked-pronoun gender; unknown is compatible), cannot_link
  between the candidate and the quote's speaker (first person) or addressee (second person), quote roles (I/me/my
  is never the addressee, you/your never the speaker) and chapter locality (the Self must have an earlier mention
  in the chapter, or be the quote's own speaker/addressee). A cannot_link clash *inside* an f-coref cluster is a
  scorer feature plus the split-by-nearest-name, not a rejection (see `_violations`).
Number is only checkable for the singular pronoun set handled here (no plural pronoun is ever proposed).

Writes: every checked candidate is a `Hypothesis(kind=MENTION_ENTITY, subject=mention id, candidate=Self id)` with
the evidence refs as support. Only the best candidate whose scorer probability is >= `min_p` is promoted through
`Store.promote_hypothesis`; the writer sets the mention target with `ResolutionMethod.PRONOUN_PROPOSAL`. It never
creates a Self, merges Selves or touches `alias_binding` (non-negotiables 1, 4, 9), and
`retract_proposal_links` returns every such pronoun to unresolved and its hypotheses to ACTIVE (reversible).
Off by default: `Settings.hybrid_pronoun_proposals`.
"""

from __future__ import annotations

import collections
import json
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.enums import AliasType, HypothesisStatus, ResolutionMethod, TargetKind
from echotales.core.models import DiscoursePosition, Mention
from echotales.core.representation import Hypothesis
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import (
    _FEMALE,
    _FIRST,
    _MALE,
    _SECOND,
    _gender_of_surface,
    config_for,
    link_pronouns_discourse,
    pronoun_category,
    retract_discourse_links,
)
from echotales.pipeline.anaphora.fcoref_evidence import (
    _chunk_blocks_for_chapter,
    _story_block_layout,
)
from echotales.pipeline.anaphora.speaker_model import SpeakerModel, resolve_model

KIND = "MENTION_ENTITY"
WEIGHTS_PATH = Path(__file__).with_name("hybrid_scorer_weights.json")
PRONOUNS = _FIRST | _SECOND | _MALE | _FEMALE
ROUTES = ("verb_adjacent", "same_paragraph", "two_party", "alt_addressee", "alt_prev_speaker", "alt_two_back", "third", "none")
CATEGORIES = (
    "first_core", "first_possessive", "first_reflexive", "second_core", "second_possessive",
    "second_reflexive", "third_subject", "third_object", "third_possessive", "third_her", "third_reflexive",
)
Cluster = list[tuple[int, int]]  # chapter story-text char spans [a, b)


@dataclass(slots=True)
class Proposal:
    mention: Mention
    self_id: str
    feats: dict[str, float]
    sources: list[str]
    violations: list[str] = field(default_factory=list)

    @property
    def n_sources(self) -> int:
        """Distinct systems (`fcoref`, `discourse`, `booknlp`, ...) that back this (pronoun, Self)."""
        return len({s.split(":")[0] for s in self.sources})


@dataclass(slots=True)
class HybridReport:
    pronouns: int = 0
    with_candidate: int = 0
    candidates: int = 0
    rejected_by_checker: int = 0
    violations: dict[str, int] = field(default_factory=dict)
    promoted: int = 0
    by_source: dict[str, int] = field(default_factory=dict)


def predict_chapter_clusters(store: Store, novel_id: str, predictor: Any, chapters: Sequence[float]) -> dict[float, list[Cluster]]:
    """f-coref clusters per chapter in chapter story-text coordinates (chunked at block boundaries like E1)."""
    out: dict[float, list[Cluster]] = {}
    for c in chapters:
        ch = store.get_chapter(novel_id, c)
        out[float(c)] = []
        if ch is None:
            continue
        for text, off, _r in _chunk_blocks_for_chapter(ch.blocks):
            for cl in predictor.predict_clusters([text])[0]:
                out[float(c)].append([(a + off, b + off) for a, b in cl])
    return out


def _gender_of_pronoun(low: str) -> str | None:
    return "m" if low in _MALE else "f" if low in _FEMALE else None


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    inter = min(a[1], b[1]) - max(a[0], b[0])
    return inter > 0 and (inter >= min(a[1] - a[0], b[1] - b[0]) * 0.5)


class _Chapter:
    """Per-chapter indexes shared by the source mapping and the checker."""

    def __init__(self, store: Store, novel_id: str, ch: float) -> None:
        self.chapter = ch
        obj = store.get_chapter(novel_id, ch)
        self.block_start: dict[int, int] = {}
        if obj is not None:
            _text, ranges = _story_block_layout(obj.blocks)
            self.block_start = {bi: s for s, _e, bi in ranges}
        self.mentions = store.get_mentions(novel_id, ch)
        self.names: list[tuple[int, int, str, Mention]] = []  # named, Self-linked
        self.person_pos: dict[str, list[int]] = collections.defaultdict(list)
        gvotes: dict[str, set[str]] = collections.defaultdict(set)
        pron_g: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for m in self.mentions:
            if m.target_kind != TargetKind.SELF or not m.target_id:
                continue
            a = self.pos(m)
            if m.alias_type != AliasType.GENERIC_DESCRIPTOR:
                self.names.append((a, a + len(m.text), m.target_id, m))
                g = _gender_of_surface(m.text)
                if g:
                    gvotes[m.target_id].add(g)
            elif (g := _gender_of_pronoun(m.text.casefold())) is not None:
                pron_g[m.target_id][g] += 1
            self.person_pos[m.target_id].append(a)
        for v in self.person_pos.values():
            v.sort()
        self.names.sort()
        self.gender: dict[str, str] = {t: next(iter(v)) for t, v in gvotes.items() if len(v) == 1}
        for t, c in pron_g.items():  # unanimous linked he/she, at least two, when no honorific decides
            if t not in self.gender and sum(c.values()) >= 2 and len(c) == 1:
                self.gender[t] = next(iter(c))
        self.salience_rank = {
            t: i for i, (t, _) in enumerate(sorted(((t, len(v)) for t, v in self.person_pos.items()), key=lambda kv: (-kv[1], kv[0])))
        }

    def pos(self, m: Mention) -> int:
        return self.block_start.get(m.block_index or 0, 0) + m.offset


def _map_clusters(ch: _Chapter, clusters: Sequence[Cluster], store: Store, novel_id: str) -> dict[int, dict]:
    """Pronoun chapter-offset -> {self, purity, n_names, dist, split, cannot_link, cluster} from the clusters."""
    out: dict[int, dict] = {}
    at_pos = {(ch.pos(m), len(m.text)): m for m in ch.mentions}
    for ci, cl in enumerate(clusters):
        named: list[tuple[int, str]] = []
        for span in cl:
            for a, b, t, _m in ch.names:
                if a >= span[1]:
                    break
                if _overlaps(span, (a, b)):
                    named.append((span[0], t))
                    break
        votes = collections.Counter(t for _s, t in named)
        for span in cl:
            m_here = at_pos.get((span[0], span[1] - span[0]))
            if m_here is None or m_here.text.casefold() not in PRONOUNS or m_here.target_id:
                continue
            if not named:
                continue
            before = [t for s, t in named if s < span[0]]
            target = before[-1] if before else votes.most_common(1)[0][0]
            clash = any(
                store.is_cannot_link(novel_id, x, y) for x in votes for y in votes if x < y
            )
            out[span[0]] = {
                "self": target,
                "purity": votes.most_common(1)[0][1] / sum(votes.values()),
                "n_names": sum(votes.values()),
                "split": len(votes) > 1,
                "cannot_link": clash,
                "cluster": ci,
                "selves": set(votes),
                "dist": span[0] - max((s for s, t in named if s < span[0]), default=span[0] - 5000),
            }
    return out


def _harvest_discourse(store: Store, novel_id: str, ch: float, point: str) -> tuple[dict[str, dict], list[dict]]:
    """Run the discourse linker at `point` on chapter `ch`, keep each pronoun's proposal, then retract its links."""
    trace: list[dict] = []
    link_pronouns_discourse(store, novel_id, chapters=[ch], config=config_for(point), trace=trace)
    got: dict[str, dict] = {}
    for r in store.conn.execute(
        "SELECT id, target_id, confidence, evidence_json FROM mention WHERE novel_id=? AND chapter=? AND method=?",
        (novel_id, ch, ResolutionMethod.PRONOUN_DISCOURSE.value),
    ):
        got[r["id"]] = {"self": r["target_id"], "conf": r["confidence"] or 0.0, "ev": json.loads(r["evidence_json"] or "{}")}
    retract_discourse_links(store, novel_id, chapters=[ch])
    return got, trace


def _route_of(ev: dict) -> str:
    r = ev.get("src")
    if r in ROUTES:
        return r
    return "third" if ev.get("rule") == "third_person_salience" else "none"


def build_proposals(
    store: Store,
    novel_id: str,
    clusters_by_ch: dict[float, Sequence[Cluster]],
    *,
    chapters: Sequence[float] | None = None,
    discourse_point: str = "experimental",
    use_fcoref: bool = True,
    use_discourse: bool = True,
    extra_clusters: dict[str, dict[float, Sequence[Cluster]]] | None = None,
) -> tuple[list[Proposal], int]:
    """Candidates (checked, with `violations` filled) for every unresolved pronoun, and the pronoun count.

    `extra_clusters` adds further cluster sources by name (e.g. local BookNLP; WP11): each maps the pronoun to a Self the
    same way f-coref does and tags the candidate `<name>:<chapter>:<cluster>`, so `Proposal.n_sources` counts how many
    *independent* systems back one (pronoun, Self). They never change the scorer features, so frozen weights still apply.
    """
    if chapters is None:
        chapters = [float(r["number"]) for r in store.conn.execute("SELECT number FROM chapter WHERE novel_id=? ORDER BY number", (novel_id,))]
    props: list[Proposal] = []
    n_pron = 0
    for c in chapters:
        # The trace (speaker/addressee per quote) feeds the quote-role checks even when discourse proposals are off.
        disc, trace = _harvest_discourse(store, novel_id, c, discourse_point)
        if not use_discourse:
            disc = {}
        ch = _Chapter(store, novel_id, float(c))
        fc = _map_clusters(ch, clusters_by_ch.get(float(c), ()), store, novel_id) if use_fcoref else {}
        extra = {n: _map_clusters(ch, per.get(float(c), ()), store, novel_id) for n, per in (extra_clusters or {}).items()}
        quotes: dict[int, list[tuple[int, int, str | None, str | None]]] = collections.defaultdict(list)
        for t in trace:
            quotes[t["block"]].append((t["span"][0], t["span"][1], t["speaker"], t["addressee"]))
        for m in ch.mentions:
            low = m.text.casefold()
            if m.target_id is not None or m.alias_type != AliasType.GENERIC_DESCRIPTOR or low not in PRONOUNS:
                continue
            n_pron += 1
            pos = ch.pos(m)
            q = next((x for x in quotes.get(m.block_index or 0, ()) if x[0] <= m.offset < x[1]), None)
            cand: dict[str, dict[str, Any]] = {}
            f = fc.get(pos)
            if f:
                cand.setdefault(f["self"], {"src": []})["fc"] = f
                cand[f["self"]]["src"].append(f"fcoref:{ch.chapter}:{f['cluster']}")
            for n, mp in extra.items():
                e = mp.get(pos)
                if e:
                    cand.setdefault(e["self"], {"src": []})["src"].append(f"{n}:{ch.chapter}:{e['cluster']}")
            d = disc.get(m.id)
            if d:
                cand.setdefault(d["self"], {"src": []})["disc"] = d
                cand[d["self"]]["src"].append(f"discourse:{_route_of(d['ev'])}")
            for t, info in cand.items():
                feats = _features(ch, m, pos, t, info, fc.get(pos), disc.get(m.id), q)
                viol = _violations(store, novel_id, ch, m, pos, low, t, info, q)
                props.append(Proposal(m, t, feats, info["src"], viol))
    return props, n_pron


def _features(ch: _Chapter, m: Mention, pos: int, t: str, info: dict, f: dict | None, d: dict | None, q: tuple | None) -> dict[str, float]:
    low = m.text.casefold()
    fc_here = info.get("fc")
    di_here = info.get("disc")
    prev = [p for p in ch.person_pos.get(t, ()) if p < pos]
    out: dict[str, float] = {
        "fc_vote": float(fc_here is not None),
        "fc_has_cluster": float(f is not None),
        "fc_other_self": float(f is not None and fc_here is None),
        "fc_purity": fc_here["purity"] if fc_here else 0.0,
        "fc_split": float(bool(fc_here and fc_here["split"])),
        "fc_cannot_link": float(bool(fc_here and fc_here["cannot_link"])),
        "fc_names_log": math.log1p(fc_here["n_names"]) if fc_here else 0.0,
        "fc_dist_log": math.log1p(max(fc_here["dist"], 0)) / 9 if fc_here else 0.0,
        "disc_vote": float(di_here is not None),
        "disc_has": float(d is not None),
        "disc_other_self": float(d is not None and di_here is None),
        "disc_conf": di_here["conf"] if di_here else 0.0,
        "disc_depth": float(min(di_here["ev"].get("depth", 0), 2)) if di_here else 0.0,
        "n_agree": float((fc_here is not None) + (di_here is not None)),
        "sources_conflict": float(f is not None and d is not None and f["self"] != d["self"]),
        "dist_prev_log": math.log1p(pos - prev[-1]) / 9 if prev else 1.0,
        "n_prev_log": math.log1p(len(prev)),
        "salience": 1.0 / (1 + ch.salience_rank.get(t, 20)),
        "in_quote": float(q is not None),
        "cat_" + pronoun_category(low): 1.0,
    }
    both = fc_here is not None and di_here is not None
    # Interactions a linear model cannot form itself: agreement of the two sources is the strongest cue measured
    # on dev (86% correct vs 39-58% for a lone source), and each lone source is gated by its own reliability cue.
    out["agree_conf"] = di_here["conf"] if both else 0.0
    out["fc_only"] = float(fc_here is not None and di_here is None)
    out["disc_only"] = float(di_here is not None and fc_here is None)
    out["fc_only_purity"] = fc_here["purity"] if out["fc_only"] else 0.0
    out["fc_only_near"] = float(bool(out["fc_only"] and fc_here["dist"] < 300))
    out["disc_only_conf"] = di_here["conf"] if out["disc_only"] else 0.0
    out["agree_with_split"] = float(both and fc_here["split"])
    if di_here:
        out["route_" + _route_of(di_here["ev"])] = 1.0
    return out


def _violations(store: Store, novel_id: str, ch: _Chapter, m: Mention, pos: int, low: str, t: str, info: dict, q: tuple | None) -> list[str]:
    v: list[str] = []
    pg, sg = _gender_of_pronoun(low), ch.gender.get(t)
    if pg and sg and pg != sg:
        v.append("gender")
    speaker = q[2] if q else None
    addressee = q[3] if q else None
    # cannot_link: a first/second-person pronoun is the quote's speaker/addressee, so a candidate that cannot be
    # that Self is out. (Rejecting every member of a cluster whose names clash was measured on P&P dev: those
    # candidates were 71.6% correct vs 52.7% for the rest, so a clash is a feature, `fc_cannot_link`, and the
    # split-by-nearest-name already keeps the two Selves apart.)
    anchor = speaker if low in _FIRST else addressee if low in _SECOND else None
    if anchor and anchor != t and store.is_cannot_link(novel_id, t, anchor):
        v.append("cannot_link")
    if q is not None:
        if low in _FIRST and t == addressee and t != speaker:
            v.append("quote_role_first_is_addressee")
        if low in _SECOND and t == speaker and t != addressee:
            v.append("quote_role_second_is_speaker")
    local = any(p < pos for p in ch.person_pos.get(t, ())) or (q is not None and t in (speaker, addressee))
    if not local:
        v.append("chapter_locality")
    return v


class HybridScorer(SpeakerModel):
    """Same standardised-logistic container as the speaker model, with the hybrid feature names."""

    @classmethod
    def default(cls) -> HybridScorer:
        d = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        return cls(d["features"], d["mean"], d["scale"], d["coef"], d["intercept"], d.get("meta"))


def apply_proposals(
    store: Store,
    novel_id: str,
    proposals: Sequence[Proposal],
    scorer: SpeakerModel,
    *,
    min_p: float,
    chooser: Any = None,
) -> HybridReport:
    """Record every candidate as a hypothesis; promote the best checked one per pronoun when p >= min_p.

    `chooser` (WP13, `collective.make_chooser`) replaces that per-pronoun argmax with a joint decision over small
    components of interacting pronouns; it sees every pronoun's scored candidates and returns the pick or None. Default
    None keeps the independent rule byte for byte.
    """
    rep = HybridReport()
    by_m: dict[str, list[Proposal]] = collections.defaultdict(list)
    for p in proposals:
        by_m[p.mention.id].append(p)
    rep.pronouns = len(by_m)
    all_scored: dict[str, list[tuple[float, Proposal]]] = {}
    for mid, ps in by_m.items():
        m = ps[0].mention
        at = DiscoursePosition(chapter=m.chapter, offset=m.offset)
        scored: list[tuple[float, Proposal]] = []
        for p in ps:
            hid = f"hyp:{mid}:{p.self_id}"
            rep.candidates += 1
            if p.violations:
                rep.rejected_by_checker += 1
                for x in p.violations:
                    rep.violations[x] = rep.violations.get(x, 0) + 1
                _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=mid, candidate_id=p.self_id, score=0.0,
                                          status=HypothesisStatus.REJECTED, support=p.sources, contradict=p.violations, created_pos=at))
                continue
            pr = resolve_model(scorer, m.chapter).prob(p.feats)  # a CrossFitModel picks the other parity's model
            scored.append((pr, p))
            _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=mid, candidate_id=p.self_id, score=pr,
                                      support=p.sources, created_pos=at))
        if not scored:
            continue
        rep.with_candidate += 1
        all_scored[mid] = scored
    if chooser is None:
        picks = {}
        for mid, scored in all_scored.items():
            pr, best = max(scored, key=lambda x: (x[0], x[1].self_id))
            picks[mid] = (pr, best) if pr >= min_p else None
    else:
        picks = chooser(all_scored, min_p)
    for mid, pick in picks.items():
        if pick is None:
            continue
        pr, best = pick
        m = best.mention
        at = DiscoursePosition(chapter=m.chapter, offset=m.offset)

        def writer(h: Hypothesis, m=m, pr=pr, best=best) -> str:
            store.conn.execute(
                "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, confidence=?, method=?, evidence_json=? WHERE id=?",
                (TargetKind.SELF.value, h.candidate_id, h.candidate_id, round(pr, 4), ResolutionMethod.PRONOUN_PROPOSAL.value,
                 json.dumps({"rule": "hybrid_proposal", "sources": best.sources, "p": round(pr, 4)}, sort_keys=True), m.id),
            )
            return m.id

        store.promote_hypothesis(f"hyp:{mid}:{best.self_id}", writer, at)
        rep.promoted += 1
        for src in best.sources:
            k = src.split(":")[0]
            rep.by_source[k] = rep.by_source.get(k, 0) + 1
    store.conn.commit()
    return rep


def _upsert(store: Store, h: Hypothesis) -> None:
    if store.get_hypothesis(h.id) is None:
        store.add_hypothesis(h)
        return
    store.conn.execute(
        "UPDATE hypothesis SET score=?, status=?, support_json=?, contradict_json=? WHERE id=?",
        (h.score, h.status.value, json.dumps(h.support), json.dumps(h.contradict), h.id),
    )


def retract_proposal_links(store: Store, novel_id: str, *, chapters: list[float] | None = None) -> int:
    """Undo hybrid links: the pronoun returns to unresolved and its promoted hypothesis to ACTIVE."""
    sql = "SELECT id, chapter FROM mention WHERE novel_id=? AND method=?"
    args: list = [novel_id, ResolutionMethod.PRONOUN_PROPOSAL.value]
    if chapters is not None:
        sql += f" AND chapter IN ({','.join('?' for _ in chapters)})"
        args += list(chapters)
    rows = store.conn.execute(sql, args).fetchall()
    for r in rows:
        refs = store.projection_support_for(r["id"])
        for hid in {h for h, _e in refs}:
            store.set_hypothesis_status(hid, HypothesisStatus.ACTIVE)
        store.conn.execute("DELETE FROM projection_support WHERE canonical_ref=?", (r["id"],))
        store.conn.execute(
            "UPDATE mention SET target_kind=NULL, target_id=NULL, local_group_id=NULL, method=NULL, evidence_json=NULL WHERE id=?",
            (r["id"],),
        )
    store.conn.commit()
    return len(rows)
