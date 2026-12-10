"""WP15 / R030: argument accuracy of knowledge/events.py on MAVEN-Arg validation (Wikipedia, non-fiction domain), CPU only.

    python scripts/eval/maven_arg_eval.py            # writes data/eval/replan/maven_arg_eval.json

The mapping below was committed BEFORE the first scoring run; the extractor is not modified or tuned (no DEV/EVAL split
is needed: nothing is fitted). MAVEN-Arg test labels are withheld, so the official validation split is the gold.
Data: data/external/maven_arg/validation.jsonl (mneb conversion of the official valid split; CC BY-SA 4.0 per the paper).

Protocol. For every gold event whose MAVEN type is in MAPPING, anchor on the gold trigger (our token start inside the
gold trigger span, our candidate class in the mapped class set). The extractor sees only the document text and
gold-free mentions (spaCy noun chunks), so mention detection is part of what is measured. Headline = role-aware
precision of the extractor's mention-bound arguments over triggers it found: a predicted argument is correct iff its
span contains or is contained by a gold span of a role mapped to the predicted role. Also reported: role-agnostic
precision, recall over mapped gold roles, trigger hit rate, end-to-end recall (missed triggers count as misses).
Predicted roles with no counterpart in the type's mapping are excluded from precision and counted separately.
Literal (unbound) arguments are not participants and are not scored.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
for p in ("packages/core/src", "packages/pipeline/src"):
    sys.path.insert(0, str(ROOT / p))

DATA = ROOT / "data/external/maven_arg/validation.jsonl"
OUT = ROOT / "data/eval/replan/maven_arg_eval.json"
LABEL = "MAVEN-Arg validation (Wikipedia), non-fiction domain; not fiction"

# MAVEN type -> (our event classes, {MAVEN role -> our roles accepted}); declared before scoring
LOC = {"Location": {"location"}}
MAPPING: dict[str, tuple[set[str], dict[str, set[str]]]] = {
    "Motion": ({"movement"}, {"Agent": {"agent"}, "Location_final": {"goal"}, "Location_original": {"source"}} | LOC),
    "Traveling": ({"movement"}, {"Agent": {"agent"}, "Location": {"location", "goal"}}),
    "Arriving": ({"movement"}, {"Agent": {"agent"}, "Location": {"location", "goal"}}),
    "Departing": ({"movement"}, {"Agent": {"agent"}, "Location_original": {"source"}, "Location_final": {"goal"}}),
    "Giving": ({"transfer"}, {"Giver": {"agent"}, "Recipient": {"recipient"}, "Content": {"patient"}} | LOC),
    "Sending": ({"transfer"}, {"Sender": {"agent"}, "Destination": {"recipient", "goal"}, "Content": {"patient"}, "Origin": {"source"}}),
    "Bringing": ({"transfer"}, {"Agent": {"agent"}, "Patient": {"patient"}, "Destination": {"goal", "recipient"}}),
    "Getting": ({"transfer"}, {"Agent": {"agent"}, "Patient": {"patient"}, "Content": {"patient"}} | LOC),
    "Statement": ({"communication"}, {"Speaker": {"agent"}, "Message": {"patient"}} | LOC),
    "Communication": ({"communication"}, {"Communicator": {"agent"}, "Message": {"patient"}} | LOC),
    "Expressing_publicly": ({"communication"}, {"Agent": {"agent"}, "Message": {"patient"}} | LOC),
    "Request": ({"communication"}, {"Agent": {"agent"}, "Patient": {"recipient", "patient"}}),
    "Attack": ({"combat_contact"}, {"Agent": {"agent"}, "Patient": {"patient"}} | LOC),
    "Killing": ({"combat_contact", "death_life_state"}, {"Killer": {"agent"}, "Victim": {"patient"}, "Instrument": {"instrument"}} | LOC),
    "Bodily_harm": ({"combat_contact"}, {"Agent": {"agent"}, "Patient": {"patient"}} | LOC),
    "Death": ({"death_life_state"}, {"Agent": {"agent", "patient"}} | LOC),
    "Becoming": ({"transformation"}, {"Agent": {"agent"}} | LOC),
    "Destroying": ({"transformation"}, {"Agent": {"agent"}, "Patient": {"patient"}} | LOC),
    "Name_conferral": ({"role_office_change"}, {"Agent": {"agent"}, "Patient": {"patient"}}),
    "Hold": ({"possession_ownership"}, {"Agent": {"agent"}, "Content": {"patient"}} | LOC),
}


def overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """Containment either way: tolerant of noun-chunk vs annotator span edges, not of a different phrase."""
    return (a[0] >= b[0] and a[1] <= b[1]) or (b[0] >= a[0] and b[1] <= a[1])


def score_event(cands: list, gold_args: list[dict], roles: dict[str, set[str]]) -> dict:
    """cands: EventCandidate objects for one trigger, `spans` maps mention id -> (start, end). Pure, unit-tested."""
    ours = set().union(*roles.values())
    tp = fp = agn_tp = unscorable = 0
    gold_hit = [False] * len(gold_args)
    for c, spans in cands:
        for a in c.args:
            if not a.mention_id:
                continue
            sp = spans[a.mention_id]
            if a.role not in ours:
                unscorable += 1
                continue
            ok = any(overlaps(sp, (g["start"], g["end"])) and a.role in roles.get(g["role"], ()) for g in gold_args)
            anyok = any(overlaps(sp, (g["start"], g["end"])) for g in gold_args)
            tp += ok
            fp += not ok
            agn_tp += anyok
        for k, g in enumerate(gold_args):
            if g["role"] in roles and any(
                a.mention_id and a.role in roles[g["role"]] and overlaps(spans[a.mention_id], (g["start"], g["end"])) for a in c.args
            ):
                gold_hit[k] = True
    gold_scoped = [k for k, g in enumerate(gold_args) if g["role"] in roles]
    return {"tp": tp, "fp": fp, "agnostic_tp": agn_tp, "unscorable": unscorable, "gold_scoped": len(gold_scoped), "gold_hit": sum(gold_hit[k] for k in gold_scoped)}


def main() -> None:
    from echotales.pipeline.knowledge.events import extract_block_events, load_nlp

    nlp = load_nlp()
    tot: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for line in DATA.open():
        rec = json.loads(line)
        doc = nlp(rec["input"])
        chunks = list(doc.noun_chunks)
        spans, mentions = {}, []
        for k, nc in enumerate(chunks):
            mid = f"m{k}"
            spans[mid] = (nc.start_char, nc.end_char)
            mentions.append(SimpleNamespace(id=mid, offset=nc.start_char, end_offset=nc.end_char, text=nc.text))
        cands = extract_block_events(doc, mentions)
        by_tok: dict[int, list] = collections.defaultdict(list)
        for c in cands:
            by_tok[c.char].append(c)
        for typ, evs in rec["output"]["json_structures"].items():
            if typ not in MAPPING:
                continue
            classes, roles = MAPPING[typ]
            for ev in evs:
                t = ev["trigger"]
                found = [c for ch in range(t["start"], t["end"]) for c in by_tok.get(ch, []) if c.event_class in classes]
                n = tot[typ]
                n["events"] += 1
                n["gold_args_scoped"] += sum(g["role"] in roles for g in ev["arguments"])
                if not found:
                    continue
                n["triggers_found"] += 1
                s = score_event([(c, spans) for c in found], ev["arguments"], roles)
                for k, v in s.items():
                    n[k] += v
    keys = ["events", "triggers_found", "tp", "fp", "agnostic_tp", "unscorable", "gold_scoped", "gold_hit", "gold_args_scoped"]
    allc = collections.Counter()
    for c in tot.values():
        allc.update(c)

    def summ(c: collections.Counter) -> dict:
        pr = c["tp"] + c["fp"]
        return {**{k: c[k] for k in keys},
                "trigger_hit_rate": round(c["triggers_found"] / max(1, c["events"]), 4),
                "arg_precision_role_aware": round(c["tp"] / max(1, pr), 4), "arg_precision_role_agnostic": round(c["agnostic_tp"] / max(1, pr), 4),
                "arg_recall_given_trigger": round(c["gold_hit"] / max(1, c["gold_scoped"]), 4),
                "arg_recall_end_to_end": round(c["gold_hit"] / max(1, c["gold_args_scoped"]), 4)}

    out = {"label": LABEL, "requirement": "R030", "gold": "MAVEN-Arg official validation split, 710 docs", "extractor": "pipeline/knowledge/events.py (spacy-event-rules v1), unmodified",
           "mentions": "gold-free spaCy noun chunks", "mapping_types": sorted(MAPPING), "overall": summ(allc), "by_type": {t: summ(c) for t, c in sorted(tot.items())},
           "gate": "headline arg_precision_role_aware >= 0.90", "r030_verdict": None}
    out["r030_verdict"] = "verified" if out["overall"]["arg_precision_role_aware"] >= 0.90 else "failed_gate"
    OUT.write_text(json.dumps(out, indent=1))
    print(json.dumps(out["overall"], indent=1), out["r030_verdict"])


if __name__ == "__main__":
    main()
