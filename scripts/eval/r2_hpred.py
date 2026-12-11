# ruff: noqa: N803, N806, RUF046
"""RND2 gate R2 (H-pred) on P&P dev ch1-20: prediction error as a detector of wrong links, and re-scoring of the flagged ones.

Every free choice is fixed in the amendment rows A1-A6 of data/eval/rnd2/RND2_PROGRESS.md (commit 276c5de7), written before this
script ran. Nothing here is tuned after a result: k, the flag budget (15%), the re-decision rule, the logistic folds are constants.
No model call (ollama is down; A1). Dev only: P&P ch1-20. Reads no holdout book, no P&P test, no RI/LotM/ORV.

    HF_HUB_OFFLINE=1 ECHOTALES_LLM_MODE=stub python scripts/eval/r2_hpred.py
Writes data/eval/rnd2/r2_hpred.json.
"""

from __future__ import annotations

import collections
import json
import pickle
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import numpy as np  # noqa: E402
import wp11_lib as w  # noqa: E402
import wp13_lib as L  # noqa: E402,N812
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.eval import fair  # noqa: E402
from echotales.research import hpred as hp  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402

OUT = ROOT / "data/eval/rnd2/r2_hpred.json"
THR = 0.15  # shipped scorer's frozen pronoun-tier threshold (hybrid_high_coverage)
CHAINS = 0.05
FLAG_FRAC = 0.15
KS = (1, 3, 5)
PRIMARY_K = 3
TYPES = ("pres", "know", "des")
MAX_CH = 20  # last dev chapter; chapter 21 is P&P test and is never read
BOOT = 2000
HALF_DRAWS = 100
SEEDS = (1, 2, 3, 4, 5)
FOLDS = 5


# ------------------------------------------------------------------------------------------------------------ data
def load_names(doc: w.Doc) -> tuple[list[hp.NameMention], list[dict]]:
    """Name-level extraction of the names-only state (gazetteer + containment), plus per-row info for the name-row labels."""
    st = Store(str(doc.none_db))
    names, info = [], []
    for m in st.get_mentions(doc.nid):
        if not m.target_id or m.entity_label not in (None, "", "character", "person"):
            continue
        meth = getattr(m.method, "value", m.method)
        if meth not in ("GAZETTEER_EXACT", "NAME_CONTAINMENT"):
            continue  # SCORED rows in the names-only state are pronoun-like surfaces, not name extraction
        names.append(hp.NameMention(int(m.chapter), m.offset, m.offset + len(m.text), m.target_id, m.text))
        info.append({"mid": m.id, "conf": m.confidence})
    st.close()
    return names, info


def name_row_labels(ds: w.Dataset, names: list[hp.NameMention]) -> list[int | None]:
    """1 = wrong row: the name's gold cluster differs from the plurality gold cluster of its Self (A3 proxy for wrong state rows)."""
    gold = ds.run.gold
    by_u: dict[int, list[int]] = collections.defaultdict(list)
    for i, n in enumerate(names):
        by_u[n.chapter].append(i)
    cl: dict[int, tuple[str, str] | None] = {}
    per: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for u, idx in by_u.items():
        sp = [(names[i].start, names[i].end, names[i].self_id) for i in idx]
        ua = fair.align_unit(u, gold.get(u, []), sp, relaxed=True)
        gmap = dict(ua.gold)
        for i, (gk, sc, kind) in zip(idx, ua.sys, strict=True):
            if kind == "lost":
                cl[i] = None
            else:
                cl[i] = (sc, gmap[gk])
                per[sc][gmap[gk]] += 1
    top = {s: c.most_common(1)[0][0] for s, c in per.items()}
    return [None if cl.get(i) is None else int(cl[i][1] != top[cl[i][0]]) for i in range(len(names))]


def items_from_rows(rows: list[dict], p_cur: list[float], p_gb: list[float]) -> list[dict]:
    """One item per pronoun mention: live candidates ranked by the shipped scorer; the pick is the pipeline's argmax."""
    by_m: dict[str, list[int]] = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_m[r["mid"]].append(i)
    out = []
    for mid, idx in by_m.items():
        idx.sort(key=lambda i: (-p_cur[i], rows[i]["self"]))
        r0 = rows[idx[0]]
        out.append({"mid": mid, "chapter": int(r0["unit"]), "pos": r0["pos"], "idx": idx,
                    "cands": [(rows[i]["self"], p_cur[i], p_gb[i], rows[i]["label"]) for i in idx]})
    return out


