"""Discourse linker measured as separate tasks, with calibrated gates and a risk-coverage curve.

Dev only (P&P chapters 1-20). Three tasks are scored apart because one wrong speaker can
poison every `I`/`me` of a quote (and, through alternation, of the next quotes):
  1. speaker attribution  - predicted quote speaker vs the gold identity of that quote's I/me/my
  2. addressee attribution - vs the gold identity of that quote's `you`
  3. pronoun linking       - per link, by pronoun category x route x chain depth

A link's confidence is the *cross-fitted* empirical accuracy of its (category, route, depth) cell:
cells are fitted on odd chapters and applied to even ones and the reverse, so the confidence a link
is gated on never saw its own label. Gating then removes links below a threshold and the dev
scoreboard (LEA, wrong merges, coverage) is recomputed for the real risk-coverage curve.

Link correctness is a proxy: the entity's majority gold identity (over its non-discourse
mentions) must equal the pronoun's gold identity. It under-counts when the entity itself is a
bad merge, so it is a diagnostic and not LEA.
"""

from __future__ import annotations

import argparse
import collections
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.core.enums import ResolutionMethod  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora.discourse import (  # noqa: E402
    DiscourseConfig,
    link_pronouns_discourse,
)
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    system_mentions_from_store,
    to_gold_set,
)

DB = ROOT / "data/scratch/scoreboard/egis_full_dev.db"
WORK = ROOT / "data/scratch/scoreboard/_tasks.db"
NOVEL = "pride-and-prejudice"
OUT = ROOT / "data/eval/pronoun_discourse_tasks_dev.json"
CAL = ROOT / "packages/pipeline/src/echotales/pipeline/anaphora/discourse_calibration.json"
FIRST = {"i", "me", "my", "mine", "myself"}
SECOND = {"you", "your", "yours", "yourself"}


