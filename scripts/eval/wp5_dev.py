"""WP5 dev tuning: P&P dev ch 1-20 plus the 80 exposed LitBank docs, scorers cross-fitted (odd/even chapter / doc).

Chain labels come from gold (P&P BOOKCOREF identities, LitBank person clusters). Candidate chains of the frozen
`hybrid_high_coverage` state are scored by a logistic over `provisional_chains.FEATURES`; for every threshold the
chains are applied through the real write path (+ designation merge), scored, and retracted. The operating point is
picked by the rule printed in the output JSON, then written to `wp5_frozen_configs.json` together with the scorer
weights (`provisional_chain_weights.json`) by `wp5_freeze.py`; this script only reads and measures.

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp5_dev.py
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import hybrid_dev as hd  # noqa: E402
import hybrid_lib as hl  # noqa: E402
import wp5_lib as wl  # noqa: E402
import wp5_prepare as prep  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora import provisional_chains as pcn  # noqa: E402
from echotales.pipeline.anaphora.speaker_model import CrossFitModel  # noqa: E402
from echotales.pipeline.eval.bookcoref import system_mentions_from_store  # noqa: E402

FINAL = ROOT / "data/scratch/final"
WORK = ROOT / "data/scratch/replan/wp5"
NOVEL = "pride-and-prejudice"
OUT = ROOT / "data/eval/replan/wp5_dev.json"


def pp_state(ctx: hl.RangeCtx) -> tuple[Path, dict, list]:
    """P&P dev DB with the cross-fitted hybrid_high_coverage pronoun links applied (the WP2 baseline state)."""
    cache = hl.load_json(FINAL / "fcoref_dev_clusters.json")
    cmap = hl.fcoref_clusters_by_chapter(cache)
    db = WORK / "pp_dev_hhc.db"
    shutil.copy(FINAL / "dev.db", db)
    st = Store(str(db))
    ident_of = hd.self_identity(st, ctx)
    props, _n = pc.build_proposals(st, NOVEL, cmap, chapters=[float(i) for i in range(1, 21)])
    labels = {}
    for p in props:
        g = ctx.gm.get((int(p.mention.chapter), p.mention.offset, p.mention.offset + len(p.mention.text)))
        if g is not None:
            labels[id(p)] = int(ident_of.get(p.self_id) == g)
    ok = [p for p in props if not p.violations and id(p) in labels]
    names = sorted({k for p in ok for k in p.feats})
    m_odd = hd.fit([p for p in ok if int(p.mention.chapter) % 2], labels, names)
    m_even = hd.fit([p for p in ok if not int(p.mention.chapter) % 2], labels, names)
    pc.apply_proposals(st, NOVEL, props, CrossFitModel(odd_trained=m_odd, even_trained=m_even), min_p=0.15)
    st.close()
    return db, cmap, props


def main() -> None:
    t0 = time.perf_counter()
    WORK.mkdir(parents=True, exist_ok=True)
    ctx = hl.RangeCtx(1, 20)
    db, cmap, _props = pp_state(ctx)
    st = Store(str(db))
    hhc_spans = hl.in_range(system_mentions_from_store(st, NOVEL, persons_only=True), 1, 20)
    hhc = ctx.score(hhc_spans)
    pp_cands, pp_rep = pcn.build_chain_candidates(st, NOVEL, cmap, chapters=[float(i) for i in range(1, 21)])
    pp_labels = {id(c): wl.chain_label([(a, b) for a, b in c.spans], {(k[1], k[2]): v for k, v in ctx.gm.items() if k[0] == int(c.chapter)}) for c in pp_cands}
    print("P&P dev hhc", {k: hhc[k] for k in ("LEA_F1", "wrong_per_100_gold", "linked_coverage_pct")}, "chains", pp_rep, flush=True)

    docs = prep.litbank_docs()
    parsed = wl.load_lb(docs)
    lb_c: dict[str, list] = {}
    lb_labels: dict[int, int] = {}
    metas = {}
    for d in docs:
        cands, meta = wl.doc_candidates(d)
        lb_c[d] = cands
        metas[d] = meta
        gold = wl.lb_gold_of(parsed[d][1])
        for c in cands:
            lb_labels[id(c)] = wl.chain_label(c.spans, gold)
    par = {d: i % 2 for i, d in enumerate(docs)}
    all_lb = [c for d in docs for c in lb_c[d]]
    n_ok = lambda cs: sum(1 for c in cs if not c.violations)  # noqa: E731
    print("LitBank chains", len(all_lb), "checked-ok", n_ok(all_lb), "pos", sum(lb_labels[id(c)] for c in all_lb if not c.violations), flush=True)

    pp_by_par = {q: [c for c in pp_cands if int(c.chapter) % 2 == q] for q in (0, 1)}
    lb_by_par = {q: [c for d in docs if par[d] == q for c in lb_c[d]] for q in (0, 1)}
    rows_pp = {q: wl.rows_of(pp_by_par[q], pp_labels) for q in (0, 1)}
    rows_lb = {q: wl.rows_of(lb_by_par[q], lb_labels) for q in (0, 1)}
    # Cross-fit: the model applied to parity q never saw parity q of the same corpus (the other corpus is all-in).
    m_pp = {q: wl.fit_chain(rows_pp[1 - q] + rows_lb[0] + rows_lb[1]) for q in (0, 1)}
    m_lb = {q: wl.fit_chain(rows_lb[1 - q] + rows_pp[0] + rows_pp[1]) for q in (0, 1)}
    # CrossFitModel picks `even_trained` for odd chapters; m_pp[q] was fitted without parity q, so odd(1) <- m_pp[1].
    pp_scorer = CrossFitModel(odd_trained=m_pp[0], even_trained=m_pp[1])

    curve = []
    # LitBank spans for every threshold, per doc, with the doc's own cross-fit model.
    lb_spans: dict[float, dict[str, list]] = {t: {} for t in wl.GRID}
    for i, d in enumerate(docs, 1):
        res = wl.lb_sweep_doc(d, lb_c[d], m_lb[par[d]], wl.GRID)
        for t in wl.GRID:
            lb_spans[t][d] = res[t]
        if i % 20 == 0:
            print(f"LB sweep {i}/{len(docs)} {time.perf_counter() - t0:.0f}s", flush=True)
    base_lb = {d: [tuple(x) for x in metas[d]["spans"]["hybrid_high_coverage"]] for d in docs}
    fc_lb = {d: [tuple(x) for x in metas[d]["spans"]["fcoref_raw"]] for d in docs}
    lb_base = wl.lb_score_set(parsed, base_lb, docs)
    lb_fc = wl.lb_score_set(parsed, fc_lb, docs)
    for t in wl.GRID:
        st2 = Store(str(db))
        r = pcn.apply_chains(st2, NOVEL, pp_cands, pp_scorer, min_p=t)
        pcn.merge_provisional_by_designation(st2, NOVEL)
        sp = hl.in_range(system_mentions_from_store(st2, NOVEL, persons_only=True), 1, 20)
        pcn.retract_provisional_chains(st2, NOVEL)
        st2.close()
        pp = ctx.score(sp)
        lb = wl.lb_score_set(parsed, {d: [tuple(x) for x in lb_spans[t][d]] for d in docs}, docs)
        curve.append({"threshold": t, "pp_promoted": r.promoted, "pp_mentions_created": r.mentions_created,
                      "pp": {k: pp[k] for k in (*hl.KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")},
                      "lb": {k: lb[k] for k in (*wl.LB_KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")}})
        print(t, r.promoted, "PP", pp["LEA_F1"], pp["wrong_per_100_gold"], "LB", lb["LEA_F1"], lb["wrong_per_100_linked"], f"{time.perf_counter() - t0:.0f}s", flush=True)
    st.close()

    pp_ok = [r for r in curve if r["pp"]["LEA_F1"] >= hhc["LEA_F1"] - 1 and r["pp"]["wrong_per_100_gold"] <= hhc["wrong_per_100_gold"]]
    lb_ok = [r for r in pp_ok if r["lb"]["wrong_per_100_linked"] <= lb_fc["wrong_per_100_linked"]]
    pool = lb_ok or pp_ok or curve
    chosen = max(pool, key=lambda r: r["lb"]["LEA_F1"])
    res = {
        "label": "tuning (P&P dev ch1-20; LitBank 80 exposed docs, i%5!=0, cross-fitted by doc parity)",
        "rule": "among thresholds with P&P dev LEA >= hhc-1 and wrong_per_100_gold <= hhc (cross-fit), and LitBank wrong_per_100_linked <= raw f-coref, take the highest LitBank cross-fit LEA F1; fall back to the first nonempty of (P&P-feasible, all)",
        "feasibility_pool": "both" if lb_ok else "pp_only" if pp_ok else "none",
        "chosen_threshold": chosen["threshold"],
        "pp_dev_hybrid_high_coverage": {k: hhc[k] for k in (*hl.KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")},
        "lb_hybrid_high_coverage": {k: lb_base[k] for k in (*wl.LB_KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")},
        "lb_fcoref_raw": {k: lb_fc[k] for k in (*wl.LB_KEYS, "wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct")},
        "pp_chain_report": dataclasses.asdict(pp_rep),
        "lb_chain_candidates": {"total": len(all_lb), "rejected": sum(1 for c in all_lb if c.violations),
                                "violations": {v: sum(1 for c in all_lb if v in c.violations) for v in sorted(pcn_violation_names(all_lb))}},
        "chain_label_base_rate": {"pp": round(sum(pp_labels[id(c)] for c in pp_cands if not c.violations) / max(n_ok(pp_cands), 1), 3),
                                  "lb": round(sum(lb_labels[id(c)] for c in all_lb if not c.violations) / max(n_ok(all_lb), 1), 3)},
        "curve": curve,
        "wallclock_s": round(time.perf_counter() - t0, 1),
    }
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    # Scorer weights to freeze: P&P test scorer (all P&P dev + all LitBank-80) and the two LitBank fold scorers.
    final_pp = wl.fit_chain(rows_pp[0] + rows_pp[1] + rows_lb[0] + rows_lb[1])
    (WORK / "chain_scorers_dev.json").write_text(json.dumps({"pp_test": final_pp.to_json(), "lb_fold": {str(q): m_lb[q].to_json() for q in (0, 1)}}, indent=1))
    print("chosen", chosen["threshold"], res["feasibility_pool"], "pp", chosen["pp"]["LEA_F1"], "lb", chosen["lb"]["LEA_F1"], chosen["lb"]["wrong_per_100_linked"])


def pcn_violation_names(cs: list) -> set[str]:
    return {v for c in cs for v in c.violations}


if __name__ == "__main__":
    main()
