"""Provisional entities from checker-filtered proposal chains (replan WP5).

Why (measured, replan ITER2_PLAN WP5): the WP2 hybrid attaches a pronoun only to a Self that EGIS already made from
a name, so every f-coref chain about an unnamed person or a described one ("the old man ... he ... him") is dropped.
On LitBank (80 docs) raw f-coref reaches LEA 53.3 at 76.1% linked coverage; the best hybrid reaches 34.1 at 43.8%.

Mechanism. An f-coref cluster none of whose spans overlaps a Self-linked mention (a "chain with no EGIS Self") is
checked and, if it survives, recorded as a `NEW_ENTITY` hypothesis (subject = the chain, candidate = the would-be
provisional Self). Above `min_p` the hypothesis is promoted through `Store.promote_hypothesis`: the writer creates a
`Self(status=PROVISIONAL)` scoped to its chapter (the chapter is in the id and the notes) and links the chain's
mentions to it with `ResolutionMethod.PROPOSAL_CHAIN` -- pronouns, nominals and descriptions alike. Spans that have no
detected mention are created as GENERIC_DESCRIPTOR mentions (detector `proposal_chain`) so they can be retracted.

Checker (`violations`, a chain with any is recorded as REJECTED and never promoted): mixed pronoun gender (or
pronoun gender against an honorific), mixed grammatical number, an impersonal pronoun ("it"), a first- and a
second-person pronoun inside one quote (speaker vs addressee are different people), a span on a non-person mention,
and no person evidence at all (no gendered / first / second / plural pronoun and no honorific): f-coref also chains
houses and ideas, and LitBank scores people only, so such a chain would be pure precision loss.
Chains are rejected rather than split when they clash: a split piece would keep the nominals that cannot be
assigned to a side, which is where the 2-person chains in the dev data came from.

Cross-chapter merging (`merge_provisional_by_designation`): two provisional Selves from different chapters merge only
when they share a normalised *name-like* designation, the designation is confirmed by at least two independent
contexts through the existing alias firewall (`resolve.evidence.is_alias_firewall_confirmed`), they do not
contradict in gender/number and there is no cannot_link. A shared description ("the old man") never merges
(non-negotiable 1: no clustering by surface; non-negotiable 9).

Never touches `alias_binding`, never merges into a CONFIRMED Self. `retract_provisional_chains` undoes everything:
created mentions are deleted, re-used mentions return to unresolved, the Self rows are removed and the promoted
hypotheses go back to ACTIVE. Off by default: `Settings.provisional_chain_entities`.
"""

from __future__ import annotations

