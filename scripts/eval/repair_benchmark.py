"""Phase J repair benchmark: injected corruptions on synthetic mini-worlds, then corrective evidence.

    python scripts/eval/repair_benchmark.py            # writes data/eval/replan/repair_benchmark.json

Worlds are generic and use invented names. Each world holds untouched control
rows and control epistemic rows next to one corrupted chain (a wrong promoted
hypothesis, canonical rows that depend on it, and a revived alternative). The
revelation is applied two ways on identical copies: `apply_revelation` (repair
by dependency) and a full-rebuild baseline (retract every canonical row and
re-project everything from the updated evidence). Truth is an oracle signature
set written next to the corruption, not read back from the repaired store.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in ("packages/core/src", "packages/pipeline/src"):
    sys.path.insert(0, str(ROOT / p))

from echotales.core.enums import (  # noqa: E402
    Attitude,
    AttributeCertainty,
    EntityStatus,
    HypothesisStatus,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval  # noqa: E402
from echotales.core.models import Attribute, DiscoursePosition, Relation, Self  # noqa: E402
from echotales.core.representation import EpistemicState, Hypothesis  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.resolve.revelation import (  # noqa: E402
    PROMOTE_MARGIN,
    PROMOTE_MIN,
    Revelation,
    RevelationKind,
    _laplace,
    _retract_ref,
    apply_revelation,
)

NID = "bench"
ALWAYS = FuzzyInterval(from_lb=0, from_ub=0, to_lb=10**6, to_ub=10**6)
SYL = ["or", "len", "va", "sk", "mi", "ra", "dun", "ek", "tho", "zi", "bel", "qua", "nor", "fen"]
CORRUPTIONS = ["merge_two_characters", "wrong_title_holder", "event_wrong_person", "false_claim_as_truth",
               "memory_in_main_timeline", "secret_to_wrong_observer"]
REVELATION_FOR = {
    "merge_two_characters": RevelationKind.FALSE_IDENTITY,
    "wrong_title_holder": RevelationKind.TITLE_HOLDER_CHANGED,
    "event_wrong_person": RevelationKind.EVENT_REINTERPRETED,
    "false_claim_as_truth": RevelationKind.CLAIM_CONTRADICTED,
    "memory_in_main_timeline": RevelationKind.FRAME_REASSIGNED,
    "secret_to_wrong_observer": RevelationKind.EVENT_REINTERPRETED,
}


def _pos(c: float) -> DiscoursePosition:
    return DiscoursePosition(chapter=c)


def _name(rng: random.Random, used: set[str]) -> str:
    while True:
        n = "".join(rng.choice(SYL) for _ in range(2)).capitalize()
        if n not in used:
            used.add(n)
            return n


class World:
    def __init__(self, rng: random.Random, corruption: str, ambiguous: bool, n_dep: int, n_ctrl: int) -> None:
        self.s = Store(":memory:")
        self.s.add_novel(NID, "T", "x", "generic")
        self.rng, self.corruption, self.ambiguous = rng, corruption, ambiguous
        self.names: set[str] = set()
        self.truth: set[tuple] = set()
        self._selves: set[str] = set()
        self.n_dep, self.n_ctrl = n_dep, n_ctrl
        self.rev: Revelation | None = None
        self.hyp_n = 0
        self.claim_id: str | None = None
        self.build()

    # -- primitives ----------------------------------------------------
    def person(self) -> str:
        n = _name(self.rng, self.names)
        self.ensure(n)
        return n

    def ensure(self, sid: str) -> None:
        if sid not in self._selves:
            self._selves.add(sid)
            self.s.add_self(Self(id=sid, novel_id=NID, canonical_label=sid, first_attested_pos=_pos(1), status=EntityStatus.CONFIRMED))

    def hyp(self, kind: str, subj: str, cand: str, *, support: int = 1, status: HypothesisStatus = HypothesisStatus.ACTIVE,
            dep: list[str] | None = None, tag: str = "") -> str:
        self.hyp_n += 1
        hid = f"h{self.hyp_n}"
        self.s.add_hypothesis(Hypothesis(id=hid, novel_id=NID, kind=kind, subject_id=subj, candidate_id=cand,
                                         score=0.5 + 0.05 * support, status=status, dependency=dep or [],
                                         support=[f"ev:{hid}:{i}" for i in range(support)], created_pos=_pos(2)))
        return hid

    def writer(self, h: Hypothesis) -> str | None:
        """The one projection function shared by build, repair and the rebuild baseline."""
        k, subj, cand = h.kind, h.subject_id, h.candidate_id
        if k == "identity":
            self.ensure(cand)
            return f"alias:{self.s.add_alias_binding(NID, _alias(subj, cand))}"
        if k in ("attr_owner", "event_actor", "knower", "claim_consequence", "claim_truth", "frame_assignment"):
            if (k == "claim_truth" and cand != "TRUE") or (k == "frame_assignment" and cand != "PRIMARY"):
                return None
            target, key, obs = {
                "attr_owner": (cand, subj, "READER"),
                "event_actor": (cand, "did:" + subj, "READER"),
                "knower": ("vault", "secret:" + subj, cand),
                "claim_consequence": ("vault", "conseq:" + subj, "READER"),
                "claim_truth": ("vault", "claim:" + subj, "READER"),
                "frame_assignment": ("vault", "event:" + subj, "READER"),
            }[k]
            self.ensure(target)
            a = Attribute(target_kind=TargetKind.SELF, target_id=target, key=key, value="v", interval=ALWAYS,
                          learned_at_pos=_pos(2), observer_id=obs, truth_status=TruthStatus.TRUE,
                          attribute_certainty=AttributeCertainty.ESTABLISHED)
            return f"attr:{self.s.add_attribute(NID, a)}"
        if k == "title_holder":
            self.ensure(cand)
            self.ensure(subj)
            return f"rel:{self.s.add_relation(NID, Relation(src_self=cand, dst_self=subj, type='HOLDS_TITLE', interval=ALWAYS, learned_at_pos=_pos(2), observer_id='READER'))}"
        raise KeyError(k)

    def project(self, hid: str) -> None:
        self.s.promote_hypothesis(hid, lambda h: self.writer(h) or f"frame:{h.id}", _pos(2))

    # -- world construction ---------------------------------------------
    def build(self) -> None:
        for i in range(self.n_ctrl):  # controls: correct rows no revelation may touch
            h = self.hyp("attr_owner", f"ctl{i}", self.person(), support=2)
            self.project(h)
        for ag in range(3):
            self.s.add_epistemic_state(NID, EpistemicState(agent_id=self.person(), attitude=Attitude.BELIEVES,
                                                           proposition_ref=f"p{ag}", learned_at=_pos(2)))
        c = self.corruption
        a, b = self.person(), self.person()
        weak = self.ambiguous
        if c == "merge_two_characters":
            wrong = self.hyp("identity", "mentionX", a, support=1)
            alt = self.hyp("identity", "mentionX", b, support=0, status=HypothesisStatus.SUPERSEDED)
            deps = [(self.hyp("attr_owner", f"fact{i}", a, dep=[wrong]),
                     self.hyp("attr_owner", f"fact{i}", b, support=1, status=HypothesisStatus.SUPERSEDED, dep=[alt]))
                    for i in range(self.n_dep)]
            self.project(wrong)
            for d, _ in deps:
                self.project(d)
            self.truth_add_alias("mentionX", b, weak)
            for i in range(self.n_dep):
                if not weak:
                    self.truth.add(("attr", b, f"fact{i}", "v", "READER"))
            self.rev = Revelation(RevelationKind.FALSE_IDENTITY, _pos(9), "ev:reveal", contradicts=[wrong], supports=[] if weak else [alt])
            if weak:  # a second, equally supported candidate: the gate must defer
                self.hyp("identity", "mentionX", self.person(), support=1, status=HypothesisStatus.SUPERSEDED)
                self.rev.supports = [alt]
        elif c == "wrong_title_holder":
            wrong = self.hyp("title_holder", "Crown", a)
            alt = self.hyp("title_holder", "Crown", b, support=0, status=HypothesisStatus.SUPERSEDED)
            deps = [self.hyp("attr_owner", f"rank{i}", a, dep=[wrong]) for i in range(self.n_dep)]
            for i in range(self.n_dep):
                self.hyp("attr_owner", f"rank{i}", b, support=1, status=HypothesisStatus.SUPERSEDED, dep=[alt])
            self.project(wrong)
            for d in deps:
                self.project(d)
            if not weak:
                self.truth.add(("rel", b, "Crown", "HOLDS_TITLE"))
                for i in range(self.n_dep):
                    self.truth.add(("attr", b, f"rank{i}", "v", "READER"))
            self.rev = Revelation(RevelationKind.TITLE_HOLDER_CHANGED, _pos(9), "ev:reveal", contradicts=[wrong], supports=[] if weak else [alt])
            if weak:
                self.hyp("title_holder", "Crown", self.person(), support=1, status=HypothesisStatus.SUPERSEDED)
                self.rev.supports = [alt]
        elif c == "event_wrong_person":
            wrong = self.hyp("event_actor", "evt", a)
            alt = self.hyp("event_actor", "evt", b, support=0, status=HypothesisStatus.SUPERSEDED)
            self.project(wrong)
            if not weak:
                self.truth.add(("attr", b, "did:evt", "v", "READER"))
            self.rev = Revelation(RevelationKind.EVENT_REINTERPRETED, _pos(9), "ev:reveal", contradicts=[wrong], supports=[alt])
            if weak:
                self.hyp("event_actor", "evt", self.person(), support=1, status=HypothesisStatus.SUPERSEDED)
        elif c == "false_claim_as_truth":
            from echotales.core.enums import Modality, ObservationKind
            from echotales.core.representation import ClaimObservation
            self.claim_id = "claim1"
            self.s.add_ledger_observation(ClaimObservation(
                id=self.claim_id, novel_id=NID, kind=ObservationKind.CLAIM, chapter_from=2, discourse_pos=_pos(2),
                predicate="said", modality=Modality.ASSERTED, extractor="bench", extractor_version="1", source_ref=a,
                applies_to=b, value="x"))
            wrong = self.hyp("claim_truth", "claim1", "TRUE")
            alt = self.hyp("claim_truth", "claim1", "FALSE", support=0, status=HypothesisStatus.SUPERSEDED)
            for i in range(self.n_dep):
                self.hyp("claim_consequence", f"fact{i}", "TRUE", dep=[wrong])
            self.project(wrong)
            for h in self.s.list_hypotheses(NID, kind="claim_consequence"):
                self.project(h.id)
            self.rev = Revelation(RevelationKind.CLAIM_CONTRADICTED, _pos(9), "ev:reveal", contradicts=[wrong], supports=[alt], claim_id=self.claim_id)
        elif c == "memory_in_main_timeline":
            wrong = self.hyp("frame_assignment", "evt", "PRIMARY")
            alt = self.hyp("frame_assignment", "evt", "MEMORY", support=0, status=HypothesisStatus.SUPERSEDED)
            for i in range(self.n_dep):
                self.hyp("claim_consequence", f"fact{i}", "TRUE", dep=[wrong])
            self.project(wrong)
            for h in self.s.list_hypotheses(NID, kind="claim_consequence"):
                self.project(h.id)
            self.rev = Revelation(RevelationKind.FRAME_REASSIGNED, _pos(9), "ev:reveal", contradicts=[wrong], supports=[alt], target_frame_type="MEMORY")
        else:  # secret_to_wrong_observer
            wrong = self.hyp("knower", "secret1", a)
            alt = self.hyp("knower", "secret1", b, support=0, status=HypothesisStatus.SUPERSEDED)
            self.project(wrong)
            if not weak:
                self.truth.add(("attr", "vault", "secret:secret1", "v", b))
            self.rev = Revelation(RevelationKind.EVENT_REINTERPRETED, _pos(9), "ev:reveal", contradicts=[wrong], supports=[alt])
            if weak:
                self.hyp("knower", "secret1", self.person(), support=1, status=HypothesisStatus.SUPERSEDED)
        # controls are correct by construction and stay in truth
        self.truth |= {s for s in self.standing() if s[2].startswith("ctl")}
        self.initial = self.standing()
        self.epi0 = self.epi()

    def truth_add_alias(self, alias: str, target: str, weak: bool) -> None:
        if not weak:
            self.truth.add(("alias", alias, target))

    # -- observation ----------------------------------------------------
    def standing(self) -> set[tuple]:
        c = self.s.conn
        out: set[tuple] = set()
        for r in c.execute("SELECT target_id,key,value,observer_id FROM attribute WHERE retracted_chapter IS NULL"):
            out.add(("attr", r["target_id"], r["key"], r["value"], r["observer_id"]))
        for r in c.execute("SELECT src_self,dst_self,type FROM relation WHERE retracted_chapter IS NULL"):
            out.add(("rel", r["src_self"], r["dst_self"], r["type"]))
        for r in c.execute("SELECT alias,target_id FROM alias_binding WHERE retracted_chapter IS NULL"):
            out.add(("alias", r["alias"], r["target_id"]))
        return out

    def epi(self) -> list[tuple]:
        return [(e.agent_id, e.proposition_ref, e.attitude.value) for e in self.s.list_epistemic_states(NID)]


def _alias(alias: str, target: str):
    from echotales.core.enums import AliasType
    from echotales.core.models import AliasBinding
    return AliasBinding(alias=alias, alias_type=AliasType.RIGID_NAME, target_kind=TargetKind.SELF, target_id=target,
                        interval=ALWAYS, learned_at_pos=_pos(2), observer_id="READER")


def _canonical_refs(w: World) -> list[str]:
    rows = w.s.conn.execute("SELECT DISTINCT canonical_ref FROM projection_support").fetchall()
    return [r["canonical_ref"] for r in rows]


def rebuild_baseline(w: World) -> tuple[int, int]:
    """Full rebuild: retract every standing canonical row, re-derive all projections from the updated evidence.

    Returns (rows touched, epistemic rows rewritten). A rebuild re-derives epistemic rows with everything else.
    """
    ev = w.rev
    live = {h.id: h for h in w.s.list_hypotheses(NID)}
    from echotales.core.dependency import DependencyIndex
    rejected = set(DependencyIndex.from_store(w.s, NID).descendants(ev.contradicts).hypotheses) | set(ev.contradicts)
    touched = 0
    for ref in _canonical_refs(w):
        _retract_ref(w.s, ref, ev.at)
        touched += 1
    if ev.claim_id:
        w.s.refute_claim(ev.claim_id, ev.at, ev.evidence_ref)
    groups: dict[tuple[str, str], list[Hypothesis]] = {}
    for h in live.values():
        if h.id in rejected:
            continue
        sup = [*h.support, ev.evidence_ref] if h.id in ev.supports else h.support
        groups.setdefault((h.kind, h.subject_id), []).append(h.model_copy(update={"support": sup, "status": HypothesisStatus.ACTIVE}))
    # Same eligibility rule as apply_revelation: a hypothesis whose cause was not re-promoted is not re-derived.
    promoted: set[str] = set()
    pending = list(groups.values())
    progress = True
    while pending and progress:
        progress = False
        for cands in list(pending):
            eligible = [c for c in cands if all(d in promoted or d not in live for d in c.dependency)]
            if not eligible and any(d in live and d not in rejected for c in cands for d in c.dependency):
                continue
            pending.remove(cands)
            progress = True
            eligible.sort(key=lambda c: (_laplace(c), c.score), reverse=True)
            if not eligible:
                continue
            best, runner = eligible[0], (_laplace(eligible[1]) if len(eligible) > 1 else 0.0)
            if _laplace(best) < PROMOTE_MIN or _laplace(best) - runner < PROMOTE_MARGIN:
                continue
            promoted.add(best.id)
            if w.writer(best) is not None:
                touched += 1
    return touched, len(w.epi0)


def measure(w: World, before: set[tuple], touched_pairs: int, secs: float, epi_changed: int) -> dict:
    after = w.standing()
    removed, added = before - after, after - before
    needed_rm, needed_add = before - w.truth, w.truth - before
    correct_changes = (removed & needed_rm) | (added & needed_add)
    total_changes = len(removed) + len(added)
    return {
        "needed_changes": len(needed_rm) + len(needed_add),
        "correct_changes": len(correct_changes),
        "total_changes": total_changes,
        "incorrect_rows_remaining": len(after - w.truth),
        "missing_rows": len(w.truth - after),
        "unnecessary_rows_changed": len((removed | added) - needed_rm - needed_add),
        "downstream_rows_touched": touched_pairs,
        "epistemic_rows_changed": epi_changed,
        "seconds": secs,
    }


def run_world(seed: int, corruption: str, ambiguous: bool) -> dict:
    rng = random.Random(seed)
    n_dep, n_ctrl = rng.randint(1, 5), rng.randint(4, 12)
    out: dict[str, dict] = {}
    for method in ("dependency_repair", "full_rebuild"):
        w = World(random.Random(seed), corruption, ambiguous, n_dep, n_ctrl)
        before = w.standing()
        t0 = time.perf_counter()
        if method == "dependency_repair":
            res = apply_revelation(w.s, NID, w.rev, writers={k: w.writer for k in
                                   ("identity", "attr_owner", "event_actor", "knower", "claim_consequence", "claim_truth", "frame_assignment", "title_holder")})
            touched = len(res.retracted_refs) + len(res.projected_refs)
            epi_changed = 0
            status = res.status
        else:
            touched, epi_changed = rebuild_baseline(w)
            status = "rebuilt"
        secs = time.perf_counter() - t0
        m = measure(w, before, touched, secs, epi_changed + sum(a != b for a, b in zip(w.epi0, w.epi(), strict=False)) if method == "dependency_repair" else epi_changed)
        m["status"] = status
        out[method] = m
    return out


def agg(rows: list[dict]) -> dict:
    need = sum(r["needed_changes"] for r in rows)
    corr = sum(r["correct_changes"] for r in rows)
    tot = sum(r["total_changes"] for r in rows)
    return {
        "worlds": len(rows),
        "repair_recall": round(corr / need, 4) if need else 1.0,
        "repair_precision": round(corr / tot, 4) if tot else 1.0,
        "worlds_fully_repaired": sum(r["incorrect_rows_remaining"] == 0 and r["missing_rows"] == 0 for r in rows),
        "downstream_rows_touched_mean": round(statistics.mean(r["downstream_rows_touched"] for r in rows), 2),
        "incorrect_rows_remaining": sum(r["incorrect_rows_remaining"] for r in rows),
        "missing_rows": sum(r["missing_rows"] for r in rows),
        "unnecessary_rows_changed": sum(r["unnecessary_rows_changed"] for r in rows),
        "epistemic_rows_changed": sum(r["epistemic_rows_changed"] for r in rows),
        "time_to_repair_ms_mean": round(1000 * statistics.mean(r["seconds"] for r in rows), 3),
    }


def main() -> None:
    per_type: dict[str, dict] = {}
    all_rows: dict[str, list[dict]] = {"dependency_repair": [], "full_rebuild": []}
    n = 30
    for ci, c in enumerate(CORRUPTIONS):
        runs = [run_world(1000 * ci + i, c, ambiguous=(i % 5 == 4)) for i in range(n)]
        per_type[c] = {m: agg([r[m] for r in runs]) for m in all_rows}
        per_type[c]["revelation_kind"] = REVELATION_FOR[c].value
        per_type[c]["deferred_worlds_dependency_repair"] = sum(r["dependency_repair"]["status"] == "deferred" for r in runs)
        for r in runs:
            for m in all_rows:
                all_rows[m].append(r[m])
    overall = {m: agg(all_rows[m]) for m in all_rows}
    gate = overall["dependency_repair"]["repair_recall"] >= 0.9 and overall["dependency_repair"]["unnecessary_rows_changed"] == 0
    report = {
        "label": "synthetic mini-worlds with invented names; 20% of worlds have weak or tied corrective evidence, where the correct behaviour is retract-and-defer",
        "gate": {"repair_recall>=0.9": overall["dependency_repair"]["repair_recall"] >= 0.9,
                 "unnecessary_rows_changed==0": overall["dependency_repair"]["unnecessary_rows_changed"] == 0, "passed": gate},
        "promotion_gate": {"min": PROMOTE_MIN, "margin": PROMOTE_MARGIN},
        "overall": overall,
        "per_corruption": per_type,
        "baseline_note": "full_rebuild retracts every canonical row and re-derives all projections and epistemic rows; rows_touched counts retracts plus re-projections",
        "worlds_per_corruption": n,
    }
    out = ROOT / "data/eval/replan/repair_benchmark.json"
    out.write_text(json.dumps(report, indent=1))
    print(json.dumps({"gate": report["gate"], "overall": overall}, indent=1))


if __name__ == "__main__":
    main()