# ------------------------------------------------------------------------------------------------- feature computation
def hypothesis_errors(book: hp.Book, c: int, pos: int, text: str, sid: str, extra: int, views: dict[int, hp.PrefixView]) -> dict[str, float]:
    view = views.setdefault(c, book.prefix(c))
    return hp.errors(hp.predict(view, c, pos, text, sid, extra), book.observed(c + 1))


def compute_item_errors(book: hp.Book, items: list[dict], texts: dict[str, str], kmax: int) -> None:
    views: dict[int, hp.PrefixView] = {}
    for it in items:
        if it["chapter"] >= MAX_CH:  # no observable next chapter inside dev (A4)
            it["errs"] = None
            continue
        it["errs"] = [hypothesis_errors(book, it["chapter"], it["pos"], texts[it["mid"]], s, 1, views) for s, *_ in it["cands"][:kmax]]


def type_features(it: dict, k: int, types=TYPES) -> list[float]:
    """Per-type relative error of the pick: its error minus the best a top-k rival (or the neutral prediction) achieves."""
    top, alts = it["errs"][0], it["errs"][1:k]
    return [top[t] - min([hp.NEUTRAL, *(a[t] for a in alts)]) for t in types]


def scalar(it: dict, k: int, types=TYPES) -> float:
    return hp.relative_error(it["errs"][0], it["errs"][1:k], types)


# ------------------------------------------------------------------------------------------------------------ stats
def crossfit_logistic(X: np.ndarray, y: np.ndarray, groups: np.ndarray) -> np.ndarray:
    """Out-of-fold probability of 'wrong' by a logistic regression; folds are chapter % 5, so no chapter straddles folds."""
    out = np.zeros(len(y))
    fold = groups % FOLDS
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    for f in range(FOLDS):
        tr, te = fold != f, fold == f
        if len(set(y[tr])) < 2:
            out[te] = y[tr].mean()
            continue
        m = LogisticRegression(C=1.0, max_iter=500).fit(Z[tr], y[tr])
        out[te] = m.predict_proba(Z[te])[:, 1]
    return out


def boot_auc_diff(y: np.ndarray, a: np.ndarray, b: np.ndarray, groups: np.ndarray, seed: int = 3) -> dict:
    """Chapter-level bootstrap of AUC(a) - AUC(b); a chapter drawn twice contributes twice (mentions inside one are dependent)."""
    rng = random.Random(seed)
    chs = sorted(set(groups.tolist()))
    idx = {c: np.where(groups == c)[0] for c in chs}
    ds = []
    for _ in range(BOOT):
        pick = np.concatenate([idx[c] for c in (rng.choice(chs) for _ in chs)])
        aa, bb = hp.auc(y[pick].tolist(), a[pick].tolist()), hp.auc(y[pick].tolist(), b[pick].tolist())
        if aa is not None and bb is not None:
            ds.append(aa - bb)
    ds.sort()
    pt = hp.auc(y.tolist(), a.tolist()) - hp.auc(y.tolist(), b.tolist())
    return {"point": round(pt, 4), "ci95": [round(ds[int(0.025 * len(ds))], 4), round(ds[int(0.975 * len(ds)) - 1], 4)], "draws": len(ds)}


def r4(x: float | None) -> float | None:
    return None if x is None else round(float(x), 4)