import bisect
import collections
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from echotales.core.enums import (
    AliasType,
    EntityStatus,
    HypothesisStatus,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import DiscoursePosition, Mention, Self
from echotales.core.representation import Hypothesis
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import (
    _FEMALE,
    _FIRST,
    _MALE,
    _QUOTE_RE,
    _SECOND,
    _gender_of_surface,
)
from echotales.pipeline.anaphora.fcoref_evidence import _story_block_layout
from echotales.pipeline.anaphora.proposal_checker import Cluster, _overlaps, _upsert
from echotales.pipeline.anaphora.speaker_model import resolve_model
from echotales.pipeline.resolve.evidence import (
    count_independent_contexts,
    is_alias_firewall_confirmed,
)

KIND = "NEW_ENTITY"
METHOD = ResolutionMethod.PROPOSAL_CHAIN
PLURAL = frozenset({"they", "them", "their", "theirs", "themselves", "we", "us", "our", "ours", "ourselves"})
IMPERSONAL = frozenset({"it", "its", "itself"})
PERSON_PRONOUNS = _MALE | _FEMALE | _FIRST | _SECOND | PLURAL
SINGULAR = _MALE | _FEMALE | _FIRST
_PERSON_LABELS = (None, "", "character", "person")
FEATURES = (
    "log_spans", "n_pron", "frac_pron", "n_gendered", "n_nominal", "n_name_like", "has_honorific", "has_first",
    "has_second", "in_quote_frac", "log_spread", "frac_reused", "mean_len", "plural", "n_distinct_text",
)


@dataclass(slots=True)
class ChainCandidate:
    chapter: float
    cluster: int
    spans: list[tuple[int, int]]
    texts: list[str]
    mention_ids: list[str | None]  # the detected mention a span overlaps, None -> will be created
    feats: dict[str, float]
    violations: list[str] = field(default_factory=list)
    gender: str | None = None
    plural: bool = False
    label: str = ""

    @property
    def id(self) -> str:
        return f"chain:{_ch(self.chapter)}:{self.cluster}"


@dataclass(slots=True)
class ChainReport:
    clusters: int = 0
    mapped_to_self: int = 0
    candidates: int = 0
    rejected: int = 0
    violations: dict[str, int] = field(default_factory=dict)
    promoted: int = 0
    mentions_linked: int = 0
    mentions_created: int = 0


def _ch(c: float) -> str:
    return str(int(c)) if float(c).is_integer() else str(c)


def build_chain_candidates(
    store: Store, novel_id: str, clusters_by_ch: dict[float, Sequence[Cluster]], *, chapters: Sequence[float] | None = None
) -> tuple[list[ChainCandidate], ChainReport]:
    """Checked candidates for every f-coref cluster that no Self-linked mention overlaps."""
    if chapters is None:
        chapters = [float(r["number"]) for r in store.conn.execute("SELECT number FROM chapter WHERE novel_id=? ORDER BY number", (novel_id,))]
    out: list[ChainCandidate] = []
    rep = ChainReport()
    for c in chapters:
        obj = store.get_chapter(novel_id, c)
        if obj is None:
            continue
        text, ranges = _story_block_layout(obj.blocks)
        block_start = {bi: s for s, _e, bi in ranges}
        ms = []  # (pos, end, mention)
        for m in store.get_mentions(novel_id, c):
            a = block_start.get(m.block_index or 0, 0) + m.offset
            ms.append((a, a + len(m.text), m))
        ms.sort(key=lambda t: (t[0], t[1]))
        starts = [t[0] for t in ms]
        max_len = max((t[1] - t[0] for t in ms), default=0)
        quotes = [(q.start(), q.end()) for q in _QUOTE_RE.finditer(text)]
        for ci, cl in enumerate(clusters_by_ch.get(float(c), ())):
            rep.clusters += 1
            mapped = False
            hit: list[Mention | None] = []
            for span in cl:
                lo = bisect.bisect_left(starts, span[0] - max_len - 1)
                found = None
                for a, b, m in ms[lo:]:
                    if a >= span[1]:
                        break
                    if _overlaps(span, (a, b)):
                        found = m
                        break
                if found is not None and found.target_id and found.method is not METHOD:
                    mapped = True
                    break
                hit.append(found)
            if mapped:
                rep.mapped_to_self += 1
                continue
            texts = [text[a:b] for a, b in cl]
            cand = _candidate(c, ci, cl, texts, hit, quotes)
            rep.candidates += 1
            if cand.violations:
                rep.rejected += 1
                for v in cand.violations:
                    rep.violations[v] = rep.violations.get(v, 0) + 1
            out.append(cand)
    return out, rep


def _candidate(c: float, ci: int, cl: Cluster, texts: list[str], hit: list[Mention | None], quotes: list[tuple[int, int]]) -> ChainCandidate:
    low = [t.casefold().strip() for t in texts]
    pron = [t for t in low if t in PERSON_PRONOUNS or t in IMPERSONAL]
    genders = {"m" if t in _MALE else "f" for t in low if t in _MALE or t in _FEMALE}
    hon = {g for t in texts if (g := _gender_of_surface(t))}
    name_like = [t for t, lw in zip(texts, low, strict=True) if lw not in PERSON_PRONOUNS | IMPERSONAL and t[:1].isupper() and not lw.startswith(("the ", "a ", "an "))]
    plural = any(t in PLURAL for t in low)
    singular = any(t in SINGULAR for t in low)
    first_q: set[int] = set()
    second_q: set[int] = set()
    in_quote = 0
    for (a, _b), t in zip(cl, low, strict=True):
        qi = next((i for i, (qa, qb) in enumerate(quotes) if qa <= a < qb), None)
        if qi is None:
            continue
        in_quote += 1
        if t in _FIRST:
            first_q.add(qi)
        elif t in _SECOND:
            second_q.add(qi)
    viol: list[str] = []
    if len(genders | hon) > 1:
        viol.append("mixed_gender")
    if plural and singular:
        viol.append("mixed_number")
    if any(t in IMPERSONAL for t in low):
        viol.append("impersonal_pronoun")
    if first_q & second_q:
        viol.append("speaker_addressee_in_one_quote")
    if any(m is not None and m.entity_label not in _PERSON_LABELS for m in hit):
        viol.append("non_person_mention")
    if not (any(t in PERSON_PRONOUNS for t in low) or hon):
        viol.append("no_person_evidence")
    spread = cl[-1][0] - cl[0][0] if cl else 0
    n = len(cl)
    feats = {
        "log_spans": n**0.5,
        "n_pron": float(len(pron)),
        "frac_pron": len(pron) / n,
        "n_gendered": float(sum(1 for t in low if t in _MALE or t in _FEMALE)),
        "n_nominal": float(sum(1 for t in low if t not in PERSON_PRONOUNS | IMPERSONAL) - len(name_like)),
        "n_name_like": float(len(name_like)),
        "has_honorific": float(bool(hon)),
        "has_first": float(any(t in _FIRST for t in low)),
        "has_second": float(any(t in _SECOND for t in low)),
        "in_quote_frac": in_quote / n,
        "log_spread": float(spread) ** 0.25,
        "frac_reused": sum(1 for m in hit if m is not None) / n,
        "mean_len": sum(len(t) for t in texts) / n,
        "plural": float(plural),
        "n_distinct_text": float(len(set(low))),
    }
    label = max(name_like, key=len) if name_like else next((t for t in texts if t.casefold() not in PERSON_PRONOUNS), texts[0])
    return ChainCandidate(
        chapter=float(c), cluster=ci, spans=list(cl), texts=texts, mention_ids=[m.id if m else None for m in hit],
        feats=feats, violations=viol, gender=next(iter(genders | hon)) if len(genders | hon) == 1 else None, plural=plural, label=label,
    )


def provisional_id(novel_id: str, cand: ChainCandidate) -> str:
    return f"{novel_id}:prov:{_ch(cand.chapter)}:{cand.cluster}"


def apply_chains(store: Store, novel_id: str, cands: Sequence[ChainCandidate], scorer: Any, *, min_p: float) -> ChainReport:
    """Record every candidate as a NEW_ENTITY hypothesis; promote those with p >= min_p that passed the checker."""
    rep = ChainReport(candidates=len(cands))
    layouts: dict[float, tuple[dict[int, int], list[tuple[int, int, int]], list]] = {}
    for cand in cands:
        at = DiscoursePosition(chapter=int(cand.chapter), offset=cand.spans[0][0])
        pid = provisional_id(novel_id, cand)
        hid = f"hyp:{cand.id}:{pid}"
        if cand.violations:
            rep.rejected += 1
            for v in cand.violations:
                rep.violations[v] = rep.violations.get(v, 0) + 1
            _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=cand.id, candidate_id=pid, score=0.0,
                                      status=HypothesisStatus.REJECTED, support=[f"fcoref:{_ch(cand.chapter)}:{cand.cluster}"], contradict=cand.violations, created_pos=at))
            continue
        model = resolve_model(scorer, cand.chapter)
        p = model.prob(cand.feats)
        _upsert(store, Hypothesis(id=hid, novel_id=novel_id, kind=KIND, subject_id=cand.id, candidate_id=pid, score=p,
                                  support=[f"fcoref:{_ch(cand.chapter)}:{cand.cluster}"], created_pos=at))
        if p < min_p:
            continue
        if cand.chapter not in layouts:
            obj = store.get_chapter(novel_id, cand.chapter)
            _t, ranges = _story_block_layout(obj.blocks) if obj else ("", [])
            layouts[cand.chapter] = ({bi: s for s, _e, bi in ranges}, ranges, store.get_segments(novel_id, cand.chapter))

        def writer(h: Hypothesis, cand=cand, pid=pid, p=p) -> str:
            made, linked = _write_chain(store, novel_id, cand, pid, p, h.id, layouts[cand.chapter])
            rep.mentions_created += made
            rep.mentions_linked += linked
            return pid

        store.promote_hypothesis(hid, writer, at)
        rep.promoted += 1
    store.conn.commit()
    return rep


