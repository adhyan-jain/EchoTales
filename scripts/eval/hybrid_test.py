"""Score the frozen WP2 configurations on P&P test (ch 21-61) once, or smoke the same code on dev.

Frozen before this ran (see data/eval/replan/hybrid_frozen_configs.json): scorer weights, both operating-point
thresholds and the learned-speaker weights were fitted/chosen on dev ch 1-20 only. This script fits nothing.
`--split dev` is a plumbing smoke test (the final weights have seen dev, so its numbers are never reported).
Test was exposed in earlier EGIS work, so every table is labelled `exposed-test`, not a clean holdout.

    HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site ECHOTALES_LLM_MODE=stub python scripts/eval/hybrid_test.py --split test
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import itertools
import json
import random
import shutil
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import hybrid_lib as hl  # noqa: E402
import numpy as np  # noqa: E402
import scoreboard as sb  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    split_into_chapters,
    system_mentions_from_store,
)
from echotales.pipeline.eval.gold import GoldSet  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

FINAL = ROOT / "data/scratch/final"
NOVEL = "pride-and-prejudice"
THRESHOLDS = [round(0.05 * i, 2) for i in range(1, 20)]
STAT = ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "linked_coverage_pct")


def ensure_fcoref(db: Path, chapters: list[float], cache: Path) -> dict:
    if cache.exists():
        return json.loads(cache.read_text())
    import fastcoref_compat

    fastcoref_compat.apply()
    from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor

    st = Store(str(db))
    t0 = time.perf_counter()
    cl = pc.predict_chapter_clusters(st, NOVEL, FCorefPredictor(device="cpu"), chapters)
    st.close()
    data = {"wallclock_s": round(time.perf_counter() - t0, 1), "device": "cpu",
            "chapters": [{"chapter": int(c), "clusters": [[list(s) for s in cluster] for cluster in v]} for c, v in cl.items()]}
    cache.write_text(json.dumps(data))
    return data


def per_chapter(ctx: hl.RangeCtx, spans: list) -> dict[int, dict]:
    out = {}
    by_ch = collections.defaultdict(list)
    for s in spans:
        by_ch[int(s[0])].append(s)
    for ch in ctx.chapters:
        g = GoldSet(novel_id=ctx.gold.novel_id, mentions=[m for m in ctx.gold.mentions if int(m.chapter) == ch])
        r = sb._score(g, ctx.meta, by_ch.get(ch, []))
        out[ch] = {k: r[k] for k in STAT}
    return out


def permutation(a: dict[int, dict], b: dict[int, dict], metric: str, n: int = 2000, seed: int = 5) -> dict:
    d = [a[c][metric] - b[c][metric] for c in a]
    obs = statistics.fmean(d)
    rng = random.Random(seed)
    hits = 0
    for _ in range(n):
        s = statistics.fmean(x if rng.random() < 0.5 else -x for x in d)
        hits += abs(s) >= abs(obs) - 1e-12
    return {"mean_chapter_diff": round(obs, 3), "n_chapters": len(d), "p_two_sided": round((1 + hits) / (1 + n), 4), "draws": n}


def interp_wrong_at(curve: list[dict], cov: float) -> float | None:
    pts = sorted((r["linked_coverage_pct"], r["wrong_per_100_gold"]) for r in curve)
    for (c0, w0), (c1, w1) in itertools.pairwise(pts):
        if c0 <= cov <= c1 and c1 > c0:
            return round(w0 + (w1 - w0) * (cov - c0) / (c1 - c0), 2)
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=("dev", "test"), required=True)
    ap.add_argument("--halfsample", type=int, default=100)
    a = ap.parse_args()
    t0 = time.perf_counter()
    lo, hi = (1, 20) if a.split == "dev" else (21, 61)
    pre = "dev" if a.split == "dev" else "full"
    db = FINAL / f"{pre}.db"
    chapters = [float(i) for i in range(lo, hi + 1)]
    ctx = hl.RangeCtx(lo, hi)
    cache = ensure_fcoref(db, chapters, FINAL / ("fcoref_dev_clusters.json" if a.split == "dev" else "fcoref_test_clusters.json"))
    cmap = hl.fcoref_clusters_by_chapter(cache)
    frozen = json.loads((ROOT / "data/eval/replan/hybrid_frozen_configs.json").read_text()) if a.split == "test" else None
    scorer = pc.HybridScorer.default()
    ops = scorer.meta["operating_points"]
    work = FINAL / f"_hybrid_{a.split}_work.db"
    shutil.copy(db, work)
    st = Store(str(work))
    assert st.conn.execute("SELECT count(*) FROM mention WHERE method IN ('PRONOUN_DISCOURSE','PRONOUN_PROPOSAL')").fetchone()[0] == 0
    props, n_pron = pc.build_proposals(st, NOVEL, cmap, chapters=chapters)
    st.close()
    prob = {id(p): scorer.prob(p.feats) for p in props if not p.violations}
    base_none = hl.in_range(json.loads((FINAL / f"{pre}_none.json").read_text()), lo, hi)

    systems: dict[str, list] = {}
    for p in ("none", "high_precision", "balanced", "experimental"):
        systems[f"egis_{p}"] = hl.in_range(json.loads((FINAL / f"{pre}_{p}.json").read_text()), lo, hi)
    systems["fcoref_raw"] = hl.fcoref_raw_spans(cache, lo, hi)
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    chs = split_into_chapters(doc.tokens)
    for n in ("booknlp", "maverick_xl"):
        systems[n] = sb.baseline_spans(n, chs, len(doc.tokens), lo, hi)
    # Frozen hybrid configs through the real write path (apply_proposals + promote), then read back as spans.
    verify = {}
    for name, thr in ops.items():
        shutil.copy(db, work)
        s2 = Store(str(work))
        rep = pc.apply_proposals(s2, NOVEL, props, scorer, min_p=thr)
        sp = hl.in_range(system_mentions_from_store(s2, NOVEL, persons_only=True), lo, hi)
        s2.close()
        sweep = hl.link_spans(base_none, hl.links_to_spans_map(hl.best_links(props, prob, thr)))
        verify[name] = {"threshold": thr, "promoted": rep.promoted, "db_equals_sweep": {tuple(x) for x in sp} == {tuple(x) for x in sweep},
                        "by_source": rep.by_source, "rejected_by_checker": rep.rejected_by_checker, "violations": rep.violations}
        systems[f"hybrid_{name}"] = sp
    # Learned speaker (frozen weights, min_p 0.0) on top of EGIS balanced.
    shutil.copy(db, work)
    s3 = Store(str(work))
    cfg = dataclasses.replace(config_for("balanced"), learned_speaker=True, learned_speaker_min_p=0.0, speaker_model=None)
    link_pronouns_discourse(s3, NOVEL, chapters=chapters, config=cfg)
    systems["egis_balanced_learned_speaker"] = hl.in_range(system_mentions_from_store(s3, NOVEL, persons_only=True), lo, hi)
    s3.close()

    scores = {k: ctx.score(v) for k, v in systems.items()}
    curve = []
    for thr in THRESHOLDS:
        sc = ctx.score(hl.link_spans(base_none, hl.links_to_spans_map(hl.best_links(props, prob, thr))))
        curve.append({"threshold": thr, **{k: sc[k] for k in (*hl.KEYS, *hl.EXTRA)}})
    # Candidate-level scorer vs hand-tuned AUC on this split's gold (reporting only; nothing is refit).
    lab = {}
    for p in props:
        g = ctx.gm.get((int(p.mention.chapter), p.mention.offset, p.mention.offset + len(p.mention.text)))
        if g is not None and not p.violations:
            lab[id(p)] = g
    ident_sets: dict = {}
    auc = None
    if a.split == "test":
        # Self -> identity by majority over linked gold name mentions in this split (label construction only).
        s4 = Store(str(db))
        votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for m in s4.get_mentions(NOVEL):
            if m.target_id and lo <= m.chapter <= hi:
                ident = ctx.gm.get((int(m.chapter), m.offset, m.offset + len(m.text)))
                if ident:
                    votes[m.target_id][ident] += 1
        s4.close()
        ident_sets = {t: c.most_common(1)[0][0] for t, c in votes.items()}
        ok = [p for p in props if id(p) in lab]
        y = np.array([int(ident_sets.get(p.self_id) == lab[id(p)]) for p in ok])
        hs_ = np.array([min(1.0, max(p.feats["disc_conf"] * p.feats["disc_vote"], 0.5 * p.feats["fc_vote"]) + (0.1 if p.feats["n_agree"] >= 2 else 0.0)) for p in ok])
        auc = {"n": len(ok), "auc_scorer": round(float(roc_auc_score(y, [prob[id(p)] for p in ok])), 4), "auc_hand_tuned": round(float(roc_auc_score(y, hs_)), 4), "base_rate": round(float(y.mean()), 3)}

    hyb = [f"hybrid_{k}" for k in ops]
    focus = [*hyb, "egis_balanced_learned_speaker", "booknlp", "egis_experimental", "egis_balanced"]
    t1 = time.perf_counter()
    hs = sb.halfsample(ctx.gold, ctx.meta, {k: systems[k] for k in focus}, ctx.chapters, a.halfsample)
    pairs = [(h, o) for h in hyb for o in ("booknlp", "egis_experimental")] + [("hybrid_balanced", "egis_balanced"), ("egis_balanced_learned_speaker", "egis_balanced")]
    paired, perm = {}, {}
    pc_ch = {k: per_chapter(ctx, systems[k]) for k in focus}
    for x, y_ in pairs:
        ent = {}
        for k in STAT:
            d = [u[k] - v[k] for u, v in zip(hs[x], hs[y_], strict=True)]
            sd = statistics.stdev(d) * 0.5**0.5
            pd = scores[x][k] - scores[y_][k]
            ent[k] = {"point": round(pd, 2), "sd": round(sd, 2), "ci95": [round(pd - 1.96 * sd, 2), round(pd + 1.96 * sd, 2)]}
        paired[f"{x}-{y_}"] = ent
        perm[f"{x}-{y_}"] = {k: permutation(pc_ch[x], pc_ch[y_], k) for k in ("LEA_F1", "wrong_per_100_gold")}
    half_s = round(time.perf_counter() - t1, 1)

    # Gates and R024/R025 readings.
    gate = {}
    for h in hyb:
        for base in ("booknlp", "maverick_xl", "fcoref_raw"):
            b, s = scores[base], scores[h]
            red = 100 * (b["wrong_per_100_gold"] - s["wrong_per_100_gold"]) / max(b["wrong_per_100_gold"], 1e-9)
            gate[f"{h}_vs_{base}"] = {"wrong_reduction_pct": round(red, 1), "lea_loss": round(b["LEA_F1"] - s["LEA_F1"], 2),
                                      "pass_B_checker": bool(red >= 25 and b["LEA_F1"] - s["LEA_F1"] <= 3)}
    runnable = {k: scores[k]["LEA_F1"] for k in ("fcoref_raw", "egis_none", "egis_high_precision", "egis_balanced", "egis_experimental", "egis_balanced_learned_speaker")}
    best_runnable = max(runnable, key=runnable.get)
    r024 = {"best_local_runnable_baseline": best_runnable, "its_LEA_F1": runnable[best_runnable],
            "lea_gap_by_config": {h: round(scores[h]["LEA_F1"] - runnable[best_runnable], 2) for h in hyb},
            "reference_precomputed": {k: scores[k]["LEA_F1"] for k in ("booknlp", "maverick_xl")}}
    r025 = {e: {"egis_coverage_pct": scores[e]["linked_coverage_pct"], "egis_wrong_per_100_gold": scores[e]["wrong_per_100_gold"],
                "hybrid_wrong_per_100_gold_at_same_coverage": interp_wrong_at(curve, scores[e]["linked_coverage_pct"])}
            for e in ("egis_high_precision", "egis_balanced", "egis_experimental")}
    out = {
        "split": f"P&P {a.split} ch{lo}-{hi}",
        "label": "exposed-test (not a clean holdout)" if a.split == "test" else "SMOKE ONLY (final weights have seen dev); not a result",
        "frozen": frozen,
        "n_pronouns_unresolved": n_pron,
        "systems": {k: {m: v[m] for m in (*hl.KEYS, *hl.EXTRA, "merge_precision_pct", "wrong_merged_mentions", "linked_mentions", "n_gold", "split")} for k, v in scores.items()},
        "hybrid_apply_path": verify,
        "hybrid_risk_coverage_curve_post_hoc": curve,
        "candidate_auc": auc,
        "paired_halfsample": {"draws": a.halfsample, "note": "spread rescaled by sqrt(0.5); centred on the full-split difference", "diffs": paired, "wallclock_s": half_s},
        "paired_permutation_chapter_sign_flip": {"note": "statistic = mean over chapters of the chapter-local metric difference (a different estimand from book-level LEA); 2000 sign-flip draws", "tests": perm},
        "gate_B_checker": gate,
        "R024_lea_gap": r024,
        "R025_matched_coverage": {"note": "hybrid curve read at the EGIS point's coverage (post-hoc reading, not a tuned config); null = outside the hybrid curve", "points": r025},
        "wallclock_s": round(time.perf_counter() - t0, 1),
    }
    dest = ROOT / "data/eval/replan/hybrid_test_frozen.json" if a.split == "test" else FINAL / "_hybrid_smoke_dev.json"
    dest.write_text(json.dumps(out, indent=1) + "\n")
    print("wrote", dest)
    for k, v in scores.items():
        print(f"{k:34s}", {m: v[m] for m in STAT})
    print("verify", {k: (v["promoted"], v["db_equals_sweep"]) for k, v in verify.items()}, "halfsample_s", half_s)


if __name__ == "__main__":
    main()
