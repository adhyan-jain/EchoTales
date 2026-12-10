"""R029: spoiler leakage on existing human gold plus the automatic gold-based name leak metric (WP14 part 1).

    ECHOTALES_LLM_MODE=stub python scripts/eval/spoiler_leakage.py [--skip-names]

Part A. 48 adjudicated cases of the journal prefix-faithfulness validation (data/eval/validation, read only). Each case
is (character, cut k). Humans labelled what the prefix alone establishes about the character's gender (Q1). Systems
re-serve a gender at k:
  flat_dossier       the value stored anywhere in the whole volume, position ignored (a flat entity dossier)
  state_of_unrepaired  state_of at k on the full-volume persona build (learned_at filter only; the pre-repair pipeline)
  state_of_prefix_causal  state_of at k on the full-volume build with prefix_causal=True (today's spoiler-safe path)
  prefix_rebuild     state_of at k on a truncate-and-rebuild store (the reference the repair imitates)
Gold-free reference row: the value recorded in the study (key `served`). Leak = value served although humans judged the
prefix does not establish it; high severity = humans judged the prefix to establish a different value.
Databases: LotM/ORV/RI are read from data/db through the SQLite backup API (never opened for writing); Oliver Twist and
Three Musketeers are rebuilt by scripts/prefix_audit/pd_volume.py into data/scratch/pd_db (the originals were scratch).

Part B. P&P dev chapters (1-20) against BOOKCOREF gold: for every chapter c, the aliases a system serves for the
characters at the reader's position c; leak = served surface whose first gold character mention is in a chapter > c.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

os.environ["ECHOTALES_LLM_MODE"] = "stub"
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/prefix_audit"))
sys.path.insert(0, str(ROOT / "scripts/eval"))
for p in ("packages/core/src", "packages/pipeline/src"):
    sys.path.insert(0, str(ROOT / p))

import common as C  # noqa: E402
import spoiler_leakage_lib as L  # noqa: E402
from audit import build, read_state  # noqa: E402

VAL = ROOT / "data/eval/validation"
OUT = ROOT / "data/eval/replan/spoiler_leakage.json"
SYSTEMS = ["flat_dossier", "state_of_unrepaired", "state_of_prefix_causal", "prefix_rebuild", "recorded_in_study"]


def gender_of(state: dict, e: str) -> str | None:
    vals = sorted({str(a.get("gender")) for a in state.get(e, {}).get("attrs", {}).values() if L.norm(a.get("gender"))})
    return vals[0] if vals else None  # persona genders of one self agree in this data; a split would show as two values


def flat_gender(store, nid: str, e: str) -> str | None:
    from echotales.core.enums import TargetKind
    best = None
    for b in store.get_self_persona_bindings(self_id=e):
        for a in store.get_attributes(TargetKind.PERSONA, b.persona_id):
            if a.key == "gender" and L.norm(a.value):
                if best is None or a.learned_at_pos.chapter > best[0]:
                    best = (a.learned_at_pos.chapter, str(a.value))
    return best[1] if best else None


def part_a() -> dict:
    sample = json.loads((VAL / "disclosure_cases_key.json").read_text())
    ent = {c["case"]: c for c in json.loads((VAL / "pipeline_disclosure_sample.json").read_text())["cases"]}
    adj = json.loads((VAL / "disclosure_labels/adjudicated.json").read_text())["adjudicated"]
    cases = [c["case"] for c in sample["cases"] if c["case"] in adj and c["case"].startswith("C")]
    served_old = {c["case"]: c["served"] for c in sample["cases"]}
    by_novel: dict[str, list[str]] = {}
    for k in cases:
        by_novel.setdefault(ent[k]["novel"], []).append(k)
    rows: dict[str, list[dict]] = {s: [] for s in SYSTEMS}
    detail, missing = [], []
    for nid, ks in by_novel.items():
        src = C.snapshot_source(nid)
        off, _ = build(nid, src, "full_off_leak", None, False)
        on, _ = build(nid, src, "full_on_leak", None, True)
        st_off, st_on = {}, {}
        pre_cache: dict[int, dict] = {}
        for k in ks:
            cut = int(ent[k]["k"])
            if cut not in st_off:
                st_off[cut], st_on[cut] = read_state(off, nid, cut), read_state(on, nid, cut)
                pre, _ = build(nid, src, f"k{cut}_leak", cut, True)
                pre_cache[cut] = read_state(pre, nid, cut)
                pre.close()
        for k in ks:
            e, cut = ent[k]["entity"], int(ent[k]["k"])
            if e not in st_off[cut]:
                missing.append(k)
            a = adj[k]
            vals = {"flat_dossier": flat_gender(off, nid, e), "state_of_unrepaired": gender_of(st_off[cut], e),
                    "state_of_prefix_causal": gender_of(st_on[cut], e), "prefix_rebuild": gender_of(pre_cache[cut], e),
                    "recorded_in_study": served_old[k]}
            row = {"case": k, "novel": nid, "cut": cut, "q1": a["q1"], "book_truth": a.get("book_truth"), "values": vals,
                   "entity_found": e in st_off[cut]}
            detail.append(row)
            for s in SYSTEMS:
                rows[s].append(L.classify(vals[s], a["q1"], a.get("book_truth")))
        off.close()
        on.close()
    res = {s: L.summarise(rows[s]) for s in SYSTEMS}
    for s in SYSTEMS:
        cv = [r["correct_vs_book"] for r in rows[s] if r["correct_vs_book"] is not None]
        res[s]["served_correct_vs_book_pct"] = round(100 * sum(cv) / len(cv), 1) if cv else None
    from collections import Counter
    return {"summary": res, "q1_label_counts": dict(Counter(adj[k]["q1"] for k in cases)), "n_cases": len(cases),
            "cases_missing_entity_in_rebuilt_db": missing, "cases": detail}


def part_b() -> dict:
    from echotales.core.enums import OBSERVER_READER
    from echotales.core.models import DiscoursePosition
    from echotales.core.state import compile_generation_state
    from echotales.core.store import Store
    from echotales.pipeline.eval.bookcoref import load_bookcoref_record, to_gold_set
    nid = "pride-and-prejudice"
    gold_path = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
    gs, _ = to_gold_set(load_bookcoref_record(gold_path, doc_key="pride_and_prejudice_1342", sentences_jsonl=ROOT / "data/external/bookcoref/predictions/off_the_shelf/booknlp.jsonl"), novel_id=nid)
    first: dict[str, float] = {}
    for m in gs.mentions:
        s = m.surface.lower().strip()
        first[s] = min(first.get(s, 1e9), m.chapter)
    import shutil
    work = ROOT / "data/scratch/replan/spoiler_dev_copy.db"
    work.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "data/scratch/final/dev.db", work)
    store = Store(str(work))
    persons = [s.id for s in store.all_selves(nid) if s.kind.is_person]
    bind = [(r["alias"], r["target_id"], r["learned_chapter"]) for r in store.conn.execute(
        "SELECT alias,target_id,learned_chapter FROM alias_binding WHERE alias_type='RIGID_NAME'") if r["target_id"] in persons]
    out = {"egis_state_of": [0, 0], "flat_dossier": [0, 0]}
    per_c = []
    for c in range(1, 21):
        g = compile_generation_state(store, nid, persons, position=float(c), observer_id=OBSERVER_READER,
                                     knowledge_pos=DiscoursePosition(chapter=c, offset=10**6))
        served = {f[6:].lower() for f in g.allowed_facts if f.startswith("alias:")}
        flat = {a.lower() for a, _, _ in bind}
        row = {"chapter": c}
        for name, surf in (("egis_state_of", served), ("flat_dossier", flat)):
            cov = [s for s in surf if s in first]
            lk = [s for s in cov if first[s] > c]
            out[name][0] += len(lk)
            out[name][1] += len(cov)
            row[name] = {"served": len(surf), "with_gold": len(cov), "leaked": len(lk)}
            if name == "egis_state_of" and lk:
                row["egis_leaked_surfaces"] = sorted((s, first[s]) for s in lk)  # surface + chapter of its first gold mention
        per_c.append(row)
    store.close()
    summ = {k: {"leaks": v[0], "served_with_gold": v[1], "rate_pct": round(100 * v[0] / v[1], 2) if v[1] else None,
                "wilson95": L.wilson(v[0], v[1])} for k, v in out.items()}
    return {"label": "BOOKCOREF P&P gold characters, EGIS dev.db (ch 1-20); leak = served surface whose first gold character "
                     "mention is in a later chapter; surfaces with no gold mention are excluded (cannot be judged)",
            "summary": summ, "per_chapter": per_c}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-names", action="store_true")
    a = ap.parse_args()
    res = {"label": "R029 spoiler leakage; gold is the existing human adjudication (read only) and BOOKCOREF; behaviour of today's code",
           "part_a_human_gold": part_a()}
    if not a.skip_names:
        res["part_b_name_leak_bookcoref"] = part_b()
    OUT.write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v["summary"] for k, v in res.items() if isinstance(v, dict) and "summary" in v}, indent=1))


if __name__ == "__main__":
    main()
