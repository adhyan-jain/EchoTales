"""WP2 hybrid on P&P dev (ch 1-20): proposals, cross-fitted scorer, risk-coverage, operating points, frozen weights.

Everything here is the tuning split. The scorer that produces a dev number never saw that chapter's parity
(odd/even cross-fit). Operating points are chosen from the cross-fitted risk-coverage curve by a rule fixed
before looking at test:
  high_precision = the lowest threshold (largest coverage) at which the *added* pronoun links are >= 90% correct
  balanced       = the threshold with the best dev LEA F1 among those whose added links are >= 80% correct
The final scorer (fitted on all dev) and both thresholds are written into the weights JSON and frozen; test and
LitBank only apply them.

    ECHOTALES_LLM_MODE=stub python scripts/eval/hybrid_dev.py
"""

from __future__ import annotations

import collections
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import hybrid_lib as hl  # noqa: E402
import numpy as np  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora.speaker_model import CrossFitModel, SpeakerModel  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.metrics import brier_score_loss, roc_auc_score  # noqa: E402

FINAL = ROOT / "data/scratch/final"
OUT = ROOT / "data/eval/replan/hybrid_dev.json"
WORK = FINAL / "_hybrid_work.db"
THRESHOLDS = [round(0.05 * i, 2) for i in range(1, 20)]
C = 1.0


def fit(props: list, labels: dict[int, int], names: list[str]) -> SpeakerModel:
    x = np.array([[p.feats.get(n, 0.0) for n in names] for p in props])
    y = np.array([labels[id(p)] for p in props])
    mean, scale = x.mean(0), x.std(0)
    scale[scale == 0] = 1.0
    lr = LogisticRegression(C=C, max_iter=3000)
    lr.fit((x - mean) / scale, y)
    return SpeakerModel(names, mean.tolist(), scale.tolist(), lr.coef_[0].tolist(), float(lr.intercept_[0]), {"C": C, "n_rows": len(y), "n_pos": int(y.sum())})


def self_identity(store: Store, ctx: hl.RangeCtx) -> dict[str, str]:
    """Self id -> BOOKCOREF identity by majority over its already-linked gold name mentions (dev labels only)."""
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for m in store.get_mentions("pride-and-prejudice"):
        if m.target_id:
            ident = ctx.gm.get((int(m.chapter), m.offset, m.offset + len(m.text)))
            if ident:
                votes[m.target_id][ident] += 1
    return {t: c.most_common(1)[0][0] for t, c in votes.items()}


def hand_score(p) -> float:
    """The hand-tuned analogue: the discourse linker's calibrated confidence, 0.5 for an f-coref-only vote."""
    f = p.feats
    s = max(f["disc_conf"] * f["disc_vote"], 0.5 * f["fc_vote"])
    return min(1.0, s + (0.1 if f["n_agree"] >= 2 else 0.0))


