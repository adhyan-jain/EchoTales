"""LitBank untouched holdout for the WP2 hybrid and learned speaker (80 docs, i%5!=0; nothing here was tuned on it).

Runnable sources only: EGIS (none/high_precision/balanced/experimental), raw f-coref, the frozen hybrid
operating points and the frozen learned-speaker variant. BookNLP is not runnable here (see replan log), so it is
absent. The 20 docs with i%5==0 are the older E1 dev docs; `--smoke` runs 6 of them to test the plumbing only.

Also measures quote-speaker accuracy against the LitBank quotation layer (gold speaker -> LitBank coref cluster
-> system Self by the EGIS-linked gold mentions), heuristic vs the learned model trained on P&P dev only.

    HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site ECHOTALES_LLM_MODE=stub python scripts/eval/hybrid_litbank.py [--smoke]
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import random
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import egis_verify as ev  # noqa: E402
import fastcoref_compat  # noqa: E402
import oracle_decomposition as od  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora.discourse import (  # noqa: E402
    _QUOTE_RE,
    OPERATING_POINTS,
    config_for,
    link_pronouns_discourse,
    retract_discourse_links,
)
from echotales.pipeline.anaphora.fcoref_evidence import (  # noqa: E402
    FCorefPredictor,
    apply_coref_evidence,
)
from echotales.pipeline.config import Settings  # noqa: E402
from echotales.pipeline.eval.litbank import ingest_document, parse_document  # noqa: E402
from echotales.pipeline.eval.litbank import score as score_litbank  # noqa: E402
from echotales.pipeline.eval.litbank import system_mentions as lb_sys  # noqa: E402
from echotales.pipeline.mentions.lexicon import Lexicon  # noqa: E402
from echotales.pipeline.mentions.runner import detect_mentions  # noqa: E402
from echotales.pipeline.resolve.runner import resolve_novel  # noqa: E402

QUOTES = ROOT / "data/external/litbank/quotations/tsv"
KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "MUC_F1", "B3_F1", "CEAFe_F1")


def _alnum(text: str) -> tuple[str, list[int]]:
    out, idx = [], []
    for i, c in enumerate(text):
        if c.isalnum():
            out.append(c.lower())
            idx.append(i)
    return "".join(out), idx


def gold_quotes(doc: str, text: str, gms: list) -> list[tuple[int, int, str]]:
    """[(char start, char end, gold coref cluster)] for quotes whose speaker maps to a LitBank coref cluster."""
    ann = QUOTES / f"{doc}_brat.ann"
    if not ann.exists():
        return []
    stream, idx = _alnum(text)
    names: dict[str, str] = {}
    for g in sorted(gms, key=lambda g: g.start):
        names.setdefault(re.sub(r"[^A-Za-z0-9]+", "_", g.surface).strip("_").lower(), g.cluster)
    spans: dict[str, tuple[int, int]] = {}
    speaker: dict[str, str] = {}
    cur = 0
    for line in ann.read_text(encoding="utf-8").splitlines():
        p = line.split("\t")
        if p[0] == "QUOTE" and len(p) >= 7:
            s, _ = _alnum(p[6])
            pos = stream.find(s, max(cur - 50, 0)) if len(s) >= 6 else -1
            if pos >= 0:
                spans[p[1]] = (idx[pos], idx[pos + len(s) - 1] + 1)
                cur = pos + len(s)
        elif p[0] == "ATTRIB" and len(p) >= 3:
            speaker[p[1]] = re.sub(r"[^A-Za-z0-9]+", "_", p[2].rsplit("-", 1)[0]).strip("_").lower()
    return [(a, b, names[speaker[q]]) for q, (a, b) in spans.items() if q in speaker and speaker[q] in names]


def speaker_eval(store: Store, nid: str, text: str, gq: list, gms: list, cfgs: dict) -> dict[str, tuple[int, int]]:
    """(n, correct) of the attributed speaker per config on this doc's gold-mapped quotes."""
    if not gq:
        return {k: (0, 0) for k in cfgs}
    sys_quotes = [(m.start(), m.end()) for m in _QUOTE_RE.finditer(text)]
    # Gold cluster -> system Self by the EGIS-linked mentions exactly on that cluster's gold spans.
    linked = {(m.offset, m.offset + len(m.text)): m.target_id for m in store.get_mentions(nid) if m.target_id}
    votes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for g in gms:
        t = linked.get((g.start, g.end))
        if t:
            votes[g.cluster][t] += 1
    gold_self = {c: v.most_common(1)[0][0] for c, v in votes.items()}
    qmap = {}
    for a, b, cl in gq:
        if cl not in gold_self:
            continue
        for qi, (qa, qb) in enumerate(sys_quotes):
            ov = min(b, qb) - max(a, qa)
            if ov > 0 and ov >= 0.5 * (qb - qa):
                qmap[qi] = gold_self[cl]
                break
    out = {}
    for name, cfg in cfgs.items():
        trace: list = []
        link_pronouns_discourse(store, nid, config=cfg, trace=trace)
        retract_discourse_links(store, nid)
        n = ok = 0
        for t in trace:
            if t["quote"] in qmap and t["block"] == 0:
                n += 1
                ok += int(t["speaker"] == qmap[t["quote"]])
        out[name] = (n, ok)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--halfsample", type=int, default=100)
    a = ap.parse_args()
    fastcoref_compat.apply()
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (ev.LITBANK_BASE / "brat").glob("*_brat.txt"))
    docs = [d for i, d in enumerate(all_docs) if i % 5 != 0]
    if a.smoke:
        docs = [d for i, d in enumerate(all_docs) if i % 5 == 0][:6]
    cached = ev._load_cached_spans(ev.SRC_E1_DIR / "litbank_e1.db")
    replay = ev.StoredReplayDetector(cached)
    predictor = FCorefPredictor(device="cpu")
    lex = Lexicon()
    cfg = Settings(mentions_detector="multichannel", lexicon_path=ev.ROOT / "data" / "lexicon.yaml")
    scorer = pc.HybridScorer.default()
    ops = scorer.meta["operating_points"]
    variants = [*(f"egis_{p}" for p in ("none", *OPERATING_POINTS)), "fcoref_raw", "egis_balanced_learned_speaker", *(f"hybrid_{k}" for k in ops)]
    sys_by: dict[str, dict[str, list]] = {v: {} for v in variants}
    parsed: dict = {}
    spk = {"heuristic": [0, 0], "learned": [0, 0]}
    spk_cfgs = {"heuristic": config_for("experimental"), "learned": dataclasses.replace(config_for("experimental"), learned_speaker=True, learned_speaker_min_p=0.0)}
    n_gold_quotes = 0
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "lb.db")
        replay.reset()
        for i, d in enumerate(docs, 1):
            nid = f"litbank-{d}"
            txt, gms = parse_document(ev.LITBANK_BASE / "brat" / f"{d}_brat.txt", ev.LITBANK_BASE / "conll" / f"{d}_brat.conll", ev.LITBANK_BASE / "brat" / f"{d}_brat.ann")
            parsed[d] = (txt, gms)
            ingest_document(store, nid, txt)
            detect_mentions(nid, store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
            resolve_novel(nid, store, lexicon=lex, settings=cfg)
            apply_coref_evidence(store, nid, predictor=predictor, conflict_policy="decline")
            store.conn.commit()
            sys_by["egis_none"][d] = lb_sys(store, nid, persons_only=True)
            for point in OPERATING_POINTS:
                link_pronouns_discourse(store, nid, config=config_for(point))
                sys_by[f"egis_{point}"][d] = lb_sys(store, nid, persons_only=True)
                retract_discourse_links(store, nid)
            link_pronouns_discourse(store, nid, config=dataclasses.replace(config_for("balanced"), learned_speaker=True, learned_speaker_min_p=0.0))
            sys_by["egis_balanced_learned_speaker"][d] = lb_sys(store, nid, persons_only=True)
            retract_discourse_links(store, nid)
            clusters = pc.predict_chapter_clusters(store, nid, predictor, [1.0])
            sys_by["fcoref_raw"][d] = [(s0, s1, f"fc{ci}") for ci, cl in enumerate(clusters[1.0]) for s0, s1 in cl]
            props, _ = pc.build_proposals(store, nid, clusters, chapters=[1.0])
            for name, thr in ops.items():
                pc.apply_proposals(store, nid, props, scorer, min_p=thr)
                sys_by[f"hybrid_{name}"][d] = lb_sys(store, nid, persons_only=True)
                pc.retract_proposal_links(store, nid)
            gq = gold_quotes(d, txt, gms)
            n_gold_quotes += len(gq)
            for k, (n, ok) in speaker_eval(store, nid, txt, gq, gms, spk_cfgs).items():
                spk[k][0] += n
                spk[k][1] += ok
            if i % 10 == 0:
                print(f"[{i}/{len(docs)}] {time.perf_counter() - t0:.0f}s", flush=True)
        store.close()

    def score_set(ds: list[str], v: str) -> dict:
        sc = score_litbank({d: (parsed[d][1], sys_by[v][d]) for d in ds}, prop_only=False, key_restricted=False)
        gm, sm = ev._litbank_maps(parsed, ds, {d: sys_by[v][d] for d in ds})
        wm = ev._wrong_merges(gm, sm)
        n = max(len(gm), 1)
        return {**{k: sc[k] for k in KEYS}, "wrong_per_100_gold": round(100 * wm["wrong"] / n, 2), "wrong_per_100_linked": wm["rate_pct"],
                "linked_coverage_pct": round(100 * wm["linked"] / n, 2), "merge_precision_pct": round(100 - wm["rate_pct"], 2),
                "wrong_merged_mentions": wm["wrong"], "linked_mentions": wm["linked"], "split": od.split_stats({k: v for k, v in gm.items()}, sm), "n_gold": len(gm)}

    res: dict = {"docs": len(docs), "label": "untouched-holdout (never tuned on)" if not a.smoke else "SMOKE ONLY",
                 "systems": {v: score_set(docs, v) for v in variants}}
    stat = ("LEA_F1", "CoNLL_F1", "wrong_per_100_gold", "linked_coverage_pct")
    hyb = [f"hybrid_{k}" for k in ops]
    focus = [*hyb, "egis_experimental", "egis_balanced", "egis_balanced_learned_speaker", "fcoref_raw"]
    rng = random.Random(11)
    hs: dict[str, list] = {k: [] for k in focus}
    for _ in range(a.halfsample):
        keep = rng.sample(docs, len(docs) // 2)
        for k in focus:
            hs[k].append(score_set(keep, k))
    pairs = [(h, o) for h in hyb for o in ("egis_experimental", "fcoref_raw")] + [("hybrid_balanced", "egis_balanced"), ("egis_balanced_learned_speaker", "egis_balanced")]
    per_doc = {k: {d: score_set([d], k) for d in docs} for k in focus}
    paired, perm = {}, {}
    for x, y in pairs:
        ent = {}
        for m in stat:
            d = [u[m] - v[m] for u, v in zip(hs[x], hs[y], strict=True)]
            sd = statistics.stdev(d) * 0.5**0.5 if len(d) > 1 else 0.0
            pdiff = res["systems"][x][m] - res["systems"][y][m]
            ent[m] = {"point": round(pdiff, 2), "sd": round(sd, 2), "ci95": [round(pdiff - 1.96 * sd, 2), round(pdiff + 1.96 * sd, 2)]}
        paired[f"{x}-{y}"] = ent
        perm[f"{x}-{y}"] = {}
        for m in ("LEA_F1", "wrong_per_100_gold"):
            dd = [per_doc[x][d][m] - per_doc[y][d][m] for d in docs]
            obs = statistics.fmean(dd)
            r = random.Random(5)
            hits = sum(abs(statistics.fmean(v if r.random() < 0.5 else -v for v in dd)) >= abs(obs) - 1e-12 for _ in range(2000))
            perm[f"{x}-{y}"][m] = {"mean_doc_diff": round(obs, 3), "n_docs": len(dd), "p_two_sided": round((1 + hits) / 2001, 4), "draws": 2000}
    res["paired_halfsample"] = {"draws": a.halfsample, "note": "doc-level half samples; spread x sqrt(0.5)", "diffs": paired}
    res["paired_permutation_doc_sign_flip"] = perm
    gate = {}
    base = res["systems"]["fcoref_raw"]
    for h in hyb:
        s = res["systems"][h]
        red = 100 * (base["wrong_per_100_gold"] - s["wrong_per_100_gold"]) / max(base["wrong_per_100_gold"], 1e-9)
        gate[f"{h}_vs_fcoref_raw"] = {"wrong_reduction_pct": round(red, 1), "lea_loss": round(base["LEA_F1"] - s["LEA_F1"], 2), "pass_B_checker": bool(red >= 25 and base["LEA_F1"] - s["LEA_F1"] <= 3)}
    res["gate_B_checker_litbank"] = gate
    runnable = {k: res["systems"][k]["LEA_F1"] for k in ("fcoref_raw", "egis_none", "egis_high_precision", "egis_balanced", "egis_experimental", "egis_balanced_learned_speaker")}
    best = max(runnable, key=runnable.get)
    res["R024_lea_gap"] = {"best_local_runnable_baseline": best, "its_LEA_F1": runnable[best], "gap_by_config": {h: round(res["systems"][h]["LEA_F1"] - runnable[best], 2) for h in hyb}}
    res["speaker_accuracy_litbank_quotation_layer"] = {"gold_quotes_mapped_to_cluster": n_gold_quotes, **{k: {"n": n, "correct": ok, "acc_pct": round(100 * ok / max(n, 1), 1)} for k, (n, ok) in spk.items()},
                                                       "note": "heuristic vs learned (weights fitted on P&P dev only), experimental operating point; quotes whose speaker's coref cluster has an EGIS-linked mention"}
    res["runtime_s"] = round(time.perf_counter() - t0, 1)
    dest = ROOT / "data/eval/replan/hybrid_litbank.json" if not a.smoke else ROOT / "data/scratch/final/_hybrid_litbank_smoke.json"
    dest.write_text(json.dumps(res, indent=1) + "\n")
    for v in variants:
        print(v, {k: res["systems"][v][k] for k in stat})
    print("speaker", res["speaker_accuracy_litbank_quotation_layer"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
