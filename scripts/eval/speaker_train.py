"""Fit and cross-fit the learned speaker model on P&P dev (ch 1-20, PDNC gold speakers) only.

Why (WP2 task 1 of replan iteration 1): gold speaker alone is worth +11.8 LEA F1 on dev, so a model over
(quote, candidate) cues is tried in place of the hand-ordered attribution routes. Gold = PDNC quotation_info
mapped onto the dev text by `pdnc_map.py` (97% coverage). Every dev number is cross-fitted: the model that
predicts chapter c was fitted on the opposite-parity chapters only. The shipped weights JSON is then fitted
on all dev chapters; it is never scored on dev (it has seen dev) and is applied to test/holdouts only after the
freeze. No chapter 21+ text or label is read here.

    python scripts/eval/speaker_train.py            # writes data/eval/replan/speaker_model_dev.json and the weights
"""

from __future__ import annotations

import collections
import dataclasses
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import numpy as np  # noqa: E402
import oracle_decomposition as od  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import speaker_model as sm  # noqa: E402
from echotales.pipeline.anaphora.discourse import (  # noqa: E402
    config_for,
    link_pronouns_discourse,
)
from sklearn.linear_model import LogisticRegression  # noqa: E402

OUT = ROOT / "data/eval/replan/speaker_model_dev.json"
C = 1.0  # fixed in advance: no hyper-parameter search on a few thousand quotes
MIN_P = 0.0


def collect(ctx: od.Ctx) -> tuple[list[dict], dict, dict]:
    """Candidate rows for every dev quote (heuristic run, no learned model) plus gold speaker per quote."""
    shutil.copy(od.DB, od.WORK)
    st = Store(str(od.WORK))
    smap = od.self_map(ctx, st)
    ov, cov = od.build_overrides(ctx, smap)
    sink: list[dict] = []
    link_pronouns_discourse(
        st,
        od.NOVEL,
        chapters=[float(i) for i in range(1, 21)],
        config=config_for("balanced"),
        overrides={"speaker_sink": sink},
    )
    st.close()
    return sink, ov["speaker"], cov


def fit(rows: list[tuple[dict[str, float], int]], names: list[str]) -> sm.SpeakerModel:
    x = np.array([[f.get(n, 0.0) for n in names] for f, _ in rows])
    y = np.array([lab for _, lab in rows])
    mean, scale = x.mean(0), x.std(0)
    scale[scale == 0] = 1.0
    lr = LogisticRegression(C=C, max_iter=2000)
    lr.fit((x - mean) / scale, y)
    return sm.SpeakerModel(names, mean.tolist(), scale.tolist(), lr.coef_[0].tolist(), float(lr.intercept_[0]),
                           {"C": C, "n_rows": len(rows), "n_pos": int(y.sum())})


def training_rows(sink: list[dict], gold: dict, chapters: set[int]) -> list[tuple[dict[str, float], int]]:
    out = []
    for q in sink:
        g = gold.get((q["chapter"], q["block"], q["quote"]))
        if g is None or int(q["chapter"]) not in chapters:
            continue
        for t, f in q["rows"]:
            out.append((f, int(t == g)))
    return out


def feature_names(sink: list[dict]) -> list[str]:
    return sorted({k for q in sink for _, f in q["rows"] for k in f})


def accuracy(sink: list[dict], gold: dict, pick) -> dict:
    """Speaker accuracy on gold-mapped quotes, overall and by the heuristic's route. pick(q) -> Self id or None."""
    by: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0, 0])  # n, correct, answered
    for q in sink:
        g = gold.get((q["chapter"], q["block"], q["quote"]))
        if g is None:
            continue
        r = q["heur_src"] or "none"
        p = pick(q)
        for k in (r, "ALL"):
            by[k][0] += 1
            by[k][1] += int(p == g)
            by[k][2] += int(p is not None)
    return {k: {"n": n, "correct": c, "answered": a, "acc_pct": round(100 * c / n, 1)} for k, (n, c, a) in sorted(by.items())}