def _write_chain(store: Store, novel_id: str, cand: ChainCandidate, pid: str, p: float, hid: str, layout: tuple) -> tuple[int, int]:
    block_start, ranges, segments = layout
    notes = f"provisional-chain chapter={_ch(cand.chapter)} cluster={cand.cluster} gender={cand.gender or '?'} plural={int(cand.plural)}"
    store.add_self(Self(id=pid, novel_id=novel_id, canonical_label=cand.label, first_attested_pos=DiscoursePosition(chapter=int(cand.chapter), offset=cand.spans[0][0]),
                        notes=notes, kind=TargetKind.SELF, status=EntityStatus.PROVISIONAL))
    ev = json.dumps({"rule": "proposal_chain", "chain": cand.id, "chain_self": pid, "p": round(p, 4), "hypothesis": hid}, sort_keys=True)
    made = linked = 0
    seen: set[str] = set()
    for i, ((a, b), text, mid) in enumerate(zip(cand.spans, cand.texts, cand.mention_ids, strict=True)):
        if mid is not None:
            if mid in seen:
                continue
            seen.add(mid)
            store.conn.execute(
                "UPDATE mention SET target_kind=?, target_id=?, local_group_id=?, confidence=?, method=?, evidence_json=? WHERE id=?",
                (TargetKind.SELF.value, pid, pid, round(p, 4), METHOD.value, ev, mid),
            )
            linked += 1
            continue
        bi = next((bi for s, e, bi in ranges if s <= a and b <= e), None)
        if bi is None:
            continue  # spans a block break
        seg = next((s.id for s in segments if s.offset_from <= bi <= s.offset_to), segments[0].id if segments else "")
        store.add_mentions([Mention(
            id=f"{pid}:m{i}", novel_id=novel_id, segment_id=seg, chapter=cand.chapter, offset=a - block_start[bi], text=text,
            alias_type=AliasType.GENERIC_DESCRIPTOR, span_type=SpanType.NARRATION_ACTION, reference_mode=ReferenceMode.PRESENT,
            target_kind=TargetKind.SELF, target_id=pid, local_group_id=pid, confidence=round(p, 4), method=METHOD, block_index=bi,
            entity_label="character", end_offset=a - block_start[bi] + len(text), detector="proposal_chain", evidence_json=ev,
        )])
        made += 1
    return made, linked


