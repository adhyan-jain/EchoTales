"""Verify E1 (f-coref evidence) against the fast-NER baseline on held-out splits.

LitBank test = docs idx%5 != 0; BookCoref P&P test = ch21-61. Re-applies E1 to a
fresh copy of the baseline DBs, then reports LEA/CoNLL with paired bootstrap 95% CIs,
LEA precision, and wrong-merge counts (NN9). Baseline DBs are scratch, not committed.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


from echotales.core.store import Store
from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor, apply_coref_evidence
from echotales.pipeline.eval.bookcoref import (
    load_bookcoref_record,
    score_bookcoref,
    system_mentions_from_store,
    to_gold_set,
)
from echotales.pipeline.eval.coref_score import score_all
from echotales.pipeline.eval.draft import expand_draft
from echotales.pipeline.eval.gold import GoldSet
from echotales.pipeline.eval.litbank import parse_document, score as score_litbank, system_mentions as lb_sys_mentions
from echotales.pipeline.mentions import load_or_seed


def _ci_tuple(point: float, samples: list[float]) -> dict[str, float]:
    xs = sorted(samples)
    lo = xs[max(0, int(0.025 * len(xs)))]
    hi = xs[min(len(xs) - 1, int(0.975 * len(xs)))]
    return {"point": round(point, 2), "low": round(lo, 2), "high": round(hi, 2)}


def paired_litbank_ci(docs: list[str], base_res: dict, new_res: dict, *, resamples: int = 300) -> dict:
    s_base = score_litbank({d: base_res[d] for d in docs}, prop_only=False, key_restricted=False)
    s_new = score_litbank({d: new_res[d] for d in docs}, prop_only=False, key_restricted=False)
    rng = random.Random(20261208)
    n = len(docs)
    d_lea, d_conll, d_p, d_r, new_lea, new_conll = [], [], [], [], [], []
    for _ in range(resamples):
        sub = [docs[rng.randrange(n)] for _ in range(n)]
        sb = score_litbank({f"{i}:{d}": base_res[d] for i, d in enumerate(sub)}, prop_only=False, key_restricted=False)
        sn = score_litbank({f"{i}:{d}": new_res[d] for i, d in enumerate(sub)}, prop_only=False, key_restricted=False)
        d_lea.append(sn["LEA_F1"] - sb["LEA_F1"])
        d_conll.append(sn["CoNLL_F1"] - sb["CoNLL_F1"])
        d_p.append(sn["LEA_P"] - sb["LEA_P"])
        d_r.append(sn["LEA_R"] - sb["LEA_R"])
        new_lea.append(sn["LEA_F1"])
        new_conll.append(sn["CoNLL_F1"])
    return {
        "new": s_new,
        "base": s_base,
        "ci_new_LEA_F1": _ci_tuple(s_new["LEA_F1"], new_lea),
        "ci_new_CoNLL_F1": _ci_tuple(s_new["CoNLL_F1"], new_conll),
        "paired_delta_LEA_F1": _ci_tuple(s_new["LEA_F1"] - s_base["LEA_F1"], d_lea),
        "paired_delta_CoNLL_F1": _ci_tuple(s_new["CoNLL_F1"] - s_base["CoNLL_F1"], d_conll),
        "paired_delta_LEA_P": _ci_tuple(s_new["LEA_P"] - s_base["LEA_P"], d_p),
        "paired_delta_LEA_R": _ci_tuple(s_new["LEA_R"] - s_base["LEA_R"], d_r),
    }


def paired_bookcoref_ci(
    gold: GoldSet,
    meta: dict,
    base_sys: list,
    new_sys: list,
    chapters: list[float],
    *,
    kr: bool = False,
    resamples: int = 200,
) -> dict:
    from collections import defaultdict

    by_ch_g = defaultdict(list)
    for m in gold.mentions:
        if m.chapter in chapters:
            by_ch_g[m.chapter].append(m)
    by_ch_b = defaultdict(list)
    for x in base_sys:
        if x[0] in chapters:
            by_ch_b[x[0]].append(x)
    by_ch_n = defaultdict(list)
    for x in new_sys:
        if x[0] in chapters:
            by_ch_n[x[0]].append(x)

    def _eval(sub_chs: list[float], sys_map: dict) -> dict[str, float]:
        g_l, s_l, smeta = [], [], {}
        for idx, ch in enumerate(sub_chs):
            fc = float(idx + 1)
            for m in by_ch_g[ch]:
                nm = replace(m, chapter=fc)
                g_l.append(nm)
                smeta[nm.key] = meta[m.key]
            for _c, st, en, cl in sys_map[ch]:
                s_l.append((fc, st, en, cl))
        return score_bookcoref(GoldSet(gold.novel_id, g_l), smeta, s_l, mention_types=None, key_restricted=kr)

    sb0 = _eval(chapters, by_ch_b)
    sn0 = _eval(chapters, by_ch_n)
    rng = random.Random(20261208)
    n = len(chapters)
    d_lea, d_conll, d_p, d_r, new_lea, new_conll = [], [], [], [], [], []
    for _ in range(resamples):
        sub = [chapters[rng.randrange(n)] for _ in range(n)]
        sb = _eval(sub, by_ch_b)
        sn = _eval(sub, by_ch_n)
        d_lea.append(sn["LEA_F1"] - sb["LEA_F1"])
        d_conll.append(sn["CoNLL_F1"] - sb["CoNLL_F1"])
        d_p.append(sn["LEA_P"] - sb["LEA_P"])
        d_r.append(sn["LEA_R"] - sb["LEA_R"])
        new_lea.append(sn["LEA_F1"])
        new_conll.append(sn["CoNLL_F1"])
    return {
        "new": sn0,
        "base": sb0,
        "ci_new_LEA_F1": _ci_tuple(sn0["LEA_F1"], new_lea),
        "ci_new_CoNLL_F1": _ci_tuple(sn0["CoNLL_F1"], new_conll),
        "paired_delta_LEA_F1": _ci_tuple(sn0["LEA_F1"] - sb0["LEA_F1"], d_lea),
        "paired_delta_CoNLL_F1": _ci_tuple(sn0["CoNLL_F1"] - sb0["CoNLL_F1"], d_conll),
        "paired_delta_LEA_P": _ci_tuple(sn0["LEA_P"] - sb0["LEA_P"], d_p),
        "paired_delta_LEA_R": _ci_tuple(sn0["LEA_R"] - sb0["LEA_R"], d_r),
    }




def wrong_merges(gold_map: dict, sys_map: dict) -> dict[str, int]:
    """Among exact-span-matched mentions, count those outside their system cluster's plurality gold cluster."""
    from collections import Counter, defaultdict
    cl = defaultdict(list)
    for sp, c in sys_map.items():
        if sp in gold_map:
            cl[c].append(gold_map[sp])
    wrong = linked = 0
    for c, golds in cl.items():
        if len(golds) < 2:
            continue
        linked += len(golds)
        wrong += len(golds) - Counter(golds).most_common(1)[0][1]
    return {"linked_matched_mentions": linked, "wrong_merge_mentions": wrong}


