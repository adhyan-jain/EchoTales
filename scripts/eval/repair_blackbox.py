"""Run the black-box repair cases against `apply_revelation` (R026, R110).

The cases (repair_blackbox_cases.json) were fixed before this runner existed. This file only builds each case in a
fresh in-memory Store, calls the public API and diffs the resulting canonical rows (a plain dict standing in for the
projected state) against the pre-declared expectation. Nothing here reads the repair implementation.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from echotales.core.enums import Attitude, FrameType, HypothesisStatus, Modality
from echotales.core.models import DiscoursePosition as P
from echotales.core.models import NarrativeSegment
from echotales.core.representation import ClaimObservation, EpistemicState, Hypothesis
from echotales.core.store import Store
from echotales.pipeline.resolve import revelation as rv

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "data/eval/replan/repair_blackbox_cases.json"
OUT = ROOT / "data/eval/replan/repair_blackbox.json"


def _ref(h: dict) -> str:
    return f"{h['kind']}:{h['subject']}->{h['candidate']}"


def _beliefs(store: Store) -> list[tuple]:
    return sorted(
        (s.agent_id, s.attitude.value, s.proposition_ref, s.learned_at.chapter, s.forgotten_at.chapter if s.forgotten_at else None)
        for s in store.list_epistemic_states("n")
    )


def _ev_frame(c: dict) -> str | None:
    ev = c["evidence"].get(c["revelations"][0]["evidence_ref"])
    return c["frames"][ev["frame"]]["type"] if ev else None


def run_case(c: dict, tft_from_evidence: bool = False) -> dict:
    """`tft_from_evidence` re-encodes a frame-borne revelation through the only frame field on the public
    Revelation (target_frame_type), as a second reading of the same case."""
    s = Store(":memory:")
    s.add_novel("n", "t", "p", "a")
    world: set[str] = set()
    kinds = {h["kind"] for h in c["hypotheses"]}

    def writer(h: Hypothesis) -> str:
        r = f"{h.kind}:{h.subject_id}->{h.candidate_id}"
        world.add(r)
        return r

    def retract(r: str) -> None:
        world.discard(r)

    segs = []
    for fid, f in c["frames"].items():
        segs.append(NarrativeSegment(id=fid, novel_id="n", chapter_from=1, offset_from=0, chapter_to=30, offset_to=0,
                                     story_seq_from=1, story_seq_to=30, frame_type=FrameType(f["type"]),
                                     parent_segment_id=f.get("parent"), frame_reliability=f.get("reliability")))
    if segs:
        s.add_segments(segs)
    for oid, e in c["evidence"].items():
        s.add_ledger_observation(ClaimObservation(
            id=oid, novel_id="n", chapter_from=8, discourse_pos=P(chapter=8), frame_id=e["frame"], predicate="says",
            modality=Modality(e["modality"]), extractor="synthetic", extractor_version="1", source_ref="someone",
            applies_to="x", value="v"))
        if e.get("refuted"):
            s.refute_claim(oid, P(chapter=8.5 and 8), "synthetic refutation")
    for h in c["hypotheses"]:
        s.add_hypothesis(Hypothesis(id=h["id"], novel_id="n", kind=h["kind"], subject_id=h["subject"], candidate_id=h["candidate"],
                                    score=h["score"], support=h["support"], dependency=h["dependency"], created_pos=P(chapter=1)))
    for h in c["hypotheses"]:
        if h["promoted"]:
            s.promote_hypothesis(h["id"], writer, P(chapter=1))
    for b in c["beliefs"]:
        s.add_epistemic_state("n", EpistemicState(agent_id=b["agent"], attitude=Attitude(b["attitude"]),
                                                  proposition_ref=b["proposition_ref"], learned_at=P(chapter=b["learned_chapter"])))
    before_world, before_beliefs = set(world), _beliefs(s)
    writers = {k: writer for k in kinds}
    retractors = {k: retract for k in kinds}
    results, error = [], None
    try:
        for r in c["revelations"]:
            res = rv.apply_revelation(
                s, "n",
                rv.Revelation(kind=rv.RevelationKind(r["kind"].lower()), at=P(chapter=r["chapter"]), evidence_ref=r["evidence_ref"],
                              contradicts=r["contradicts"], supports=r["supports"], claim_id=r["claim_id"],
                              target_frame_type=r["target_frame_type"] or (_ev_frame(c) if tft_from_evidence else None)),
                writers=writers, retractors=retractors)
            results.append({"status": res.status, "reason": res.reason, "unhandled": res.unhandled_refs})
    except Exception as exc:  # a crash is a failure of the case, reported, not hidden
        error = f"{type(exc).__name__}: {exc}"
    exp = c["expected"]
    exp_final, exp_before = set(exp["world_after"]), set(exp["world_before"])
    needed = {("-", r) for r in exp_before - exp_final} | {("+", r) for r in exp_final - exp_before}
    made = {("-", r) for r in before_world - world} | {("+", r) for r in world - before_world}
    ok_ops = needed & made
    unnecessary = made - needed
    incorrect_remaining = (world ^ exp_final)
    status_ok = all(s.get_hypothesis(h).status is HypothesisStatus.REJECTED for h in exp["rejected"]) and all(
        s.get_hypothesis(h).status is HypothesisStatus.PROMOTED for h in exp["stay_promoted"])
    beliefs_ok = _beliefs(s) == before_beliefs
    passed = error is None and not incorrect_remaining and beliefs_ok and status_ok
    return {
        "id": c["id"], "type": c["type"], "passed": passed, "error": error, "results": results,
        "needed": len(needed), "made": len(made), "correct": len(ok_ops), "unnecessary_rows_changed": len(unnecessary),
        "incorrect_rows_remaining": len(incorrect_remaining), "beliefs_unchanged": beliefs_ok, "hypothesis_status_ok": status_ok,
        "diff": {"missing": sorted(exp_final - world), "extra": sorted(world - exp_final)},
    }


def summarise(rows: list[dict]) -> dict:
    def agg(rs: list[dict]) -> dict:
        made, needed, correct = (sum(r[k] for r in rs) for k in ("made", "needed", "correct"))
        return {
            "n": len(rs), "passed": sum(r["passed"] for r in rs), "pass_rate": round(sum(r["passed"] for r in rs) / len(rs), 3),
            "repair_precision": round(correct / made, 3) if made else None,
            "repair_recall": round(correct / needed, 3) if needed else None,
            "unnecessary_rows_changed": sum(r["unnecessary_rows_changed"] for r in rs),
            "incorrect_rows_remaining": sum(r["incorrect_rows_remaining"] for r in rs),
            "belief_violations": sum(not r["beliefs_unchanged"] for r in rs), "crashes": sum(bool(r["error"]) for r in rs),
        }
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["type"]].append(r)
    return {"overall": agg(rows), "by_type": {t: agg(v) for t, v in by.items()}}


def main() -> None:
    cases = json.loads(CASES.read_text())
    rows = [run_case(c) for c in cases]
    framed = [c for c in cases if c["evidence"]]
    alt_rows = [run_case(c, True) for c in framed]
    out = {"n_cases": len(rows), "summary": summarise(rows), "failures": [r for r in rows if not r["passed"]], "cases": rows,
           "encoding_b_target_frame_type": {"note": "same 16 frame/clue cases, frame also passed as Revelation.target_frame_type",
                                            "summary": summarise(alt_rows), "failures": [r for r in alt_rows if not r["passed"]]},
           "note": "precision/recall over signed row operations (retract/project) vs pre-declared expectations; null = no ops made/needed"}
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out["summary"], indent=1))
    for r in out["failures"]:
        print("FAIL", r["id"], r["error"] or r["diff"], "" if r["beliefs_unchanged"] else "BELIEF-CHANGED")


if __name__ == "__main__":
    main()