def retract_provisional_chains(store: Store, novel_id: str, *, chapters: list[float] | None = None) -> int:
    """Undo chain links: created mentions deleted, re-used ones unresolved, orphaned provisional Selves removed."""
    sql = "SELECT id, chapter, evidence_json, detector FROM mention WHERE novel_id=? AND method=?"
    args: list = [novel_id, METHOD.value]
    if chapters is not None:
        sql += f" AND chapter IN ({','.join('?' for _ in chapters)})"
        args += list(chapters)
    rows = store.conn.execute(sql, args).fetchall()
    selves: set[str] = set()
    for r in rows:
        ev = json.loads(r["evidence_json"] or "{}")
        selves.add(ev.get("chain_self", ""))
        if ev.get("hypothesis"):
            store.set_hypothesis_status(ev["hypothesis"], HypothesisStatus.ACTIVE)
        store.conn.execute("DELETE FROM projection_support WHERE hypothesis_id=?", (ev.get("hypothesis", ""),))
        if r["detector"] == "proposal_chain":
            store.conn.execute("DELETE FROM mention WHERE id=?", (r["id"],))
        else:
            store.conn.execute(
                "UPDATE mention SET target_kind=NULL, target_id=NULL, local_group_id=NULL, method=NULL, evidence_json=NULL WHERE id=?",
                (r["id"],),
            )
    for sid in selves:
        left = store.conn.execute("SELECT count(*) FROM mention WHERE target_id=? OR local_group_id=?", (sid, sid)).fetchone()[0]
        if sid and not left:
            store.conn.execute("DELETE FROM self_entity WHERE id=? AND status IN (?,?)", (sid, EntityStatus.PROVISIONAL.value, EntityStatus.MERGED.value))
    # A survivor whose absorbed Selves are all gone keeps no dangling merged_into pointer.
    store.conn.execute("UPDATE self_entity SET merged_into=NULL, status=? WHERE novel_id=? AND status=? AND merged_into IS NOT NULL AND merged_into NOT IN (SELECT id FROM self_entity)",
                       (EntityStatus.PROVISIONAL.value, novel_id, EntityStatus.MERGED.value))
    store.conn.commit()
    return len(rows)


