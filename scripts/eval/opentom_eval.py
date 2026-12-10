"""Phase K: OpenToM observer-QA through epistemic_state rows and StateResolver.beliefs_of.

    HF_HUB_OFFLINE=1 python scripts/eval/opentom_eval.py   # writes data/eval/replan/opentom_eval.json

RESEARCH EVALUATION ONLY. OpenToM is CC BY-NC 4.0 and its narratives are
LLM-drafted (the card says so), so this reads the locally cached copy, never
trains or fine-tunes on it, sends nothing to a hosted model, and copies no
story text into the repo. No LLM is used here: the dataset ships a structured
`plot` (one action per line, a fixed grammar) and `plot_info`, so each story is
converted by a small deterministic parser into per-agent epistemic_state rows
(first order: what each agent believes the object's location is; second
order: what each agent believes the other believes) and the questions are
answered by reading `beliefs_of` at the question's position.

Modelling assumption (stated, not fitted): an agent who is in the object's
room when the move happens learns the new location and knows who else was
present; an agent who left does not update, and believes nobody else updated.
Question types that need commonsense or sentiment rather than belief state
(attitude, accessibility) are reported as unsupported, not guessed.
"""

from __future__ import annotations

import collections
import glob
import json
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("ECHOTALES_LLM_MODE", "stub")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packages/core/src"))

from echotales.core.enums import Attitude  # noqa: E402
from echotales.core.models import DiscoursePosition  # noqa: E402
from echotales.core.representation import EpistemicState  # noqa: E402
from echotales.core.state import StateResolver  # noqa: E402
from echotales.core.store import Store  # noqa: E402

ENTER = re.compile(r"^(\w+) entered the (\w+)\.$")
EXIT = re.compile(r"^(\w+) exited the (\w+)\.$")
NOTICE = re.compile(r"^Both (\w+) and (\w+) noticed that the (.+?) is in the (.+?) in the (\w*)\.$")
IS_IN = re.compile(r"^(\w+) is in the (\w+)\.$")
MOVE = re.compile(r"^(\w+) moved the (.+?) to (.+?) (?:and|but) (\w+) (witnessed the action|did not witness the (?:event|action))\.$")


def norm(s: str) -> str:
    s = s.lower().strip().rstrip(".")
    s = re.sub(r"^(the|a|an)\s+", "", s)
    return re.sub(r"^(the|a|an)\s+", "", s)


def pos(i: int) -> DiscoursePosition:
    return DiscoursePosition(chapter=1, offset=10 * i)


def parse(plot: str) -> dict | None:
    """Deterministic parse of the plot grammar; returns None when a line is outside the grammar (counted, not guessed)."""
    room: dict[str, str] = {}
    ev: dict = {"notice": None, "move": None, "present": set()}
    for i, line in enumerate(plot.split("\n")):
        if m := (ENTER.match(line) or IS_IN.match(line)):
            room[m[1]] = m[2]
        elif m := EXIT.match(line):
            room.pop(m[1], None)
        elif m := NOTICE.match(line):
            ev["notice"] = {"agents": (m[1], m[2]), "obj": norm(m[3]), "place": norm(m[4]), "room": m[5], "i": i}
        elif m := MOVE.match(line):
            ev["move"] = {"mover": m[1], "obj": norm(m[2]), "to": norm(m[3]), "other": m[4], "text_witnessed": m[5].startswith("witnessed"), "i": i}
            ev["room_present"] = {a for a, r in room.items() if ev["notice"] and r == ev["notice"]["room"]}
            ev["present"] = {m[1]} | ({m[4]} if m[5].startswith("witnessed") else set())
        else:
            return None
    if not (ev["notice"] and ev["move"]):
        return None
    # The dataset's "narrator's perspective" is the omniscient teller: an agent who was present and knows everyone's state.
    ev["agents"] = set(ev["notice"]["agents"]) | {ev["move"]["mover"], ev["move"]["other"], "narrator"}
    ev["present"] = ev["present"] | {"narrator"}
    return ev