def main() -> None:
    t0 = time.perf_counter()
    ctx = hl.RangeCtx(1, 20)
    cache = hl.load_json(FINAL / "fcoref_dev_clusters.json")
    shutil.copy(FINAL / "dev.db", WORK)
    st = Store(str(WORK))
    ident_of = self_identity(st, ctx)
    props, n_pron = pc.build_proposals(st, "pride-and-prejudice", hl.fcoref_clusters_by_chapter(cache), chapters=[float(i) for i in range(1, 21)])
    st.close()
    t_build = time.perf_counter() - t0
    gold_pron = {}
    for p in props:
        m = p.mention
        g = ctx.gm.get((int(m.chapter), m.offset, m.offset + len(m.text)))
        if g is not None:
            gold_pron[id(p)] = g
    labels = {id(p): int(ident_of.get(p.self_id) == gold_pron[id(p)]) for p in props if id(p) in gold_pron}
    ok = [p for p in props if not p.violations and id(p) in labels]
    names = sorted({k for p in ok for k in p.feats})
    odd = [p for p in ok if int(p.mention.chapter) % 2]
    even = [p for p in ok if not int(p.mention.chapter) % 2]
    m_odd, m_even = fit(odd, labels, names), fit(even, labels, names)  # each predicts the other parity
    prob = {}
    for p in props:
        if p.violations:
            continue
        prob[id(p)] = (m_even if int(p.mention.chapter) % 2 else m_odd).prob(p.feats)

    y = np.array([labels[id(p)] for p in ok])
    pr = np.array([prob[id(p)] for p in ok])
    hs = np.array([hand_score(p) for p in ok])
    metrics = {
        "n_candidates_with_gold": len(ok),
        "base_rate_correct": round(float(y.mean()), 3),
        "auc_scorer_crossfit": round(float(roc_auc_score(y, pr)), 4),
        "auc_hand_tuned": round(float(roc_auc_score(y, hs)), 4),
        "brier_scorer_crossfit": round(float(brier_score_loss(y, pr)), 4),
        "brier_hand_tuned": round(float(brier_score_loss(y, hs)), 4),
    }
    # Per-pronoun best candidate: precision at equal coverage, scorer vs hand-tuned.
    def per_pronoun(score_of):
        best: dict[str, tuple[float, int]] = {}
        for p in ok:
            s = score_of(p)
            if p.mention.id not in best or s > best[p.mention.id][0]:
                best[p.mention.id] = (s, labels[id(p)])
        return sorted(best.values(), key=lambda x: -x[0])

    sc_list, hd_list = per_pronoun(lambda p: prob[id(p)]), per_pronoun(hand_score)
    metrics["pronouns_with_checked_candidate_and_gold"] = len(sc_list)
    metrics["wrong_at_equal_coverage"] = {
        str(k): {"scorer": k - sum(s[1] for s in sc_list[:k]), "hand_tuned": k - sum(s[1] for s in hd_list[:k])}
        for k in (100, 200, 300, 400, len(sc_list))
        if k <= len(sc_list)
    }

    base = [tuple(x) for x in json.loads((FINAL / "dev_none.json").read_text()) if 1 <= int(x[0]) <= 20]
    curve = []
    for thr in THRESHOLDS:
        best = hl.best_links(props, prob, thr)
        correct = sum(labels.get(id(p), 0) for _pr, p in best.values() if id(p) in labels)
        n_gold_links = sum(1 for _pr, p in best.values() if id(p) in labels)
        spans = hl.link_spans(base, hl.links_to_spans_map(best))
        sc = ctx.score(spans)
        curve.append({"threshold": thr, "links_added": len(best), "links_added_with_gold": n_gold_links,
                      "added_link_precision_pct": round(100 * correct / max(n_gold_links, 1), 1),
                      **{k: sc[k] for k in (*hl.KEYS, *hl.EXTRA, "merge_precision_pct")}})
        print(thr, curve[-1]["links_added"], curve[-1]["added_link_precision_pct"], curve[-1]["LEA_F1"], curve[-1]["wrong_per_100_gold"], flush=True)
    hp_rows = [r for r in curve if r["added_link_precision_pct"] >= 90]
    bal_rows = [r for r in curve if r["added_link_precision_pct"] >= 80]
    op = {
        "high_precision": min(hp_rows, key=lambda r: r["threshold"])["threshold"] if hp_rows else 0.95,
        "balanced": max(bal_rows, key=lambda r: r["LEA_F1"])["threshold"] if bal_rows else 0.95,
    }
    from echotales.pipeline.eval.bookcoref import load_bookcoref_record, split_into_chapters

    doc = load_bookcoref_record(hl.sb.TEST, doc_key=hl.sb.DOC, sentences_jsonl=hl.sb.PRED_DIR / "booknlp.jsonl")
    chs = split_into_chapters(doc.tokens)
    ext = {n: ctx.score(hl.sb.baseline_spans(n, chs, len(doc.tokens), 1, 20)) for n in ("booknlp", "maverick_xl")}
    # Third point, aimed at the pre-registered Gate B checker row (>= 25% fewer wrong merges than BookNLP): the
    # threshold with the best dev LEA F1 whose cross-fitted wrong-per-100-gold is <= 0.75 x BookNLP's.
    gate_rows = [r for r in curve if r["wrong_per_100_gold"] <= 0.75 * ext["booknlp"]["wrong_per_100_gold"]]
    op["high_coverage"] = max(gate_rows, key=lambda r: r["LEA_F1"])["threshold"] if gate_rows else 0.95
    egis = {p: ctx.score([tuple(x) for x in json.loads((FINAL / f"dev_{p}.json").read_text()) if 1 <= int(x[0]) <= 20])
            for p in ("none", "high_precision", "balanced", "experimental")}
    fcraw = ctx.score(hl.fcoref_raw_spans(cache, 1, 20))
    sc_in = {k: {m: v[m] for m in (*hl.KEYS, *hl.EXTRA)} for k, v in {**egis, "fcoref_raw": fcraw, **ext}.items()}
    by_thr = {r["threshold"]: r for r in curve}
    gate_dev = {}
    for pt, thr in op.items():
        r = by_thr[thr]
        for base_name, b in (("booknlp", ext["booknlp"]), ("maverick_xl", ext["maverick_xl"]), ("fcoref_raw", fcraw)):
            red = 100 * (b["wrong_per_100_gold"] - r["wrong_per_100_gold"]) / b["wrong_per_100_gold"]
            gate_dev[f"{pt}_vs_{base_name}"] = {"wrong_reduction_pct": round(red, 1), "lea_loss": round(b["LEA_F1"] - r["LEA_F1"], 2),
                                              "pass_B_checker": bool(red >= 25 and b["LEA_F1"] - r["LEA_F1"] <= 3)}
    # Source ablation under the same cross-fit.
    abl = {}
    for name, keep in (("fcoref_only", lambda p: p.feats["fc_vote"] == 1 and p.feats["disc_vote"] == 0),
                       ("discourse_only", lambda p: p.feats["disc_vote"] == 1 and p.feats["fc_vote"] == 0),
                       ("both_agree", lambda p: p.feats["n_agree"] == 2)):
        sub = [p for p in ok if keep(p)]
        if sub:
            abl[name] = {"n": len(sub), "correct_pct": round(100 * sum(labels[id(p)] for p in sub) / len(sub), 1)}
    # Final scorer on all dev; frozen with the thresholds. Verify apply_proposals writes what the sweep scored.
    final = fit(ok, labels, names)
    final.meta.update({"trained_on": "P&P dev ch 1-20 with BOOKCOREF-derived labels", "operating_points": op,
                       "git_note": "weights frozen before any test or LitBank scoring"})
    pc.WEIGHTS_PATH.write_text(json.dumps(final.to_json(), indent=1) + "\n")
    verify = {}
    for pt, thr in op.items():
        shutil.copy(FINAL / "dev.db", WORK)
        s2 = Store(str(WORK))
        rep = pc.apply_proposals(s2, "pride-and-prejudice", props, CrossFitModel(odd_trained=m_odd, even_trained=m_even), min_p=thr)
        from echotales.pipeline.eval.bookcoref import system_mentions_from_store

        sp = system_mentions_from_store(s2, "pride-and-prejudice", persons_only=True)
        s2.close()
        best = hl.link_spans(base, hl.links_to_spans_map(hl.best_links(props, prob, thr)))
        a = {(int(c), x, y_, cl) for c, x, y_, cl in sp if int(c) <= 20}
        b = {(int(c), x, y_, cl) for c, x, y_, cl in best}
        verify[pt] = {"promoted": rep.promoted, "db_spans_equal_sweep_spans": a == b}
    res = {
        "split": "P&P dev ch1-20 (tuning); scorer cross-fitted odd/even",
        "label": "tuning",
        "n_pronouns_unresolved": n_pron,
        "proposal_build_s": round(t_build, 1),
        "candidates": {"total": len(props), "rejected_by_checker": sum(1 for p in props if p.violations),
                       "violations": dict(collections.Counter(v for p in props for v in p.violations))},
        "scorer": metrics,
        "source_ablation_candidate_accuracy": abl,
        "operating_points": op,
        "gate_B_checker_dev_crossfit": gate_dev,
        "operating_point_rule": "high_precision = lowest threshold with added-link precision >= 90%; balanced = best LEA F1 among thresholds with added-link precision >= 80%; high_coverage = best LEA F1 among thresholds with wrong_per_100_gold <= 0.75 x BookNLP dev",
        "risk_coverage_curve": curve,
        "reference_systems_dev": sc_in,
        "top_coefficients": sorted(zip(final.names, [round(c, 3) for c in final.coef], strict=True), key=lambda kv: -abs(kv[1]))[:12],
        "apply_proposals_matches_sweep": verify,
        "wallclock_s": round(time.perf_counter() - t0, 1),
    }
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print("operating points", op, "scorer", metrics, "verify", verify)


if __name__ == "__main__":
    main()