_NAME_RE = re.compile(r"^(?:mr|mrs|miss|ms|sir|lady|lord|dr|madam|madame)\.?\s+", re.I)


def _designation(text: str) -> str | None:
    """Normalised name-like surface of a chain mention, or None (pronoun, description, bare honorific)."""
    t = text.strip()
    if not t or not t[0].isupper() or t.casefold() in PERSON_PRONOUNS | IMPERSONAL or t.casefold().startswith(("the ", "a ", "an ")):
        return None
    core = _NAME_RE.sub("", t).strip(" .,;:!?\"'")
    return core.casefold() if len(core) >= 3 and core[:1].isalpha() else None


def merge_provisional_by_designation(store: Store, novel_id: str, *, min_confirmations: int = 2) -> int:
    """Merge provisional Selves of different chapters that share a firewall-confirmed name-like designation.

    Returns the number of Selves absorbed. The absorbed Self keeps its row (status MERGED, merged_into) and its
    mentions are re-targeted; `local_group_id` and the evidence keep the original chain Self so retract can undo it.
    """
    rows = store.conn.execute(
        "SELECT m.id, m.chapter, m.segment_id, m.text, m.local_group_id AS grp, m.target_id AS tgt FROM mention m"
        " JOIN self_entity s ON s.id = m.target_id WHERE m.novel_id=? AND m.method=? AND s.status=?",
        (novel_id, METHOD.value, EntityStatus.PROVISIONAL.value),
    ).fetchall()
    by_key: dict[str, list] = collections.defaultdict(list)
    for r in rows:
        k = _designation(r["text"])
        if k:
            by_key[k].append(r)
    meta = {r["id"]: r["notes"] for r in store.conn.execute("SELECT id, notes FROM self_entity WHERE novel_id=? AND status=?", (novel_id, EntityStatus.PROVISIONAL.value))}
    first_ch = {r["id"]: r["first_chapter"] for r in store.conn.execute("SELECT id, first_chapter FROM self_entity WHERE novel_id=?", (novel_id,))}
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    def compatible(a: str, b: str) -> bool:
        ga, gb = _note(meta[a], "gender"), _note(meta[b], "gender")
        if ga != "?" and gb != "?" and ga != gb:
            return False
        if _note(meta[a], "plural") != _note(meta[b], "plural"):
            return False
        return not store.is_cannot_link(novel_id, a, b)

    for _k, rs in sorted(by_key.items()):
        selves = sorted({r["tgt"] for r in rs}, key=lambda s: (first_ch.get(s, 0), s))
        chapters = {r["chapter"] for r in rs}
        if len(selves) < 2 or len(chapters) < 2:
            continue
        if not is_alias_firewall_confirmed(count_independent_contexts([(r["chapter"], r["segment_id"]) for r in rs]), min_confirmations=min_confirmations):
            continue
        survivor = selves[0]
        for s in selves[1:]:
            if find(s) != find(survivor) and first_ch.get(s) != first_ch.get(survivor) and compatible(survivor, s):
                parent[find(s)] = find(survivor)
    absorbed = 0
    for s in list(parent):
        root = find(s)
        if root == s:
            continue
        store.conn.execute("UPDATE mention SET target_id=? WHERE novel_id=? AND method=? AND target_id=?", (root, novel_id, METHOD.value, s))
        store.conn.execute("UPDATE self_entity SET status=?, merged_into=? WHERE id=?", (EntityStatus.MERGED.value, root, s))
        absorbed += 1
    store.conn.commit()
    return absorbed


def _note(notes: str, key: str) -> str:
    m = re.search(rf"\b{key}=(\S+)", notes or "")
    return m.group(1) if m else "?"

