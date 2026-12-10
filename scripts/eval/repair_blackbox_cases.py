"""Generate the 60 black-box repair cases for `repair_blackbox.py` (replan Fifth gate, R026/R110).

Written from the replan text only ("Repair by dependency", "Fifth gate", Phase J), without reading the revelation
implementation. Expected outcomes are fixed here, before any run, as: which canonical rows must be retracted, which
must be newly projected, which hypotheses must end REJECTED / stay PROMOTED, and whether earlier observer beliefs
stay untouched. Names are invented and generic on purpose.

Row naming convention shared with the runner: a promoted hypothesis writes canonical ref
``<kind>:<subject>-><candidate>``.
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "data" / "eval" / "replan" / "repair_blackbox_cases.json"


def H(i, kind, subj, cand, score, *, dep=(), sup=(), promoted=False):
    return {"id": i, "kind": kind, "subject": subj, "candidate": cand, "score": score,
            "dependency": list(dep), "support": list(sup), "promoted": promoted}


def ref(h):
    return f"{h['kind']}:{h['subject']}->{h['candidate']}"


def R(kind, chapter, ev, contradicts=(), supports=(), claim_id=None, frame=None):
    return {"kind": kind, "chapter": chapter, "evidence_ref": ev, "contradicts": list(contradicts),
            "supports": list(supports), "claim_id": claim_id, "target_frame_type": frame}


CASES: list[dict] = []


def case(cid, ctype, hyps, revs, *, retract=(), project=(), reject=(), keep_promoted=(), frames=None,
         evidence=None, beliefs=None, note=""):
    byid = {h["id"]: h for h in hyps}
    init = {ref(h) for h in hyps if h["promoted"]}
    final = set(init)
    for hid in retract:
        final.discard(ref(byid[hid]))
    for hid in project:
        final.add(ref(byid[hid]))
    CASES.append({
        "id": cid, "type": ctype, "note": note, "hypotheses": hyps, "frames": frames or {}, "evidence": evidence or {},
        "beliefs": beliefs or [], "revelations": revs,
        "expected": {"world_after": sorted(final), "world_before": sorted(init),
                     "rejected": list(reject), "stay_promoted": list(keep_promoted)},
    })


def bystanders(n, tag):
    return [H(f"by_{tag}{k}", "identity", f"bystander_{tag}{k}", f"Person{tag}{k}", 0.9, promoted=True) for k in range(n)]


# ---- six basic types x 4 variants (24) --------------------------------------------------------------------
BASIC = [
    ("identity_revelation", "identity", "IDENTITY_REVELATION", ("the masked rider", "Corvin", "Halden")),
    ("false_identity", "identity", "FALSE_IDENTITY", ("the envoy", "Lord Maren", "Tobias Quill")),
    ("title_holder_changed", "title", "TITLE_HOLDER_CHANGED", ("Warden of the East Gate", "Ilsa", "Brannoch")),
    ("claim_contradicted", "claimfact", "CLAIM_CONTRADICTED", ("the bridge is mined", "true", "false")),
    ("event_reinterpreted", "event", "EVENT_REINTERPRETED", ("the fire at the mill", "arson_by_Pell", "accident")),
    ("frame_reassigned", "event", "FRAME_REASSIGNED", ("the duel at dawn", "main_timeline", "memory_of_Orsa")),
]
for tname, hk, rk, (subj, wrong, right) in BASIC:
    t = tname
    # variant a: wrong row replaced by the right one (frame_reassigned has no replacement: it only leaves world truth)
    a = [H("h1", hk, subj, wrong, 0.9, sup=["ev1"], promoted=True), H("h2", hk, subj, right, 0.8)]
    swap = tname != "frame_reassigned"
    fr = "MEMORY" if tname == "frame_reassigned" else None
    case(f"{t}_a", t, a, [R(rk, 9, "ev9", ["h1"], ["h2"] if swap else [], frame=fr)],
         retract=["h1"], project=["h2"] if swap else [], reject=["h1"], keep_promoted=[])
    # variant b: unrelated promoted rows must not be touched
    b = a + bystanders(3, t[:3])
    case(f"{t}_b", t, b, [R(rk, 9, "ev9", ["h1"], ["h2"] if swap else [], frame=fr)],
         retract=["h1"], project=["h2"] if swap else [], reject=["h1"], keep_promoted=[x["id"] for x in b[2:]])
    # variant c: no alternative exists; retract and project nothing
    c = [H("h1", hk, subj, wrong, 0.9, sup=["ev1"], promoted=True)] + bystanders(2, t[:3] + "c")
    case(f"{t}_c", t, c, [R(rk, 9, "ev9", ["h1"], frame=fr)], retract=["h1"], reject=["h1"],
         keep_promoted=[x["id"] for x in c[1:]])
    # variant d: a downstream promoted row depends on the contradicted one; it must go too, a sibling must stay
    d = [H("h1", hk, subj, wrong, 0.9, promoted=True), H("h2", hk, subj, right, 0.8),
         H("dn1", "relation", f"{subj}_ally", "Kestrel", 0.85, dep=["h1"], promoted=True),
         H("dn2", "relation", "unrelated_pair", "Mara", 0.85, promoted=True)]
    case(f"{t}_d", t, d, [R(rk, 9, "ev9", ["h1"], ["h2"] if swap else [], frame=fr)],
         retract=["h1", "dn1"], project=["h2"] if swap else [], reject=["h1"], keep_promoted=["dn2"])

# ---- two corruptions interacting (8) ----------------------------------------------------------------------
for k in range(1, 5):  # independent corruptions, two revelations, both repaired, bystander untouched
    hs = [H("a1", "identity", f"rider{k}", "WrongA", 0.9, promoted=True), H("a2", "identity", f"rider{k}", "RightA", 0.8),
          H("b1", "title", f"Office{k}", "WrongB", 0.9, promoted=True), H("b2", "title", f"Office{k}", "RightB", 0.8),
          H("by", "identity", f"other{k}", "Soren", 0.9, promoted=True)]
    case(f"interact_independent_{k}", "interacting", hs,
         [R("IDENTITY_REVELATION", 7, "evA", ["a1"], ["a2"]), R("TITLE_HOLDER_CHANGED", 9, "evB", ["b1"], ["b2"])],
         retract=["a1", "b1"], project=["a2", "b2"], reject=["a1", "b1"], keep_promoted=["by"])
for k in range(1, 3):  # title row rests on the identity; fixing the identity must pull the title row too
    hs = [H("i1", "identity", f"stranger{k}", "WrongHolder", 0.9, promoted=True), H("i2", "identity", f"stranger{k}", "TrueHolder", 0.8),
          H("t1", "title", f"Seat{k}", "WrongHolder", 0.88, dep=["i1"], promoted=True),
          H("t_other", "title", f"Seat{k}b", "Dorrin", 0.9, promoted=True)]
    case(f"interact_chain_{k}", "interacting", hs, [R("IDENTITY_REVELATION", 8, "evI", ["i1"], ["i2"])],
         retract=["i1", "t1"], project=["i2"], reject=["i1"], keep_promoted=["t_other"])
for k in range(1, 3):  # two corruptions in one component, only one is revealed: the other row must stay
    hs = [H("x1", "identity", f"figure{k}", "FalseX", 0.9, promoted=True), H("x2", "identity", f"figure{k}", "TrueX", 0.8),
          H("y1", "event", f"raid{k}", "blamed_on_FalseX", 0.85, dep=["x1"], promoted=True),
          H("z1", "event", f"feast{k}", "hosted_by_Vell", 0.9, promoted=True)]
    case(f"interact_partial_{k}", "interacting", hs, [R("IDENTITY_REVELATION", 8, "evX", ["x1"], ["x2"])],
         retract=["x1", "y1"], project=["x2"], reject=["x1"], keep_promoted=["z1"],
         note="y1 depends on x1 so it must be retracted; z1 is unrelated")

# ---- corrective clue that is itself a false claim (8) ----------------------------------------------------
BAD = [("DREAM", None, "BELIEVED", False), ("THOUGHT", None, "BELIEVED", False), ("LETTER", 0.1, "ASSERTED", False),
       ("LEGEND", 0.1, "ASSERTED", False), ("PRIMARY", None, "SUSPECTED", False), ("PRIMARY", None, "ASSERTED", True),
       ("DOCUMENT", 0.05, "ASSERTED", False), ("PRIMARY", None, "ASSERTED", True)]
for k, (ft, rel, mod, refuted) in enumerate(BAD, 1):
    hs = [H("h1", "identity", f"visitor{k}", "RealName", 0.9, sup=["ev1"], promoted=True), H("h2", "identity", f"visitor{k}", "FalseName", 0.4)]
    case(f"false_clue_{k}", "false_corrective_clue", hs,
         [R("IDENTITY_REVELATION", 9, "evc", ["h1"], ["h2"], claim_id="evc")],
         frames={"fr": {"type": ft, "reliability": rel}},
         evidence={"evc": {"frame": "fr", "modality": mod, "refuted": refuted}},
         keep_promoted=["h1"], note="clue is unreliable (non-PRIMARY frame, low reliability, SUSPECTED, or refuted): world must not change")

# ---- revelation inside a non-PRIMARY frame must not repair world truth (8) --------------------------------
KINDS = ["IDENTITY_REVELATION", "FALSE_IDENTITY", "TITLE_HOLDER_CHANGED", "CLAIM_CONTRADICTED", "EVENT_REINTERPRETED", "FRAME_REASSIGNED"]
HK = {"IDENTITY_REVELATION": "identity", "FALSE_IDENTITY": "identity", "TITLE_HOLDER_CHANGED": "title",
      "CLAIM_CONTRADICTED": "claimfact", "EVENT_REINTERPRETED": "event", "FRAME_REASSIGNED": "event"}
FT = ["DREAM", "MEMORY", "VISION", "DIVINATION", "DIARY", "PREDICTION", "THOUGHT", "COUNTERFACTUAL"]
for k in range(8):
    rk = KINDS[k % 6]
    hs = [H("h1", HK[rk], f"matter{k}", "Original", 0.9, promoted=True), H("h2", HK[rk], f"matter{k}", "Alternative", 0.8)]
    nested = k >= 6
    frames = {"fr": {"type": FT[k], "reliability": None, "parent": "fr_outer" if nested else None}}
    if nested:
        frames["fr_outer"] = {"type": "DREAM", "reliability": None, "parent": None}
    case(f"nonprimary_{k+1}", "non_primary_revelation", hs,
         [R(rk, 9, "evc", ["h1"], ["h2"], claim_id="evc")], frames=frames,
         evidence={"evc": {"frame": "fr", "modality": "ASSERTED", "refuted": False}},
         keep_promoted=["h1"], note="the revealing statement occurs inside a non-PRIMARY frame")

# ---- title transfer with overlapping intervals (6) --------------------------------------------------------
def tt(k):
    return [H("t_early", "title", f"Warden{k}@1-10", "Ilsa", 0.9, promoted=True),
            H("t_late", "title", f"Warden{k}@8-20", "Brannoch", 0.9, promoted=True),
            H("t_before", "title", f"Warden{k}@0-1", "Old Cato", 0.9, promoted=True)]
r = lambda ids, sup=(): R("TITLE_HOLDER_CHANGED", 12, "evT", ids, sup)
hs = tt(1) + [H("t_late2", "title", "Warden1@8-20", "Dagan", 0.8)]
case("title_overlap_1", "title_overlap", hs, [r(["t_late"], ["t_late2"])], retract=["t_late"], project=["t_late2"],
     reject=["t_late"], keep_promoted=["t_early", "t_before"])
case("title_overlap_2", "title_overlap", tt(2), [r(["t_early"])], retract=["t_early"], reject=["t_early"],
     keep_promoted=["t_late", "t_before"])
hs = tt(3) + [H("t_mid", "title", "Warden3@5-9", "Nobody", 0.9, promoted=True)]
case("title_overlap_3", "title_overlap", hs, [r(["t_mid"])], retract=["t_mid"], reject=["t_mid"],
     keep_promoted=["t_early", "t_late", "t_before"])
hs = tt(4) + [H("o_late", "title", "Marshal4@8-20", "Brannoch", 0.9, promoted=True)]
case("title_overlap_4", "title_overlap", hs, [r(["t_late"])], retract=["t_late"], reject=["t_late"],
     keep_promoted=["t_early", "t_before", "o_late"], note="same holder, a different office, stays")
hs = tt(5) + [H("e2", "title", "Warden5@1-10", "Faro", 0.8), H("l2", "title", "Warden5@8-20", "Gwen", 0.8)]
case("title_overlap_5", "title_overlap", hs, [r(["t_early", "t_late"], ["e2", "l2"])], retract=["t_early", "t_late"],
     project=["e2", "l2"], reject=["t_early", "t_late"], keep_promoted=["t_before"])
hs = tt(6) + [H("t_x", "title", "Warden6@9-15", "Ilsa", 0.9, promoted=True)]
case("title_overlap_6", "title_overlap", hs, [r(["t_x"])], retract=["t_x"], reject=["t_x"],
     keep_promoted=["t_early", "t_late", "t_before"])

# ---- reveal must leave an earlier observer belief historical (6) ------------------------------------------
for k in range(6):
    rk = KINDS[k]
    hk = HK[rk]
    hs = [H("h1", hk, f"belief_topic{k}", "Believed", 0.9, promoted=True), H("h2", hk, f"belief_topic{k}", "Actual", 0.8)]
    fr = "MEMORY" if rk == "FRAME_REASSIGNED" else None
    swap = rk != "FRAME_REASSIGNED"
    beliefs = [{"agent": f"observer{k}", "attitude": "BELIEVES", "proposition_ref": ref(hs[0]), "learned_chapter": 2},
               {"agent": f"other_observer{k}", "attitude": "KNOWS", "proposition_ref": "fact:unrelated", "learned_chapter": 3}]
    case(f"observer_historical_{k+1}", "observer_historical", hs,
         [R(rk, 10, "ev10", ["h1"], ["h2"] if swap else [], frame=fr)], beliefs=beliefs,
         retract=["h1"], project=["h2"] if swap else [], reject=["h1"],
         note="the observer's BELIEVES row (learned ch2) must remain exactly as it was")

assert len(CASES) == 60, len(CASES)
OUT.write_text(json.dumps(CASES, indent=1))
print(len(CASES), "cases ->", OUT)
