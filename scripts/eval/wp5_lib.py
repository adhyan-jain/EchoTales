"""Shared WP5 pieces: LitBank scoring, chain labels, cross-fitted chain scorers, per-doc/chapter sweeps.

The same functions serve dev tuning, the frozen P&P test run and the frozen LitBank run, so a threshold chosen on
dev is applied through identical code. Chain applies always go through `provisional_chains.apply_chains` (the real
write path) and are undone with `retract_provisional_chains`; no analytic shortcut.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import egis_verify as ev  # noqa: E402
import oracle_decomposition as od  # noqa: E402
import wp5_prepare as prep  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import provisional_chains as pcn  # noqa: E402
from echotales.pipeline.anaphora.speaker_model import SpeakerModel  # noqa: E402
from echotales.pipeline.eval.litbank import parse_document, person_clusters  # noqa: E402
from echotales.pipeline.eval.litbank import score as score_litbank  # noqa: E402
from echotales.pipeline.eval.litbank import system_mentions as lb_sys  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
import numpy as np  # noqa: E402

LB_KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "MUC_F1", "B3_F1", "CEAFe_F1")
GRID = [0.0, 0.05, *(round(0.1 + 0.05 * i, 2) for i in range(18))]  # 0 = every checker-passing chain
NAMES = list(pcn.FEATURES)


def load_lb(docs: list[str]) -> dict:
    return {d: parse_document(ev.LITBANK_BASE / "brat" / f"{d}_brat.txt", ev.LITBANK_BASE / "conll" / f"{d}_brat.conll", ev.LITBANK_BASE / "brat" / f"{d}_brat.ann") for d in docs}


def lb_score_set(parsed: dict, sys_by: dict[str, list], ds: list[str]) -> dict:
    sc = score_litbank({d: (parsed[d][1], sys_by[d]) for d in ds}, prop_only=False, key_restricted=False)
    gm, sm = ev._litbank_maps(parsed, ds, {d: sys_by[d] for d in ds})
    wm = ev._wrong_merges(gm, sm)
    n = max(len(gm), 1)
    return {**{k: sc[k] for k in LB_KEYS}, "wrong_per_100_gold": round(100 * wm["wrong"] / n, 2), "wrong_per_100_linked": wm["rate_pct"],
            "linked_coverage_pct": round(100 * wm["linked"] / n, 2), "merge_precision_pct": round(100 - wm["rate_pct"], 2),
            "wrong_merged_mentions": wm["wrong"], "linked_mentions": wm["linked"], "split": od.split_stats(dict(gm), sm), "n_gold": len(gm)}


def lb_gold_of(gms: list) -> dict[tuple[int, int], str]:
    people = person_clusters(gms)
    return {(g.start, g.end): g.cluster for g in gms if g.cluster in people}


def chain_label(spans: list[tuple[int, int]], gold_of: dict) -> int:
    """1 when at least half of the chain's spans are gold person mentions and one identity holds >= 80% of those."""
    ids = [gold_of.get(tuple(s)) for s in spans]
    matched = [i for i in ids if i is not None]
    if not spans or len(matched) / len(spans) < 0.5:
        return 0
    top = max(matched.count(i) for i in set(matched))
    return int(top / len(matched) >= 0.8)


def fit_chain(rows: list[tuple[dict, int]]) -> SpeakerModel:
    x = np.array([[f.get(n, 0.0) for n in NAMES] for f, _y in rows])
    y = np.array([y for _f, y in rows])
    mean, scale = x.mean(0), x.std(0)
    scale[scale == 0] = 1.0
    lr = LogisticRegression(C=1.0, max_iter=3000)
    lr.fit((x - mean) / scale, y)
    return SpeakerModel(NAMES, mean.tolist(), scale.tolist(), lr.coef_[0].tolist(), float(lr.intercept_[0]), {"C": 1.0, "n_rows": len(y), "n_pos": int(y.sum())})


def doc_candidates(d: str) -> tuple[list, dict]:
    """Chain candidates of one prepared LitBank doc (read from the hhc-state db) and the saved baseline spans."""
    meta = json.loads((prep.OUT / f"{d}.json").read_text())
    st = Store(str(prep.OUT / f"{d}.db"))
    cands, rep = pcn.build_chain_candidates(st, meta["nid"], {1.0: [[tuple(s) for s in cl] for cl in meta["clusters"]]}, chapters=[1.0])
    st.close()
    return cands, meta


def lb_sweep_doc(d: str, cands: list, model: SpeakerModel, thrs: list[float], *, merge: bool = True) -> dict[float, list]:
    """thr -> system spans of this doc after apply_chains (+merge) at thr through the real write path, then retracted."""
    out = {}
    nid = f"litbank-{d}"
    st = Store(str(prep.OUT / f"{d}.db"))
    for t in thrs:
        pcn.apply_chains(st, nid, cands, model, min_p=t)
        if merge:
            pcn.merge_provisional_by_designation(st, nid)
        out[t] = lb_sys(st, nid, persons_only=True)
        pcn.retract_provisional_chains(st, nid)
    st.close()
    return out


def rows_of(cands: list, labels: dict[int, int]) -> list[tuple[dict, int]]:
    return [(c.feats, labels[id(c)]) for c in cands if not c.violations and id(c) in labels]


def load_scorer(d: dict) -> SpeakerModel:
    return SpeakerModel(d["features"], d["mean"], d["scale"], d["coef"], d["intercept"], d.get("meta"))


FROZEN = ROOT / "data/eval/replan/wp5_frozen_configs.json"
SCORERS = ROOT / "data/eval/replan/wp5_chain_scorers.json"