def lb_maps(parsed, docs, res):
    from echotales.pipeline.eval.litbank import person_clusters
    g, s = {}, {}
    for d in docs:
        key, sysm = res[d]
        people = person_clusters(key)
        for m in key:
            if m.cluster in people:
                g[(d, m.start, m.end)] = f"{d}:{m.cluster}"
        for st, en, c in sysm:
            s[(d, st, en)] = f"{d}:{c}"
    return g, s


def main() -> int:
    out: dict = {}
    lex = load_or_seed(None)
    pred = FCorefPredictor()
    lb_base = Path("data/external/litbank/coref")
    all_docs = sorted(p.name[: -len("_brat.txt")] for p in (lb_base / "brat").glob("*_brat.txt"))
    test_docs = [d for i, d in enumerate(all_docs) if i % 5 != 0]
    parsed = {d: parse_document(lb_base / "brat" / f"{d}_brat.txt", lb_base / "conll" / f"{d}_brat.conll", lb_base / "brat" / f"{d}_brat.ann") for d in all_docs}
    work = Path("data/scratch/e1_verify"); work.mkdir(exist_ok=True)
    shutil.copyfile("data/scratch/litbank_fast.db", work / "litbank_e1.db")
    sb, sn = Store("data/scratch/litbank_fast.db"), Store(str(work / "litbank_e1.db"))
    for d in all_docs:
        apply_coref_evidence(sn, f"litbank-{d}", predictor=pred, lexicon=lex, conflict_policy="decline")
    rb = {d: (parsed[d][1], lb_sys_mentions(sb, f"litbank-{d}")) for d in all_docs}
    rn = {d: (parsed[d][1], lb_sys_mentions(sn, f"litbank-{d}")) for d in all_docs}
    r = paired_litbank_ci(test_docs, rb, rn, resamples=1000)
    r["wrong_merges_base"] = wrong_merges(*lb_maps(parsed, test_docs, rb))
    r["wrong_merges_e1"] = wrong_merges(*lb_maps(parsed, test_docs, rn))
    out["litbank_test"] = r
    sb.close(); sn.close()
    print("litbank done", flush=True)

    doc = load_bookcoref_record("data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl", doc_key="pride_and_prejudice_1342", sentences_jsonl="data/external/bookcoref/predictions/off_the_shelf/booknlp.jsonl")
    gold_bc, meta_bc = to_gold_set(doc, novel_id="pride-and-prejudice")
    test_chs = [float(i) for i in range(21, 62)]
    shutil.copyfile("data/scratch/pnp_bc_fast.db", work / "pnp_e1.db")
    pb, pn = Store("data/scratch/pnp_bc_fast.db"), Store(str(work / "pnp_e1.db"))
    apply_coref_evidence(pn, "pride-and-prejudice", predictor=pred, lexicon=lex, conflict_policy="decline")
    bs = system_mentions_from_store(pb, "pride-and-prejudice", persons_only=True)
    ns = system_mentions_from_store(pn, "pride-and-prejudice", persons_only=True)
    r = paired_bookcoref_ci(gold_bc, meta_bc, bs, ns, test_chs, kr=False, resamples=500)
    chs = set(test_chs)
    gm = {(m.chapter, m.offset, m.offset + len(m.surface)): m.identity for m in gold_bc.mentions if m.identity and m.chapter in chs}
    r["wrong_merges_base"] = wrong_merges(gm, {(c, s, e): k for c, s, e, k in bs if c in chs})
    r["wrong_merges_e1"] = wrong_merges(gm, {(c, s, e): k for c, s, e, k in ns if c in chs})
    out["pnp_test"] = r
    pb.close(); pn.close()
    Path("data/eval/e1_verification.json").write_text(json.dumps(out, indent=2, default=str) + "\n")
    for k, v in out.items():
        print(k, {x: v[x] for x in v if x.startswith(("ci", "paired", "wrong"))})
        print(" base", {x: v["base"][x] for x in ("LEA_P","LEA_R","LEA_F1","CoNLL_F1")}, "new", {x: v["new"][x] for x in ("LEA_P","LEA_R","LEA_F1","CoNLL_F1")})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