def _gold_identity() -> dict[tuple[int, int, int], str]:
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    g, _ = to_gold_set(doc, novel_id=NOVEL)
    return {(int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity for m in g.mentions if m.identity}


def _fresh(cfg: DiscourseConfig) -> tuple[Store, list[dict]]:
    shutil.copy(DB, WORK)
    s = Store(str(WORK))
    trace: list[dict] = []
    link_pronouns_discourse(s, NOVEL, chapters=[float(i) for i in range(1, 21)], config=cfg, trace=trace)
    return s, trace


def _entity_majority(store: Store, gm: dict) -> dict[str, str]:
    maj: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for m in store.get_mentions(NOVEL):
        if m.target_id and m.method and m.method != ResolutionMethod.PRONOUN_DISCOURSE:
            k = (int(m.chapter), m.offset, m.offset + len(m.text))
            if k in gm:
                maj[m.target_id][gm[k]] += 1
    return {t: c.most_common(1)[0][0] for t, c in maj.items()}


def _cell(ev: dict) -> tuple[str, str, int]:
    route = ev.get("src") or f"d{ev.get('sent_dist')}s{int(bool(ev.get('subject')))}"
    return (ev["category"], route, min(int(ev.get("depth", 0)), 2))


def _links(store: Store, gm: dict, maj: dict) -> list[dict]:
    out = []
    for m in store.get_mentions(NOVEL):
        if m.method != ResolutionMethod.PRONOUN_DISCOURSE or m.chapter > 20:
            continue
        k = (int(m.chapter), m.offset, m.offset + len(m.text))
        ev = json.loads(m.evidence_json)
        ok = None
        if k in gm and m.target_id in maj:
            ok = maj[m.target_id] == gm[k]
        out.append({"id": m.id, "chapter": int(m.chapter), "cell": _cell(ev), "ok": ok, "rule": ev["rule"]})
    return out


def _task_accuracy(trace: list[dict], store: Store, gm: dict, maj: dict, words: set[str], role: str) -> dict:
    by_quote: dict[tuple, collections.Counter] = collections.defaultdict(collections.Counter)
    spans = collections.defaultdict(list)
    for t in trace:
        spans[t["chapter"]].append(t)
    for m in store.get_mentions(NOVEL):
        if m.text.casefold() not in words or m.chapter > 20:
            continue
        k = (int(m.chapter), m.offset, m.offset + len(m.text))
        if k not in gm:
            continue
        for t in spans[m.chapter]:
            if t["span"][0] <= m.offset < t["span"][1]:
                by_quote[(t["chapter"], t["block"], t["quote"])][gm[k]] += 1
                break
    tmap = {(t["chapter"], t["block"], t["quote"]): t for t in trace}
    rows = collections.defaultdict(lambda: [0, 0, 0])  # n_quotes_with_gold, predicted, correct
    for key, cnt in by_quote.items():
        t = tmap[key]
        pred = t[role]
        route = t[f"{role}_src"] or "none"
        r = rows[route]
        r[0] += 1
        if pred is not None and pred in maj:
            r[1] += 1
            r[2] += int(maj[pred] == cnt.most_common(1)[0][0])
    return {
        route: {"quotes": n, "predicted": p, "correct": c, "accuracy_pct": round(100 * c / max(p, 1), 1)}
        for route, (n, p, c) in sorted(rows.items())
    }


def _crossfit(links: list[dict]) -> dict[int, dict]:
    """Per link id -> calibrated confidence, from the *other* chapter parity only."""
    conf = {}
    for held in (0, 1):
        stat = collections.defaultdict(lambda: [0, 0])
        for ln in links:
            if ln["chapter"] % 2 != held and ln["ok"] is not None:
                st = stat[ln["cell"]]
                st[0] += 1
                st[1] += int(ln["ok"])
        for ln in links:
            if ln["chapter"] % 2 == held:
                n, c = stat.get(ln["cell"], (0, 0))
                conf[ln["id"]] = (c + 1) / (n + 2)  # Laplace: unseen cell -> 0.5
    return conf


def _score(store: Store) -> dict:
    spans = system_mentions_from_store(store, NOVEL, persons_only=True)
    r = sb.run({"x": spans}, "dev", 0)["systems"]["x"]["point"]
    return {
        k: round(r[k], 2)
        for k in ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--thresholds", default="0,0.5,0.6,0.65,0.7,0.75,0.8")
    ap.add_argument("--write-calibration", action="store_true")
    args = ap.parse_args()
    gm = _gold_identity()
    store, trace = _fresh(DiscourseConfig())
    maj = _entity_majority(store, gm)
    links = _links(store, gm, maj)
    result: dict = {
        "split": "P&P dev ch1-20",
        "speaker_task": _task_accuracy(trace, store, gm, maj, FIRST, "speaker"),
        "addressee_task": _task_accuracy(trace, store, gm, maj, SECOND, "addressee"),
    }
    by_cell: dict[str, dict] = {}
    cat: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    for ln in links:
        if ln["ok"] is None:
            continue
        key = "|".join(map(str, ln["cell"]))
        by_cell.setdefault(key, {"n": 0, "correct": 0})
        by_cell[key]["n"] += 1
        by_cell[key]["correct"] += int(ln["ok"])
        cat[ln["cell"][0]][0] += 1
        cat[ln["cell"][0]][1] += int(ln["ok"])
    for v in by_cell.values():
        v["accuracy_pct"] = round(100 * v["correct"] / v["n"], 1)
    result["link_accuracy_by_category"] = {c: {"n": n, "accuracy_pct": round(100 * k / n, 1)} for c, (n, k) in sorted(cat.items())}
    result["link_accuracy_by_cell"] = dict(sorted(by_cell.items()))
    if args.write_calibration:
        cal = {k: [v["n"], v["correct"]] for k, v in sorted(by_cell.items())}
        CAL.write_text(json.dumps(cal, indent=1) + "\n")
    store.close()
    conf = _crossfit(links)
    ids_by_conf = {ln["id"]: conf[ln["id"]] for ln in links}
    curve = []
    for t in (float(x) for x in args.thresholds.split(",")):
        st, _ = _fresh(DiscourseConfig())
        drop = [i for i, c in ids_by_conf.items() if c < t]
        if drop:
            st.conn.executemany(
                "UPDATE mention SET target_kind=NULL,target_id=NULL,local_group_id=NULL,method=NULL WHERE id=?",
                [(i,) for i in drop],
            )
            st.conn.commit()
        kept = len(links) - len(drop)
        sc = _score(st)
        st.close()
        curve.append({"min_confidence": t, "links_kept": kept, **sc})
        print(curve[-1], flush=True)
    result["risk_coverage_crossfit"] = curve
    bn = json.loads((ROOT / "data/eval/scoreboard/pnp_dev.json").read_text())["systems"]["booknlp"]["point"]
    result["booknlp_dev_reference"] = {k: round(bn[k], 2) for k in ("LEA_F1", "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")}
    result["matched_coverage_note"] = (
        "BookNLP and Maverick-XL expose no per-link confidence and BookNLP links ~96% of gold mentions, "
        "above EGIS's reachable coverage, so a matched-coverage comparison against them is not possible; "
        "only wrong_per_100_linked is comparable across systems."
    )
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