# ------------------------------------------------------------------------------------------------------- detection
def detection(items: list[dict], book: hp.Book) -> dict:
    ev = [it for it in items if it["errs"] is not None and it["cands"][0][3] is not None]
    y = np.array([1 - it["cands"][0][3] for it in ev])
    ch = np.array([it["chapter"] for it in ev])
    conf_cur = np.array([it["cands"][0][1] for it in ev])
    conf_gb = np.array([it["cands"][0][2] for it in ev])
    res: dict = {"n_items": len(ev), "n_wrong": int(y.sum()), "n_chapters": len(set(ch.tolist())),
                 "excluded_ch20_or_unlabelled": len(items) - len(ev)}
    A = hp.auc
    res["auc"] = {"conf_shipped": r4(A(y.tolist(), (-conf_cur).tolist())), "conf_gbdt_same_candidate": r4(A(y.tolist(), (-conf_gb).tolist()))}
    best_conf = np.where(res["auc"]["conf_shipped"] >= res["auc"]["conf_gbdt_same_candidate"], -conf_cur, -conf_gb)
    res["best_confidence"] = "shipped" if res["auc"]["conf_shipped"] >= res["auc"]["conf_gbdt_same_candidate"] else "gbdt"
    by_k = {}
    for k in KS:
        s = np.array([scalar(it, k) for it in ev])
        X = np.column_stack([np.array([hp.logit(c) for c in conf_cur]), np.array([type_features(it, k) for it in ev])])
        comb = crossfit_logistic(X, y, ch)
        by_k[str(k)] = {"hpred_auc": r4(A(y.tolist(), s.tolist())), "combined_auc": r4(A(y.tolist(), comb.tolist()))}
        if k == PRIMARY_K:
            prim = {"s": s, "comb": comb}
    res["ablation_k"] = by_k
    loo = {}
    for drop in (None, *TYPES):
        types = tuple(t for t in TYPES if t != drop)
        s = np.array([scalar(it, PRIMARY_K, types) for it in ev])
        X = np.column_stack([np.array([hp.logit(c) for c in conf_cur]), np.array([type_features(it, PRIMARY_K, types) for it in ev])])
        loo["all" if drop is None else f"without_{drop}"] = {"hpred_auc": r4(A(y.tolist(), s.tolist())),
                                                              "combined_auc": r4(A(y.tolist(), crossfit_logistic(X, y, ch).tolist()))}
    for t in TYPES:
        s = np.array([scalar(it, PRIMARY_K, (t,)) for it in ev])
        loo[f"only_{t}"] = {"hpred_auc": r4(A(y.tolist(), s.tolist()))}
    res["ablation_types_k3"] = loo
    res["boot_k3"] = {
        "hpred_minus_best_conf": boot_auc_diff(y, prim["s"], best_conf, ch),
        "combined_minus_best_conf": boot_auc_diff(y, prim["comb"], best_conf, ch),
        "combined_minus_hpred": boot_auc_diff(y, prim["comb"], prim["s"], ch),
    }
    comb_a, h_a = by_k[str(PRIMARY_K)]["combined_auc"], by_k[str(PRIMARY_K)]["hpred_auc"]
    bc = max(res["auc"]["conf_shipped"], res["auc"]["conf_gbdt_same_candidate"])
    res["gate_a"] = {"hpred_auc_k3": h_a, "best_conf_auc": bc, "d_vs_conf": r4(h_a - bc), "need_d": 0.05,
                     "ci_excludes_0": res["boot_k3"]["hpred_minus_best_conf"]["ci95"][0] > 0,
                     "combined_d_over_best_alone": r4(comb_a - max(bc, h_a)), "need_combined_d": 0.03,
                     "reject_if_d_below": 0.03,
                     "pass": bool(h_a - bc >= 0.05 and res["boot_k3"]["hpred_minus_best_conf"]["ci95"][0] > 0 and comb_a - max(bc, h_a) >= 0.03),
                     "reject": bool(h_a - bc < 0.03)}
    # oof combined score stored per item for the flagging arm
    for it, cb in zip(ev, prim["comb"].tolist(), strict=True):
        it["comb"] = cb
    for it in ev:
        it["hpred"] = scalar(it, PRIMARY_K)
    return res


def name_row_detection(book: hp.Book, names: list[hp.NameMention], info: list[dict], labels: list[int | None]) -> dict:
    views: dict[int, hp.PrefixView] = {}
    ev = []
    for n, inf, lab in zip(names, info, labels, strict=True):
        if lab is None or n.chapter >= MAX_CH:
            continue
        e = hypothesis_errors(book, n.chapter, n.start, n.text, n.self_id, 0, views)
        ev.append((lab, inf["conf"], e, n.chapter))
    y = np.array([x[0] for x in ev])
    conf = np.array([x[1] if x[1] is not None else 1.0 for x in ev])
    ch = np.array([x[3] for x in ev])
    F = np.array([[x[2][t] - hp.NEUTRAL for t in TYPES] for x in ev])
    s = F.mean(1)
    comb = crossfit_logistic(np.column_stack([conf, F]), y, ch) if conf.std() > 0 else crossfit_logistic(F, y, ch)
    A = hp.auc
    out = {"n_rows": len(ev), "n_wrong": int(y.sum()), "conf_distinct_values": int(len(set(conf.tolist()))),
           "auc_confidence": r4(A(y.tolist(), (-conf).tolist())), "auc_hpred": r4(A(y.tolist(), s.tolist())),
           "auc_combined": r4(A(y.tolist(), comb.tolist())),
           "auc_by_type": {t: r4(A(y.tolist(), F[:, i].tolist())) for i, t in enumerate(TYPES)},
           "note": "k=1 only: a name row has no ranked rival candidates in the store. Proxy label per amendment A3, not scene-state rows."}
    out["boot_hpred_minus_conf"] = boot_auc_diff(y, s, -conf, ch)
    return out