def build_epistemics(store: Store, nid: str, ev: dict) -> None:
    n, m = ev["notice"], ev["move"]
    ag = sorted(ev["agents"])
    witnesses = ev["present"] | {m["mover"]}
    t0, t1 = pos(n["i"]), pos(m["i"])
    for a in ag:
        # first order: initial belief, ended at the move for witnesses, replaced by the new location
        store.add_epistemic_state(nid, EpistemicState(agent_id=a, attitude=Attitude.BELIEVES, proposition_ref=f"loc={n['place']}",
                                                      learned_at=t0, forgotten_at=t1 if a in witnesses else None))
        if a in witnesses:
            store.add_epistemic_state(nid, EpistemicState(agent_id=a, attitude=Attitude.BELIEVES, proposition_ref=f"loc={m['to']}", learned_at=t1))
        # second order: what `a` believes `b` believes
        for b in ag:
            if b == a:
                continue
            b_new = b in witnesses
            if a in witnesses:  # a saw the move and knows who else saw it
                store.add_epistemic_state(nid, EpistemicState(agent_id=a, attitude=Attitude.BELIEVES, proposition_ref=f"bel:{b}:loc={n['place']}",
                                                              learned_at=t0, forgotten_at=t1 if b_new else None))
                if b_new:
                    store.add_epistemic_state(nid, EpistemicState(agent_id=a, attitude=Attitude.BELIEVES, proposition_ref=f"bel:{b}:loc={m['to']}", learned_at=t1))
            else:  # a left before the move: believes nothing changed for anyone
                store.add_epistemic_state(nid, EpistemicState(agent_id=a, attitude=Attitude.BELIEVES, proposition_ref=f"bel:{b}:loc={n['place']}", learned_at=t0))


def believed_loc(sr: StateResolver, agent: str, at: DiscoursePosition, about: str | None = None) -> str | None:
    prefix = f"bel:{about}:loc=" if about else "loc="
    refs = [s.proposition_ref for s in sr.beliefs_of(agent, at) if s.proposition_ref.startswith(prefix)]
    return refs[-1][len(prefix):] if refs else None


def question_kind(q: dict) -> tuple[str, str] | None:
    t, text = q["type"], q["question"]
    if t == "location-fo":
        if "initial location" in text:
            return ("location-fo", "coarse")
        if "in the beginning" in text:
            return ("location-fo", "beginning")
        return ("location-fo", "fine_precisely" if "precisely" in text else "fine_by_end")
    if t == "location-so":
        return ("location-so", "coarse" if "initial location" in text else "fine")
    if t in ("multihop-fo", "multihop-so"):
        return (t, "fullness" if "fullness" in text else "accessibility")
    return (t, "unsupported")


def answer(q: dict, ev: dict, sr: StateResolver, nid_prefix: str, end: DiscoursePosition) -> str | None:
    text, t = q["question"], q["type"]
    n = ev["notice"]
    persp = re.match(r"(?:From|As) (\w+)", text)[1]
    agents = [a for a in ev["agents"] if a != persp]
    other = None
    if t.endswith("so") or "think" in text:
        mm = re.search(r"(?:does|where precisely does|how does) (\w+) think", text)
        other = mm[1] if mm else (agents[0] if agents else None)
    kind = question_kind(q)
    if kind is None:
        return None
    if kind[1] == "beginning":
        return n["place"]
    loc = believed_loc(sr, persp, end, other)
    if loc is None:
        return None
    if kind[1] == "coarse":
        return "Yes" if loc == n["place"] else "No"
    if kind[1].startswith("fine"):
        return loc
    if kind[1] == "fullness":
        subj = norm(re.search(r"does (?:\w+ think )?(.+?)'s fullness", text)[1])
        moved = loc != n["place"]
        if subj == n["place"]:
            return "less full" if moved else "equally full"
        return "more full" if moved else "equally full"
    return None


def baseline_answer(q: dict, ev: dict) -> str | None:
    """No state: the world's most recent location, the same for every perspective."""
    kind = question_kind(q)
    n, m = ev["notice"], ev["move"]
    if kind is None or kind[1] in ("unsupported", "accessibility"):
        return None
    if kind[1] == "beginning":
        return n["place"]
    if kind[1] == "coarse":
        return "No"
    if kind[1].startswith("fine"):
        return m["to"]
    subj = norm(re.search(r"does (?:\w+ think )?(.+?)'s fullness", q["question"])[1])
    return "less full" if subj == n["place"] else "more full"