def main() -> None:
    t0 = time.perf_counter()
    ctx = od.Ctx()
    sink, gold, cov = collect(ctx)
    names = feature_names(sink)
    gold_in_cands = sum(1 for q in sink if (g := gold.get((q["chapter"], q["block"], q["quote"]))) and g in {t for t, _ in q["rows"]})
    n_gold_q = sum(1 for q in sink if (q["chapter"], q["block"], q["quote"]) in gold)
    odd, even = {c for c in range(1, 21) if c % 2}, {c for c in range(1, 21) if not c % 2}
    m_odd = fit(training_rows(sink, gold, odd), names)  # fitted on odd chapters, predicts even
    m_even = fit(training_rows(sink, gold, even), names)
    cf = sm.CrossFitModel(odd_trained=m_odd, even_trained=m_even)
    # CrossFitModel.for_chapter(c) uses the model trained on the other parity.
    assert cf.for_chapter(2) is m_odd and cf.for_chapter(3) is m_even

    def learned_pick(q: dict, min_p: float = MIN_P):
        c = cf.for_chapter(q["chapter"]).choose(q["rows"])
        return c[0] if c and c[1] >= min_p else q["heur_speaker"]

    res: dict = {
        "split": "P&P dev ch1-20; PDNC gold speakers; odd/even cross-fit (never scored on a model that saw the chapter)",
        "label": "tuning split",
        "pdnc_mapping_coverage": cov,
        "gold_quotes": n_gold_q,
        "candidate_recall_pct": round(100 * gold_in_cands / n_gold_q, 1),
        "model": {"type": "logistic regression, standardised features", "C": C, "min_p": MIN_P, "n_features": len(names)},
        "speaker_accuracy_heuristic": accuracy(sink, gold, lambda q: q["heur_speaker"]),
        "speaker_accuracy_learned_crossfit": accuracy(sink, gold, learned_pick),
        "speaker_accuracy_learned_min_p_sweep": {
            str(mp): accuracy(sink, gold, lambda q, mp=mp: learned_pick(q, mp))["ALL"] for mp in (0.0, 0.2, 0.3, 0.5, 0.7)
        },
    }
    # Linker re-run on the frozen dev.db with the cross-fitted model at each operating point.
    base_cfgs = {p: config_for(p) for p in ("high_precision", "balanced", "experimental")}
    res["linker"] = {}
    for p, cfg in base_cfgs.items():
        frozen = [tuple(x) for x in json.loads((od.FINAL / f"dev_{p if p != 'high_precision' else 'high_precision'}.json").read_text())]
        learned_cfg = dataclasses.replace(cfg, learned_speaker=True, speaker_model=cf, learned_speaker_min_p=MIN_P)
        shutil.copy(od.DB, od.WORK)
        st = Store(str(od.WORK))
        link_pronouns_discourse(st, od.NOVEL, chapters=[float(i) for i in range(1, 21)], config=learned_cfg)
        from echotales.pipeline.eval.bookcoref import system_mentions_from_store

        spans = system_mentions_from_store(st, od.NOVEL, persons_only=True)
        st.close()
        res["linker"][p] = {"heuristic": ctx.score(frozen), "learned_crossfit": ctx.score(spans)}
        res["linker"][p]["delta"] = {k: round(res["linker"][p]["learned_crossfit"][k] - res["linker"][p]["heuristic"][k], 2) for k in od.KEEP}
        print(p, res["linker"][p]["delta"], flush=True)
    # Shipped weights: all dev chapters. Not scored on dev.
    final = fit(training_rows(sink, gold, odd | even), names)
    final.meta.update({"trained_on": "P&P dev ch 1-20 with PDNC gold speakers", "min_p_default": MIN_P})
    sm.WEIGHTS_PATH.write_text(json.dumps(final.to_json(), indent=1) + "\n")
    res["top_coefficients"] = sorted(zip(final.names, [round(c, 3) for c in final.coef], strict=True), key=lambda kv: -abs(kv[1]))[:12]
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print("ALL heuristic", res["speaker_accuracy_heuristic"]["ALL"])
    print("ALL learned  ", res["speaker_accuracy_learned_crossfit"]["ALL"], "cand recall", res["candidate_recall_pct"])


if __name__ == "__main__":
    main()