# ------------------------------------------------------------------------------------------------------- correction
def flag_sets(items: list[dict]) -> tuple[list[dict], dict[str, set[str]]]:
    acc = [it for it in items if it["errs"] is not None and it["cands"][0][1] >= THR and it["cands"][0][3] is not None and "comb" in it]
    n = max(1, round(FLAG_FRAC * len(acc)))
    top = lambda key: {it["mid"] for it in sorted(acc, key=key, reverse=True)[:n]}  # noqa: E731
    sets = {"hpred": top(lambda it: (it["hpred"], it["mid"])),
            "low_confidence": top(lambda it: (-it["cands"][0][1], it["mid"])),
            "hpred_plus_confidence": top(lambda it: (it["comb"], it["mid"]))}
    rng = random.Random(0)
    for sd in SEEDS:
        rng = random.Random(sd)
        sets[f"random_{sd}"] = {it["mid"] for it in rng.sample(acc, n)}
    return acc, sets


def redecide(it: dict) -> str | None:
    """Prefix-causal re-decision at read time c+1: argmax of p x (1 - error) over the top-3; None = withdrawn (p < THR)."""
    k = min(PRIMARY_K, len(it["cands"]))
    best = max(range(k), key=lambda i: (hp.rescore(it["cands"][i][1], it["errs"][i]), it["cands"][i][0]))
    return it["cands"][best][0] if it["cands"][best][1] >= THR else None


def pick_level(acc: list[dict], flagged: set[str]) -> dict:
    fixed_sw = fixed_wd = broken_sw = broken_wd = unk = same = 0
    for it in acc:
        if it["mid"] not in flagged:
            continue
        new = redecide(it)
        old_lab = it["cands"][0][3]
        if new == it["cands"][0][0]:
            same += 1
        elif new is None:
            fixed_wd += old_lab == 0
            broken_wd += old_lab == 1
        else:
            lab = next(c[3] for c in it["cands"] if c[0] == new)
            if lab is None:
                unk += 1
            elif old_lab == 0 and lab == 1:
                fixed_sw += 1
            elif old_lab == 1 and lab == 0:
                broken_sw += 1
    nfl = len(flagged)
    fixed, broken = fixed_sw + fixed_wd, broken_sw + broken_wd
    precision = sum(1 for it in acc if it["mid"] in flagged and it["cands"][0][3] == 0) / nfl
    return {"flagged": nfl, "flagged_wrong_pct": round(100 * precision, 2), "unchanged": same, "fixed_switch": fixed_sw, "fixed_withdrawn": fixed_wd,
            "broken_switch": broken_sw, "broken_withdrawn": broken_wd, "switched_to_unlabelled": unk,
            "fixed": fixed, "broken": broken, "net_per_100_flagged": round(100 * (fixed - broken) / nfl, 2),
            "fixed_strict_switch_only": fixed_sw, "broken_strict_switch_only": broken_sw + broken_wd,
            "fixed_over_broken": round(fixed / broken, 2) if broken else None}


def realise_arm(ds: w.Dataset, scorer, override: dict[str, str | None]) -> dict:
    """Run the shipped write path with a chooser that applies the re-decisions of the flagged mentions."""
    def factory(_st, _doc):
        def choose(scored, min_p):
            picks = {}
            for mid, sc in scored.items():
                if mid in override:
                    tgt = override[mid]
                    hit = next(((pr, p) for pr, p in sc if p.self_id == tgt), None) if tgt else None
                    picks[mid] = hit
                else:
                    pr, best = max(sc, key=lambda x: (x[0], x[1].self_id))
                    picks[mid] = (pr, best) if pr >= min_p else None
            return picks
        return choose

    cfg = {"base": "none", "tier": {"min_sources": 1, "thr": THR}, "chains": CHAINS}
    return L.units_of(ds, cfg, lambda _d: scorer, factory), cfg


