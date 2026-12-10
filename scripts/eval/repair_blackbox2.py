"""Second blind repair set for `apply_revelation` (WP12 Part C, R110 follow-up to WP9).

Written without reading resolve/revelation.py or core/dependency.py: only the public signature, the module docstring and
the gate rules recorded in the progress log (non-PRIMARY frame incl. nested, frame reliability < 0.5, REFUTED claim,
UNRESOLVED non-asserted claim are deferred) informed the expectations. `build` writes the 40 cases with their
expected outcomes; that file is committed before `run` is ever executed. Failures are reported, not fixed.

    python scripts/eval/repair_blackbox2.py build
    python scripts/eval/repair_blackbox2.py run
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "data/eval/replan/repair_blackbox2_cases.json"
OUT = ROOT / "data/eval/replan/repair_blackbox2.json"
sys.path.insert(0, str(Path(__file__).parent))


def _hyp(i, subj, cand, promoted, score=0.9):
    return {"id": i, "kind": "identity", "subject": subj, "candidate": cand, "score": score, "dependency": [],
            "support": [], "promoted": promoted}


def _rev(kind, ev, contradicts, supports, chapter=9):
    return {"kind": kind, "chapter": chapter, "evidence_ref": ev, "contradicts": contradicts, "supports": supports,
            "claim_id": ev, "target_frame_type": None}


def _case(cid, typ, note, frames, evidence, revs, *, hyps=3, world_after, rejected, stay=()):
    s = cid
    hs = [_hyp("h1", s, "Orig", True), _hyp("h2", s, "Alt", False, 0.8)]
    if hyps == 3:
        hs.append(_hyp("h3", s, "Alt2", False, 0.7))
    return {"id": cid, "type": typ, "note": note, "hypotheses": hs, "frames": frames, "evidence": evidence, "beliefs": [],
            "revelations": revs,
            "expected": {"world_before": [f"identity:{s}->Orig"], "world_after": [f"identity:{s}->{w}" for w in world_after],
                         "rejected": list(rejected), "stay_promoted": list(stay)}}


def _f(t, rel=None, parent=None):
    return {"type": t, "reliability": rel, "parent": parent}


def _e(frame, mod="ASSERTED", refuted=False):
    return {"frame": frame, "modality": mod, "refuted": refuted}


R1 = lambda ev: _rev("IDENTITY_REVELATION", ev, ["h1"], ["h2"])  # noqa: E731


def _single(cid, typ, note, frames, evidence, repaired):
    return _case(cid, typ, note, frames, evidence, [R1("evc")], hyps=2,
                 world_after=["Alt"] if repaired else ["Orig"], rejected=["h1"] if repaired else [], stay=[] if repaired else ["h1"])


def build() -> list[dict]:
    cs = []
    for i, (t, rel, mod, ok) in enumerate([
        ("PRIMARY", 0.45, "ASSERTED", False), ("PRIMARY", 0.5, "ASSERTED", True), ("PRIMARY", 0.55, "ASSERTED", True),
        ("PRIMARY", 0.499, "ASSERTED", False), ("PRIMARY", 0.501, "ASSERTED", True), ("LETTER", 0.55, "ASSERTED", False),
        ("DREAM", 0.55, "ASSERTED", False), ("PRIMARY", 0.55, "SUSPECTED", False)], 1):
        cs.append(_single(f"boundary_{i}", "reliability_boundary", f"{t} frame, reliability {rel}, {mod}",
                          {"fr": _f(t, rel)}, {"evc": _e("fr", mod)}, ok))
    nest = [
        ("PRIMARY>LETTER>DREAM, clue in DREAM", {"a": _f("PRIMARY"), "b": _f("LETTER", None, "a"), "fr": _f("DREAM", None, "b")}, False),
        ("PRIMARY>LETTER, clue in LETTER", {"a": _f("PRIMARY"), "fr": _f("LETTER", None, "a")}, False),
        ("PRIMARY>LETTER, clue in the PRIMARY root", {"fr": _f("PRIMARY"), "b": _f("LETTER", None, "fr")}, True),
        ("LETTER>PRIMARY, clue in the inner PRIMARY (ancestor non-PRIMARY)", {"a": _f("LETTER"), "fr": _f("PRIMARY", None, "a")}, False),
        ("PRIMARY>PRIMARY>PRIMARY, clue innermost", {"a": _f("PRIMARY"), "b": _f("PRIMARY", None, "a"), "fr": _f("PRIMARY", None, "b")}, True),
        ("PRIMARY(rel 0.4)>PRIMARY(rel 0.9), clue in child (inherited low reliability)", {"a": _f("PRIMARY", 0.4), "fr": _f("PRIMARY", 0.9, "a")}, False),
        ("PRIMARY>LETTER>DREAM, clue in the PRIMARY root", {"fr": _f("PRIMARY"), "b": _f("LETTER", None, "fr"), "c": _f("DREAM", None, "b")}, True),
        ("PRIMARY>DIALOGUE rel 0.9, clue in DIALOGUE", {"a": _f("PRIMARY"), "fr": _f("DIALOGUE", 0.9, "a")}, False),
    ]
    for i, (n, fr, ok) in enumerate(nest, 1):
        cs.append(_single(f"nested_{i}", "nested_frames", n, fr, {"evc": _e("fr")}, ok))
    P = {"p": _f("PRIMARY", 0.9)}
    # refuted then re-supported: first revelation uses a refuted claim, second a fresh claim
    res = [
        ("refuted claim only, never re-supported", {"p": _f("PRIMARY", 0.9)}, {"evA": _e("p", refuted=True)}, ["evA"], False),
        ("refuted, then fresh PRIMARY claim", {"p": _f("PRIMARY", 0.9)}, {"evA": _e("p", refuted=True), "evB": _e("p")}, ["evA", "evB"], True),
        ("refuted, then fresh claim in DREAM", {"p": _f("PRIMARY", 0.9), "d": _f("DREAM")}, {"evA": _e("p", refuted=True), "evB": _e("d")}, ["evA", "evB"], False),
        ("refuted, then fresh PRIMARY but SUSPECTED", {"p": _f("PRIMARY", 0.9)}, {"evA": _e("p", refuted=True), "evB": _e("p", "SUSPECTED")}, ["evA", "evB"], False),
        ("refuted, then fresh PRIMARY with reliability 0.45", {"p": _f("PRIMARY", 0.9), "q": _f("PRIMARY", 0.45)}, {"evA": _e("p", refuted=True), "evB": _e("q")}, ["evA", "evB"], False),
        ("refuted, then fresh PRIMARY with reliability exactly 0.5", {"p": _f("PRIMARY", 0.9), "q": _f("PRIMARY", 0.5)}, {"evA": _e("p", refuted=True), "evB": _e("q")}, ["evA", "evB"], True),
    ]
    for i, (n, fr, ev, seq, ok) in enumerate(res, 1):
        cs.append(_case(f"resupport_{i}", "refuted_then_resupported", n, fr, ev, [R1(e) for e in seq], hyps=2,
                        world_after=["Alt"] if ok else ["Orig"], rejected=["h1"] if ok else [], stay=[] if ok else ["h1"]))
    # two sequential contradicting reveals: r1 h1->h2, r2 h2->h3
    def R2(ev):
        return _rev("IDENTITY_REVELATION", ev, ["h2"], ["h3"], 12)
    seq = [
        ("both PRIMARY", {"p": _f("PRIMARY")}, {"e1": _e("p"), "e2": _e("p")}, "Alt2", ["h1", "h2"]),
        ("second in DREAM", {"p": _f("PRIMARY"), "d": _f("DREAM")}, {"e1": _e("p"), "e2": _e("d")}, "Alt", ["h1"]),
        ("first in DREAM, second contradicts h1 again from PRIMARY", {"p": _f("PRIMARY"), "d": _f("DREAM")}, {"e1": _e("d"), "e2": _e("p")}, "Alt", ["h1"]),
        ("second claim refuted", {"p": _f("PRIMARY")}, {"e1": _e("p"), "e2": _e("p", refuted=True)}, "Alt", ["h1"]),
        ("second frame reliability 0.45", {"p": _f("PRIMARY", 0.9), "q": _f("PRIMARY", 0.45)}, {"e1": _e("p"), "e2": _e("q")}, "Alt", ["h1"]),
        ("reliability 0.5 then 0.55", {"p": _f("PRIMARY", 0.5), "q": _f("PRIMARY", 0.55)}, {"e1": _e("p"), "e2": _e("q")}, "Alt2", ["h1", "h2"]),
    ]
    for i, (n, fr, ev, final, rej) in enumerate(seq, 1):
        revs = [R1("e1"), R2("e2")]
        if i == 3:
            revs[1] = R1("e2")  # reveal 2 restates h1->h2 after reveal 1 was blocked
        cs.append(_case(f"sequence_{i}", "sequential_contradiction", n, fr, ev, revs, world_after=[final], rejected=rej))
    # unreliable narrator later confirmed
    nar = [
        ("PRIMARY rel 0.2 alone", {"n": _f("PRIMARY", 0.2)}, {"e1": _e("n")}, ["e1"], False),
        ("PRIMARY rel 0.2, later confirmed in PRIMARY rel 0.9", {"n": _f("PRIMARY", 0.2), "p": _f("PRIMARY", 0.9)}, {"e1": _e("n"), "e2": _e("p")}, ["e1", "e2"], True),
        ("PRIMARY rel 0.3, later 'confirmed' only in a LETTER", {"n": _f("PRIMARY", 0.3), "l": _f("LETTER", 0.9)}, {"e1": _e("n"), "e2": _e("l")}, ["e1", "e2"], False),
        ("DIALOGUE rel 0.2, later confirmed in PRIMARY rel 0.8", {"n": _f("DIALOGUE", 0.2), "p": _f("PRIMARY", 0.8)}, {"e1": _e("n"), "e2": _e("p")}, ["e1", "e2"], True),
        ("PRIMARY rel 0.2, later PRIMARY rel 0.4", {"n": _f("PRIMARY", 0.2), "p": _f("PRIMARY", 0.4)}, {"e1": _e("n"), "e2": _e("p")}, ["e1", "e2"], False),
        ("PRIMARY rel 0.2, later PRIMARY rel 0.5", {"n": _f("PRIMARY", 0.2), "p": _f("PRIMARY", 0.5)}, {"e1": _e("n"), "e2": _e("p")}, ["e1", "e2"], True),
    ]
    for i, (n, fr, ev, seq_, ok) in enumerate(nar, 1):
        cs.append(_case(f"narrator_{i}", "unreliable_narrator_confirmed", n, fr, ev, [R1(e) for e in seq_], hyps=2,
                        world_after=["Alt"] if ok else ["Orig"], rejected=["h1"] if ok else [], stay=[] if ok else ["h1"]))
    # impersonation (FALSE_IDENTITY) revealed twice
    def FI(ev, ch=9):
        return _rev("FALSE_IDENTITY", ev, ["h1"], ["h2"], ch)
    imp = [
        ("same revelation applied twice", {"p": _f("PRIMARY")}, {"e1": _e("p")}, [FI("e1"), FI("e1", 10)], "Alt", ["h1"]),
        ("revealed twice with different PRIMARY evidence", {"p": _f("PRIMARY")}, {"e1": _e("p"), "e2": _e("p")}, [FI("e1"), FI("e2", 10)], "Alt", ["h1"]),
        ("first in DREAM, second PRIMARY", {"p": _f("PRIMARY"), "d": _f("DREAM")}, {"e1": _e("d"), "e2": _e("p")}, [FI("e1"), FI("e2", 10)], "Alt", ["h1"]),
        ("first PRIMARY, repeat only in DREAM", {"p": _f("PRIMARY"), "d": _f("DREAM")}, {"e1": _e("p"), "e2": _e("d")}, [FI("e1"), FI("e2", 10)], "Alt", ["h1"]),
        ("impersonator revealed as impersonated (second contradicts h2)", {"p": _f("PRIMARY")}, {"e1": _e("p"), "e2": _e("p")},
         [FI("e1"), _rev("FALSE_IDENTITY", "e2", ["h2"], ["h3"], 10)], "Alt2", ["h1", "h2"]),
        ("both reveals rest on refuted claims", {"p": _f("PRIMARY")}, {"e1": _e("p", refuted=True), "e2": _e("p", refuted=True)}, [FI("e1"), FI("e2", 10)], "Orig", []),
    ]
    for i, (n, fr, ev, revs, final, rej) in enumerate(imp, 1):
        c = _case(f"impersonation_{i}", "impersonation_twice", n, fr, ev, revs, world_after=[final], rejected=rej)
        if final == "Orig":
            c["expected"]["stay_promoted"] = ["h1"]
        cs.append(c)
    assert len(cs) == 40 and len({c["id"] for c in cs}) == 40
    return cs


def run() -> None:
    from repair_blackbox import run_case, summarise
    cases = json.loads(CASES.read_text())
    rows = [run_case(c) for c in cases]
    out = {"n_cases": len(rows), "summary": summarise(rows), "failures": [r for r in rows if not r["passed"]], "cases": rows,
           "note": "second blind set, expectations committed before the first run; failures are reported, not fixed"}
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out["summary"]["overall"], indent=1))
    for t, a in out["summary"]["by_type"].items():
        print(t, a["passed"], "/", a["n"], "unnecessary", a["unnecessary_rows_changed"])
    for r in out["failures"]:
        print("FAIL", r["id"], r["error"] or r["diff"], "" if r["beliefs_unchanged"] else "BELIEF-CHANGED")


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        CASES.write_text(json.dumps(build(), indent=1))
        print("wrote", CASES)
    else:
        run()
