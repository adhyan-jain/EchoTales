"""Score the frozen WP5 configs once on the 80 exposed LitBank docs (i%5!=0; the i%5==0 holdout is never opened).

Per doc the chain scorer is the frozen fold model trained without that doc's parity (wp5_chain_scorers.json lb_fold).
Fits nothing. Baselines: raw f-coref, hybrid_high_coverage, EGIS none/experimental (all from the prepared cache).

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp5_litbank.py
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp5_lib as wl  # noqa: E402
import wp5_prepare as prep  # noqa: E402

STAT = ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")


def main(halfsample: int = 100) -> None:
    t0 = time.perf_counter()
    cfg = json.loads(wl.FROZEN.read_text())
    folds = {int(q): wl.load_scorer(d) for q, d in json.loads(wl.SCORERS.read_text())["lb_fold"].items()}
    docs = prep.litbank_docs()
    assert len(docs) == 80
    parsed = wl.load_lb(docs)
    par = {d: i % 2 for i, d in enumerate(docs)}
    systems: dict[str, dict[str, list]] = {k: {} for k in ("egis_none", "egis_experimental", "fcoref_raw", "hybrid_high_coverage")}
    for name in cfg["configs"]:
        systems[name] = {}
    stats = {"candidates": 0, "mapped_to_self": 0, "rejected": 0}
    for d in docs:
        cands, meta = wl.doc_candidates(d)
        stats["candidates"] += len(cands)
        stats["rejected"] += sum(1 for c in cands if c.violations)
        for k in ("egis_none", "egis_experimental", "fcoref_raw", "hybrid_high_coverage"):
            systems[k][d] = [tuple(x) for x in meta["spans"][k]]
        for name, c in cfg["configs"].items():
            systems[name][d] = wl.lb_sweep_doc(d, cands, folds[par[d]], [c["threshold"]])[c["threshold"]]
    scores = {k: wl.lb_score_set(parsed, v, docs) for k, v in systems.items()}
    focus = [*cfg["configs"], "hybrid_high_coverage", "fcoref_raw", "egis_experimental"]
    rng = random.Random(11)
    hs = {k: [] for k in focus}
    for _ in range(halfsample):
        keep = rng.sample(docs, len(docs) // 2)
        for k in focus:
            hs[k].append(wl.lb_score_set(parsed, systems[k], keep))
    per_doc = {k: {d: wl.lb_score_set(parsed, systems[k], [d]) for d in docs} for k in focus}
    paired, perm = {}, {}
    for x in cfg["configs"]:
        for y in ("hybrid_high_coverage", "fcoref_raw", "egis_experimental"):
            ent = {}
            for m in STAT:
                dd = [u[m] - v[m] for u, v in zip(hs[x], hs[y], strict=True)]
                sd = statistics.stdev(dd) * 0.5**0.5
                pdiff = scores[x][m] - scores[y][m]
                ent[m] = {"point": round(pdiff, 2), "sd": round(sd, 2), "ci95": [round(pdiff - 1.96 * sd, 2), round(pdiff + 1.96 * sd, 2)]}
            paired[f"{x}-{y}"] = ent
            perm[f"{x}-{y}"] = {}
            for m in ("LEA_F1", "wrong_per_100_gold"):
                dd = [per_doc[x][d][m] - per_doc[y][d][m] for d in docs]
                obs = statistics.fmean(dd)
                r = random.Random(5)
                hits = sum(abs(statistics.fmean(v if r.random() < 0.5 else -v for v in dd)) >= abs(obs) - 1e-12 for _ in range(2000))
                perm[f"{x}-{y}"][m] = {"mean_doc_diff": round(obs, 3), "n_docs": len(dd), "p_two_sided": round((1 + hits) / 2001, 4), "draws": 2000}
    raw = scores["fcoref_raw"]
    gate = {x: {"lea": scores[x]["LEA_F1"], "raw_fcoref_lea": raw["LEA_F1"], "lea_gap_to_raw": round(raw["LEA_F1"] - scores[x]["LEA_F1"], 2),
                "wrong_per_100_linked": scores[x]["wrong_per_100_linked"], "raw_wrong_per_100_linked": raw["wrong_per_100_linked"],
                "pass_lea_within_5": bool(raw["LEA_F1"] - scores[x]["LEA_F1"] <= 5), "pass_wrong_linked_le_raw": bool(scores[x]["wrong_per_100_linked"] <= raw["wrong_per_100_linked"])} for x in cfg["configs"]}
    runnable = {k: scores[k]["LEA_F1"] for k in ("fcoref_raw", "egis_none", "egis_experimental", "hybrid_high_coverage")}
    best = max(runnable, key=runnable.get)
    out = {"docs": len(docs), "label": "exposed LitBank-80 (i%5!=0); frozen before scoring; holdout i%5==0 untouched", "frozen": cfg,
           "chain_candidates": stats,
           "systems": {k: {m: v[m] for m in (*wl.LB_KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct", "merge_precision_pct", "wrong_merged_mentions", "linked_mentions", "split", "n_gold")} for k, v in scores.items()},
           "paired_halfsample": {"draws": halfsample, "note": "doc-level half samples; spread x sqrt(0.5)", "diffs": paired},
           "paired_permutation_doc_sign_flip": perm, "gate_litbank": gate,
           "R023_best_runnable_local_baseline": {"name": best, "LEA_F1": runnable[best], "lea_gap_by_config": {x: round(scores[x]["LEA_F1"] - runnable[best], 2) for x in cfg["configs"]},
                                                 "conll_gap_vs_fcoref_raw": {x: round(scores[x]["CoNLL_F1"] - raw["CoNLL_F1"], 2) for x in cfg["configs"]}},
           "wallclock_s": round(time.perf_counter() - t0, 1)}
    dest = ROOT / "data/eval/replan/wp5_litbank.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    for k, v in scores.items():
        print(f"{k:28s}", {m: v[m] for m in STAT})
    print("gate", json.dumps(gate))


if __name__ == "__main__":
    main()