def correction(ds: w.Dataset, items: list[dict]) -> dict:
    acc, sets = flag_sets(items)
    cur = pc.HybridScorer.default()
    byid = {it["mid"]: it for it in acc}
    systems: dict[str, dict] = {}
    base_units, cfg = realise_arm(ds, cur, {})
    ds.run.add("base", base_units)
    systems["base"] = ds.run.full("base")
    for name, fl in sets.items():
        ov = {mid: redecide(byid[mid]) for mid in fl}
        units, _ = realise_arm(ds, cur, ov)
        ds.run.add(name, units)
        systems[name] = ds.run.full(name)
        print("arm", name, {k: systems[name][k] for k in ("LEA_F1", "false_merge_per_100_pred_links", "pred_links")}, flush=True)
    keys = ("LEA_F1", "false_merge_per_100_pred_links", "pred_links", "linking_coverage_pct", "CoNLL_F1")
    out: dict = {"n_accepted_labelled_ch1_19": len(acc), "flag_fraction": FLAG_FRAC, "flagged_per_arm": len(sets["hpred"]),
                 "base": {k: systems["base"][k] for k in keys}, "arms": {}}
    for name, fl in sets.items():
        a = {"system": {k: systems[name][k] for k in keys}, "pick_level": pick_level(acc, fl),
             "delta_vs_base": {k: round(systems[name][k] - systems["base"][k], 3) for k in keys}}
        if not name.startswith("random_"):
            a["paired_halfsample_vs_base"] = fair.halfsample_paired(lambda ch, n=name: ds.run.light(n, ch), lambda ch: ds.run.light("base", ch), ds.run.units, HALF_DRAWS)
        out["arms"][name] = a
    rnd = [out["arms"][f"random_{s}"] for s in SEEDS]
    out["random_mean"] = {"delta_vs_base": {k: round(statistics.fmean(a["delta_vs_base"][k] for a in rnd), 3) for k in keys},
                          "net_per_100_flagged": round(statistics.fmean(a["pick_level"]["net_per_100_flagged"] for a in rnd), 2),
                          "fixed": round(statistics.fmean(a["pick_level"]["fixed"] for a in rnd), 1),
                          "broken": round(statistics.fmean(a["pick_level"]["broken"] for a in rnd), 1)}
    h = out["arms"]["hpred"]
    ps = h["pick_level"]
    hs = h["paired_halfsample_vs_base"]
    out["gate_b"] = {"arm": "hpred (H-pred alone, k=3, top 15%)", "fixed": ps["fixed"], "broken": ps["broken"],
                     "fixed_ge_2x_broken": bool(ps["fixed"] >= 2 * ps["broken"]), "d_LEA_F1": h["delta_vs_base"]["LEA_F1"],
                     "lea_ge_1": bool(h["delta_vs_base"]["LEA_F1"] >= 1.0), "d_false_merge_per_100": h["delta_vs_base"]["false_merge_per_100_pred_links"],
                     "false_merges_not_higher": bool(h["delta_vs_base"]["false_merge_per_100_pred_links"] <= 0),
                     "lea_ci95": hs["LEA_F1"]["ci95"],
                     "strict_switch_only": {"fixed": ps["fixed_strict_switch_only"], "broken": ps["broken_strict_switch_only"]}}
    out["gate_b"]["pass"] = bool(out["gate_b"]["fixed_ge_2x_broken"] and out["gate_b"]["lea_ge_1"] and out["gate_b"]["false_merges_not_higher"])
    out["cfg"] = cfg
    return out