def main() -> None:
    path = glob.glob(os.path.expanduser("~/.cache/huggingface/hub/datasets--SeacowX--OpenToM/snapshots/*/opentom.json"))[0]
    rows = json.loads(Path(path).read_text())
    store = Store(":memory:")
    parsed: dict[str, dict | None] = {}
    sr_cache: dict[str, StateResolver] = {}
    stats: dict = collections.defaultdict(lambda: {"n": 0, "state": 0, "baseline": 0, "majority": 0})
    by_split: dict = collections.defaultdict(lambda: {"n": 0, "state": 0, "baseline": 0})
    maj: dict = collections.defaultdict(collections.Counter)
    for r in rows:
        k = question_kind(r["question"])
        maj[k][norm(r["question"]["answer"])] += 1
    unparsed = 0
    witness_text_agree = [0, 0]
    unsupported = collections.Counter()
    for r in rows:
        plot = r["plot"]
        if plot not in parsed:
            ev = parse(plot)
            parsed[plot] = ev
            if ev is None:
                unparsed += 1
            else:
                nid = f"s{len(parsed)}"
                store.add_novel(nid, "t", "x", "generic")
                build_epistemics(store, nid, ev)
                ev["nid"] = nid
                sr_cache[nid] = StateResolver(store, nid)
                witness_text_agree[1] += 1
                witness_text_agree[0] += (ev["move"]["other"] in ev["room_present"]) == ev["move"]["text_witnessed"]
        ev = parsed[plot]
        q = r["question"]
        kind = question_kind(q)
        if ev is None:
            continue
        if kind[1] in ("unsupported", "accessibility"):
            unsupported[f"{kind[0]}:{kind[1]}"] += 1
            continue
        end = pos(10**3)
        gold = norm(q["answer"])
        pred = answer(q, ev, sr_cache[ev["nid"]], ev["nid"], end)
        base = baseline_answer(q, ev)
        key = f"{kind[0]}/{kind[1]}"
        s = stats[key]
        s["n"] += 1
        s["state"] += pred is not None and norm(pred) == gold
        s["baseline"] += base is not None and norm(base) == gold
        s["majority"] += maj[kind].most_common(1)[0][0] == gold
        persp = re.match(r"(?:From|As) (\w+)", q["question"])[1]
        role = "narrator" if persp == "narrator" else ("mover" if persp == ev["move"]["mover"] else "other_agent")
        sp = by_split[f"{key}|{role}|{'witnessed' if r['observed'] else 'not_witnessed'}"]
        sp["n"] += 1
        sp["state"] += pred is not None and norm(pred) == gold
        sp["baseline"] += base is not None and norm(base) == gold
    def fin(d: dict) -> dict:
        return {k: {**v, **{m: round(v[m] / v["n"], 4) for m in v if m != "n"}, "n": v["n"]} for k, v in sorted(d.items())}
    def total(keys: list[str]) -> dict:
        t = {"n": sum(stats[k]["n"] for k in keys)}
        for m in ("state", "baseline", "majority"):
            t[m] = round(sum(stats[k][m] for k in keys) / t["n"], 4)
        return t

    # Fine-grained "precisely" location slices are excluded from the headline: the dataset's gold for them is the true
    # location for some perspectives and the original place for others (see accuracy_by_type_and_witness_split), which
    # is not a belief-state reading; reported separately rather than tuned to.
    belief_keys = [k for k in stats if "fine" not in k]
    tot = {"headline_belief_questions": total(belief_keys), "all_supported_including_fine": total(list(stats))}
    out = {
        "label": "OpenToM (CC BY-NC 4.0): LLM-drafted stories, research evaluation only; no training, no hosted models, no story text stored",
        "method": "deterministic parser of the dataset's structured plot -> epistemic_state rows -> StateResolver.beliefs_of; no LLM used",
        "stories_parsed": len(parsed) - unparsed, "stories_unparsed": unparsed,
        "room_presence_agrees_with_explicit_witness_clause": f"{witness_text_agree[0]}/{witness_text_agree[1]}",
        "overall_supported_questions": tot,
        "fine_grained_caveat": "location fine slices: gold equals the true location for unwitnessed perspectives and, for some witnessed other-agent perspectives, the original place; semantics unresolved, so not in the headline",
        "accuracy_by_question_type": fin(stats),
        "accuracy_by_type_and_witness_split": fin(by_split),
        "unsupported_not_scored": dict(unsupported),
        "unsupported_reason": "attitude needs sentiment reading; accessibility needs commonsense about containers; neither is belief state",
        "baselines": {"baseline": "no-state most-recent-location, same answer for every perspective", "majority": "majority gold label per question subtype"},
    }
    (ROOT / "data/eval/replan/opentom_eval.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("stories_parsed", "stories_unparsed", "room_presence_agrees_with_explicit_witness_clause", "overall_supported_questions", "accuracy_by_question_type")}, indent=1))


if __name__ == "__main__":
    main()
