"""WP13 Phase H dev: independent vs greedy repair vs beam over components of <= 20 nodes (P&P dev + LitBank-80).

Local scores come from the shipped logistic (`current`, the declared primary pronoun scorer) at its hhc threshold 0.15,
on the names-only state plus the WP5 chain layer, i.e. the same state as `G_current` in scorer_comparison.json; only the
decision rule changes. Reject rule (declared here before any test scoring, ITER2_PLAN WP9 / spec Phase H): the phase is
rejected unless a decoder beats `independent` by >= 1 LEA F1 on BOTH datasets, or reduces catastrophic merges (a wrong
link whose exact false-pair count is >= 20) on both without losing LEA. PSL / HL-MRF is not attempted unless greedy and
beam differ (they only matter on a relaxation if the discrete decoders disagree).

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/wp13_h_dev.py
"""

from __future__ import annotations

import bisect
import collections
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp13_lib as L  # noqa: E402,N812
from echotales.pipeline.anaphora import collective as col  # noqa: E402

OUT = ROOT / "data/eval/replan/collective_inference_ablation.json"
CH_THR = 0.05
THR = L.HHC_THR
CATASTROPHIC = 20

GRID: dict[str, tuple[str, dict]] = {
    "independent": ("independent", {}),
    "greedy_exclude": ("greedy", {"w_exclude": 1.0}),
    "greedy_agree": ("greedy", {"w_agree": 1.0}),
    "greedy_all": ("greedy", {"w_agree": 1.0, "w_exclude": 1.0, "w_support": 0.5}),
    "beam_exclude": ("beam", {"w_exclude": 1.0}),
    "beam_agree": ("beam", {"w_agree": 1.0}),
    "beam_all": ("beam", {"w_agree": 1.0, "w_exclude": 1.0, "w_support": 0.5}),
    "beam_all_strong": ("beam", {"w_agree": 2.0, "w_exclude": 2.0, "w_support": 1.0}),
}


def name_context_index(st, nid: str):
    """(chapter, self) -> sorted offsets of its name (non-pronoun) mentions; contexts are 500-character segments."""
    from echotales.core.enums import AliasType

    idx: dict[tuple[float, str], list[int]] = collections.defaultdict(list)
    for m in st.get_mentions(nid):
        if m.target_id and m.alias_type != AliasType.GENERIC_DESCRIPTOR:
            idx[(float(m.chapter), m.target_id)].append(m.offset)
    for v in idx.values():
        v.sort()

    def contexts(ch: float, sid: str, lo: int, hi: int) -> list[tuple[float, int]]:
        offs = idx.get((ch, sid), [])
        return [(ch, o // 500) for o in offs[bisect.bisect_left(offs, lo):bisect.bisect_left(offs, hi)]]

    return contexts


def run_cfg(ds, name: str, mode: str, wts: dict, rowkey: dict, stats: dict) -> dict:
    cfg = {"base": "none", "tier": {"min_sources": 1, "thr": THR}, "chains": CH_THR}

    def factory(st, doc):
        return col.make_chooser(mode, weights=col.Weights(**wts), store=st, novel_id=doc.nid,
                                name_contexts=name_context_index(st, doc.nid), stats=stats)

    cur = L.pc.HybridScorer.default()
    links: list = []
    units = L.units_of(ds, cfg, lambda _d: cur, factory, links)
    res = L.score_units(ds, f"H_{name}", units, {**cfg, "mode": mode, "weights": wts})
    # link-level audit against gold labels (only links on labelled proposals; the rest are reported as unlabelled)
    lab = wrong = cat = fp = unl = 0
    for doc_uid, mid, sid in links:
        r = rowkey.get((ds.kind, doc_uid, mid, sid))
        if r is None or r["label"] is None:
            unl += 1
            continue
        lab += 1
        if r["label"] == 0:
            wrong += 1
            fp += r["false_pairs"]
            cat += int(r["false_pairs"] >= CATASTROPHIC)
    res["links"] = {"promoted": len(links), "labelled": lab, "unlabelled": unl, "wrong": wrong,
                    "wrong_per_100_labelled": round(100 * wrong / lab, 2) if lab else None,
                    "catastrophic_merges_ge20_false_pairs": cat, "false_pairs_exact": fp}
    res["component_stats"] = dict(stats)
    return res


def main() -> None:
    t0 = time.perf_counter()
    out: dict = {"label": "Phase H dev: P&P ch1-20 + LitBank-80 (EGIS-tuned, exposed). Local score = shipped logistic at 0.15; state = names-only + pronoun tier + WP5 chains 0.05.",
                 "git_sha": L.git_sha(), "reject_rule": __doc__.split("Reject rule")[1].split("PSL")[0].strip(), "datasets": {}}
    for kind in ("pp_dev", "lb"):
        ds, rows = L.build_rows(kind)
        rowkey = {(r["ds"], r["doc"], r["mid"], r["self"]): r for r in rows}
        res = {}
        for name, (mode, wts) in GRID.items():
            res[name] = run_cfg(ds, name, mode, wts, rowkey, {})
            r = res[name]
            print(kind, name, r["LEA_F1"], r["false_merge_per_100_pred_links"], r["links"]["wrong"], r["links"]["catastrophic_merges_ge20_false_pairs"],
                  r["component_stats"].get("nodes_changed_vs_independent"), f"{time.perf_counter() - t0:.0f}s", flush=True)
        out["datasets"][kind] = res
        L.dump(OUT, out)
    out["wallclock_s"] = round(time.perf_counter() - t0, 1)
    L.dump(OUT, out)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