# ------------------------------------------------------------------------------------------------------- leakage proof
def leakage_check(book_names: list[hp.NameMention], items: list[dict], texts: dict[str, str], full_errs: dict[str, list]) -> dict:
    """Recompute every hypothesis error from (a) a book truncated at c+1 and (b) a book whose chapters > c+1 are scrambled."""
    rng = random.Random(9)
    mism = {"truncated": 0, "poisoned": 0}
    checked = 0
    ids = sorted({n.self_id for n in book_names})
    for c in range(1, MAX_CH):
        its = [it for it in items if it["chapter"] == c and it["errs"] is not None]
        trunc = hp.Book([n for n in book_names if n.chapter <= c + 1])
        pois = hp.Book([n if n.chapter <= c + 1 else hp.NameMention(n.chapter, n.start, n.end, rng.choice(ids), "Mrs. Zed") for n in book_names])
        for kind, bk in (("truncated", trunc), ("poisoned", pois)):
            views: dict[int, hp.PrefixView] = {}
            for it in its:
                got = [hypothesis_errors(bk, c, it["pos"], texts[it["mid"]], s, 1, views) for s, *_ in it["cands"][:len(it["errs"])]]
                mism[kind] += int(got != full_errs[it["mid"]])
        checked += len(its)
    # the re-decision of a flagged link at read time c+1 is a function of the same errors, hence of chapters <= c+1 only
    return {"items_checked": checked, "mismatches_truncated_at_c_plus_1": mism["truncated"], "mismatches_future_poisoned": mism["poisoned"],
            "pass": mism["truncated"] == 0 and mism["poisoned"] == 0}


# ------------------------------------------------------------------------------------------------------------- main
def main() -> None:
    t0 = time.perf_counter()
    ds = w.Dataset("pp_dev").build()
    ds.load()
    doc = ds.docs[0]
    rows = pickle.loads((L.WORK / "rows_pp_dev.pkl").read_bytes())
    allrows = rows + pickle.loads((L.WORK / "rows_lb.pkl").read_bytes())
    probs = pickle.loads((L.WORK / "g_dev_probs.pkl").read_bytes())["probs"]
    n = len(rows)
    p_cur, p_gb = probs["current"][:n], probs["gbdt_packet"][:n]
    assert len(probs["current"]) == len(allrows)
    cur = pc.HybridScorer.default()
    assert max(abs(cur.prob(r["feats"]) - p) for r, p in zip(rows[:300], p_cur[:300], strict=True)) < 1e-9
    live = {p.mention.id: p.mention.text for p in doc.props}
    names, info = load_names(doc)
    book = hp.Book(names)
    assert book.last_chapter() <= MAX_CH, "names beyond ch20 would mean dev leakage"
    items = items_from_rows(rows, p_cur, p_gb)
    texts = {it["mid"]: live[it["mid"]] for it in items}
    kmax = max(KS)
    compute_item_errors(book, items, texts, kmax)
    print("errors computed", f"{time.perf_counter() - t0:.0f}s", flush=True)
    res: dict = {"label": "RND2 R2 H-pred on P&P dev ch1-20 (tuning split); CPU only, no model; amendments A1-A6 in RND2_PROGRESS.md",
                 "git_sha": L.git_sha(), "dev_only": True, "holdout_touched": False,
                 "n_pronoun_mentions": len(items), "n_name_rows": len(names)}
    res["detection_pronoun_links"] = detection(items, book)
    print("detection", json.dumps(res["detection_pronoun_links"]["gate_a"]), flush=True)
    lab = name_row_labels(ds, names)
    res["detection_name_rows"] = name_row_detection(book, names, info, lab)
    print("name rows", json.dumps(res["detection_name_rows"]), flush=True)
    full_errs = {it["mid"]: it["errs"] for it in items if it["errs"] is not None}
    res["leakage_test"] = leakage_check(names, items, texts, full_errs)
    print("leakage", res["leakage_test"], flush=True)
    res["candidate_level_auc_reference"] = {"shipped": L.auc(rows, p_cur), "gbdt_packet": L.auc(rows, p_gb)}
    res["correction"] = correction(ds, items)
    ga, gb, lk = res["detection_pronoun_links"]["gate_a"], res["correction"]["gate_b"], res["leakage_test"]["pass"]
    res["verdict"] = {"leakage_pass": lk, "gate_a_pass": ga["pass"], "gate_a_reject_rule_fired": ga["reject"], "gate_b_pass": gb["pass"],
                      "gate_c_holdout": "not run (instruction); pending",
                      "overall": "VOID (leakage)" if not lk else ("PASS (dev parts a,b; c pending)" if ga["pass"] and gb["pass"] else ("REJECT (AUC gain < 0.03)" if ga["reject"] else "FAIL"))}
    res["wallclock_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(res, indent=1) + "\n")
    print("verdict", res["verdict"], "wrote", OUT, flush=True)


if __name__ == "__main__":
    main()
