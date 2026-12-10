"""Score the frozen WP5 configs on P&P test (ch 21-61) once. Fits nothing; thresholds and chain-scorer weights come from
data/eval/replan/wp5_frozen_configs.json / wp5_chain_scorers.json (frozen before this ran).

State = the frozen WP2 hybrid_high_coverage pronoun links (final scorer, 0.15) on the full-book EGIS db; WP5 adds
provisional chain entities (+ designation merge) on top of it through the real write path.

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp5_test.py
"""

from __future__ import annotations

import json
import shutil
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import hybrid_lib as hl  # noqa: E402
import hybrid_test as ht  # noqa: E402
import scoreboard as sb  # noqa: E402
import wp5_lib as wl  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora import provisional_chains as pcn  # noqa: E402
from echotales.pipeline.eval.bookcoref import load_bookcoref_record, split_into_chapters, system_mentions_from_store  # noqa: E402

FINAL = ROOT / "data/scratch/final"
WORK = ROOT / "data/scratch/replan/wp5"
NOVEL = "pride-and-prejudice"
STAT = ht.STAT


def main(halfsample: int = 100) -> None:
    t0 = time.perf_counter()
    cfg = json.loads(wl.FROZEN.read_text())
    scorers = json.loads(wl.SCORERS.read_text())
    chain_scorer = wl.load_scorer(scorers["pp_test"])
    lo, hi = 21, 61
    chapters = [float(i) for i in range(lo, hi + 1)]
    ctx = hl.RangeCtx(lo, hi)
    cache = hl.load_json(FINAL / "fcoref_test_clusters.json")
    cmap = hl.fcoref_clusters_by_chapter(cache)
    hy = pc.HybridScorer.default()
    work = WORK / "pp_test_hhc.db"
    shutil.copy(FINAL / "full.db", work)
    st = Store(str(work))
    assert st.conn.execute("SELECT count(*) FROM mention WHERE method IN ('PRONOUN_DISCOURSE','PRONOUN_PROPOSAL','PROPOSAL_CHAIN')").fetchone()[0] == 0
    props, _n = pc.build_proposals(st, NOVEL, cmap, chapters=chapters)
    pc.apply_proposals(st, NOVEL, props, hy, min_p=cfg["hybrid_high_coverage_threshold"])
    hhc = hl.in_range(system_mentions_from_store(st, NOVEL, persons_only=True), lo, hi)
    cands, crep = pcn.build_chain_candidates(st, NOVEL, cmap, chapters=chapters)
    st.close()
    systems = {f"egis_{p}": hl.in_range(json.loads((FINAL / f"full_{p}.json").read_text()), lo, hi) for p in ("none", "high_precision", "balanced", "experimental")}
    systems["fcoref_raw"] = hl.fcoref_raw_spans(cache, lo, hi)
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    chs = split_into_chapters(doc.tokens)
    for n in ("booknlp", "maverick_xl"):
        systems[n] = sb.baseline_spans(n, chs, len(doc.tokens), lo, hi)
    systems["hybrid_high_coverage"] = hhc
    verify = {}
    for name, c in cfg["configs"].items():
        s2 = Store(str(work))
        r = pcn.apply_chains(s2, NOVEL, cands, chain_scorer, min_p=c["threshold"])
        absorbed = pcn.merge_provisional_by_designation(s2, NOVEL)
        systems[name] = hl.in_range(system_mentions_from_store(s2, NOVEL, persons_only=True), lo, hi)
        pcn.retract_provisional_chains(s2, NOVEL)
        back = hl.in_range(system_mentions_from_store(s2, NOVEL, persons_only=True), lo, hi)
        s2.close()
        verify[name] = {"threshold": c["threshold"], "promoted": r.promoted, "mentions_created": r.mentions_created, "mentions_linked": r.mentions_linked,
                        "rejected_by_checker": r.rejected, "violations": r.violations, "merged_selves": absorbed, "retract_restores_hhc_spans": {tuple(x) for x in back} == {tuple(x) for x in hhc}}
    scores = {k: ctx.score(v) for k, v in systems.items()}
    wp = list(cfg["configs"])
    focus = [*wp, "hybrid_high_coverage", "fcoref_raw", "egis_experimental", "booknlp"]
    hs = sb.halfsample(ctx.gold, ctx.meta, {k: systems[k] for k in focus}, ctx.chapters, halfsample)
    pc_ch = {k: ht.per_chapter(ctx, systems[k]) for k in focus}
    paired, perm = {}, {}
    for x in wp:
        for y in ("hybrid_high_coverage", "fcoref_raw", "egis_experimental", "booknlp"):
            ent = {}
            for k in STAT:
                d = [u[k] - v[k] for u, v in zip(hs[x], hs[y], strict=True)]
                sd = statistics.stdev(d) * 0.5**0.5
                pd = scores[x][k] - scores[y][k]
                ent[k] = {"point": round(pd, 2), "sd": round(sd, 2), "ci95": [round(pd - 1.96 * sd, 2), round(pd + 1.96 * sd, 2)]}
            paired[f"{x}-{y}"] = ent
            perm[f"{x}-{y}"] = {k: ht.permutation(pc_ch[x], pc_ch[y], k) for k in ("LEA_F1", "wrong_per_100_gold")}
    b = scores["hybrid_high_coverage"]
    gate = {x: {"lea": scores[x]["LEA_F1"], "hhc_lea": b["LEA_F1"], "wrong_per_100_gold": scores[x]["wrong_per_100_gold"], "hhc_wrong_per_100_gold": b["wrong_per_100_gold"],
                "pass_lea_ge_hhc_minus_1": bool(scores[x]["LEA_F1"] >= b["LEA_F1"] - 1), "pass_wrong_not_higher": bool(scores[x]["wrong_per_100_gold"] <= b["wrong_per_100_gold"])} for x in wp}
    runnable = {k: scores[k]["LEA_F1"] for k in ("fcoref_raw", "egis_none", "egis_high_precision", "egis_balanced", "egis_experimental", "hybrid_high_coverage")}
    best = max(runnable, key=runnable.get)
    out = {
        "split": f"P&P test ch{lo}-{hi}", "label": "exposed-test (not a clean holdout); frozen before scoring",
        "frozen": cfg, "chain_candidates": {"mapped_to_self": crep.mapped_to_self, "candidates": crep.candidates, "rejected": crep.rejected, "violations": crep.violations, "clusters": crep.clusters},
        "systems": {k: {m: v[m] for m in (*hl.KEYS, *hl.EXTRA, "merge_precision_pct", "wrong_merged_mentions", "linked_mentions", "n_gold", "split")} for k, v in scores.items()},
        "apply_path": verify,
        "paired_halfsample": {"draws": halfsample, "note": "spread rescaled by sqrt(0.5); centred on the full-split difference", "diffs": paired},
        "paired_permutation_chapter_sign_flip": perm,
        "gate_pnp": gate,
        "R023_best_runnable_local_baseline": {"name": best, "LEA_F1": runnable[best], "reference_precomputed_booknlp_LEA_F1": scores["booknlp"]["LEA_F1"],
                                              "lea_gap_by_config": {x: round(scores[x]["LEA_F1"] - runnable[best], 2) for x in wp}, "conll_gap_vs_booknlp": {x: round(scores[x]["CoNLL_F1"] - scores["booknlp"]["CoNLL_F1"], 2) for x in wp}},
        "wallclock_s": round(time.perf_counter() - t0, 1),
    }
    dest = ROOT / "data/eval/replan/wp5_test_frozen.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    print("wrote", dest)
    for k, v in scores.items():
        print(f"{k:28s}", {m: v[m] for m in STAT})
    print("gate", json.dumps(gate), "verify", {k: (v["promoted"], v["retract_restores_hhc_spans"]) for k, v in verify.items()})


if __name__ == "__main__":
    main()
