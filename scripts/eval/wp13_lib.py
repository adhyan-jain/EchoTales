"""WP13 shared pieces: gold labels for (pronoun, candidate Self) proposals, cross-fitted scorers, decision metrics, and a
realiser that runs a learned scorer and/or a collective chooser through the real write path.

Labels come from the fair harness's own gold and alignment (`fair.align_unit`), never from a model:
  * the gold entity of a pronoun is the gold cluster of the gold mention its span aligns to;
  * the gold entity of a candidate Self is the plurality gold cluster of that Self's aligned name mentions in the
    names-only ("none") state. A Self with no aligned anchor, or a pronoun that aligns to no gold mention, is
    *unlabelled* and counted as such (never silently scored as wrong).
`false_pairs` for linking a pronoun to a Self is the exact number of the Self's aligned anchors with a different gold
cluster, i.e. the pairwise false merges that single link would add (B4 metric, not the majority proxy).

Dev only: P&P ch 1-20 and LitBank-80 (i%5 != 0). Nothing here reads P&P test or the LitBank holdout; the frozen scoring
goes through scripts/eval/fair_compare.py.
"""

from __future__ import annotations

import collections
import json
import pickle
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import wp11_lib as w  # noqa: E402
from echotales.core.enums import ResolutionMethod  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import collective as col  # noqa: E402
from echotales.pipeline.anaphora import learned_scorer as ls  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora import provisional_chains as pcn  # noqa: E402
from echotales.pipeline.anaphora.fcoref_evidence import _story_block_layout  # noqa: E402
from echotales.pipeline.eval import fair  # noqa: E402

WORK = ROOT / "data/scratch/replan/wp13"
FOLDS = 5
HHC_THR = 0.15  # hybrid_high_coverage operating point (hybrid_frozen_configs.json), the matched-coverage reference


def chapter_text(store: Store, nid: str):
    cache: dict[float, str] = {}

    def text_of(ch: float) -> str:
        if ch not in cache:
            obj = store.get_chapter(nid, ch)
            cache[ch] = _story_block_layout(obj.blocks)[0] if obj is not None else ""
        return cache[ch]

    return text_of


def unit_of(ds: w.Dataset, doc: w.Doc, m) -> object:
    return int(m.chapter) if ds.kind.startswith("pp_") else doc.uid


def label_doc(ds: w.Dataset, doc: w.Doc) -> list[dict]:
    """One row per unviolated proposal of `doc` with its gold label (None when unlabelled) and exact false-pair count."""
    st = Store(str(doc.none_db))
    text_of = chapter_text(st, doc.nid)
    live = [p for p in doc.props if not p.violations]
    ls.augment(doc.props, st, doc.nid, text_of)  # packet features go onto every proposal, rejected or not
    gold = ds.run.gold
    anchors: dict[object, list] = collections.defaultdict(list)
    for m in st.get_mentions(doc.nid):
        if m.target_id and m.entity_label in (None, "", "character", "person"):
            anchors[unit_of(ds, doc, m)].append((m.offset, m.offset + len(m.text), m.target_id))
    self_gold: dict[object, dict[str, collections.Counter]] = {}
    for u, spans in anchors.items():
        ua = fair.align_unit(u, gold.get(u, []), spans, relaxed=True)
        gmap = dict(ua.gold)
        per: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
        for gk, sc, kind in ua.sys:
            if kind != "lost":
                per[sc][gmap[gk]] += 1
        self_gold[u] = per
    pron_units: dict[object, list] = collections.defaultdict(list)
    for p in live:
        m = p.mention
        pron_units[unit_of(ds, doc, m)].append((m.offset, m.offset + len(m.text), "p"))
    pron_gold: dict[tuple, str] = {}
    for u, spans in pron_units.items():
        uniq = sorted(set(spans))
        ua = fair.align_unit(u, gold.get(u, []), uniq, relaxed=True)
        gmap = dict(ua.gold)
        for (a, b, _c), (gk, _sc, kind) in zip(uniq, ua.sys, strict=True):
            if kind != "lost":
                pron_gold[(u, a, b)] = gmap[gk]
    rows = []
    for p in live:
        m = p.mention
        u = unit_of(ds, doc, m)
        g = pron_gold.get((u, m.offset, m.offset + len(m.text)))
        cnt = self_gold.get(u, {}).get(p.self_id)
        label = false_pairs = n_anchor = None
        if g is not None and cnt:
            top = cnt.most_common(1)[0][0]
            label = int(g == top)
            n_anchor = sum(cnt.values())
            false_pairs = n_anchor - cnt.get(g, 0)
        rows.append({"ds": ds.kind, "doc": doc.uid, "unit": str(u), "mid": m.id, "self": p.self_id, "feats": dict(p.feats), "label": label,
                     "false_pairs": false_pairs, "n_anchor": n_anchor, "n_sources": p.n_sources, "pos": m.offset,
                     "group": f"{ds.kind}:{u}" if ds.kind.startswith("pp_") else f"lb:{doc.uid}"})
    st.close()
    return rows


def build_rows(kind: str, cache: bool = True) -> tuple[w.Dataset, list[dict]]:
    ds = w.Dataset(kind).build()
    ds.load()
    f = WORK / f"rows_{kind}.pkl"
    if cache and f.exists():
        return ds, pickle.loads(f.read_bytes())
    rows: list[dict] = []
    for d in ds.docs:
        rows.extend(label_doc(ds, d))
    WORK.mkdir(parents=True, exist_ok=True)
    f.write_bytes(pickle.dumps(rows))
    return ds, rows


def fold_of_group(rows: list[dict]) -> dict[str, int]:
    """Deterministic grouped folds: P&P by chapter number, LitBank by sorted document order, so no unit straddles folds."""
    groups = sorted({r["group"] for r in rows}, key=lambda g: (g.split(":")[0], int(g.split(":")[1]) if g.split(":")[1].isdigit() else 0, g))
    return {g: i % FOLDS for i, g in enumerate(groups)}


# ----------------------------------------------------------------------------------------------- scorers, cross-fit
BASE_NAMES = None  # filled from the HybridScorer below


def base_names() -> list[str]:
    return list(pc.HybridScorer.default().names)


def model_defs() -> dict[str, tuple[str, list[str] | None]]:
    """name -> (kind, feature subset or None = all). `current` is the shipped fixed logistic, not refit."""
    return {"logistic_base": ("logistic", base_names()), "logistic_packet": ("logistic", None), "gbdt_packet": ("gbdt", None)}


def crossfit(rows: list[dict]) -> tuple[dict[str, list[float]], dict[str, dict[int, object]]]:
    """Out-of-fold probability per row for every model, plus the per-fold fitted models (labelled rows fit; all rows score)."""
    fold = fold_of_group(rows)
    cur = pc.HybridScorer.default()
    out: dict[str, list[float]] = {"current": [cur.prob(r["feats"]) for r in rows]}
    models: dict[str, dict[int, object]] = {"current": {k: cur for k in range(FOLDS)}}
    for name, (kind, sub) in model_defs().items():
        probs = [0.0] * len(rows)
        models[name] = {}
        for k in range(FOLDS):
            train = [(r["feats"] if sub is None else {n: r["feats"].get(n, 0.0) for n in sub}, r["label"]) for r in rows
                     if r["label"] is not None and fold[r["group"]] != k]
            sc = ls.fit_structured(train, kind)
            models[name][k] = sc
            idx = [i for i, r in enumerate(rows) if fold[r["group"]] == k]
            for i, p in zip(idx, sc.prob_many([rows[i]["feats"] for i in idx]), strict=True):
                probs[i] = p
        out[name] = probs
    return out, models


def fold_get(fold: dict[str, int], group: str) -> int:
    """Fold of a group; a unit with no proposals (so no row) gets a stable hash fold instead of a KeyError."""
    import zlib

    return fold[group] if group in fold else zlib.crc32(group.encode()) % FOLDS


class FoldScorer:
    """Cross-fit scorer for one P&P database spanning many chapters: `resolve_model` asks for the chapter's fold."""

    def __init__(self, models: dict[int, object], fold: dict[str, int], prefix: str) -> None:
        self.models, self.fold, self.prefix = models, fold, prefix

    def for_chapter(self, ch: float):
        return self.models[fold_get(self.fold, f"{self.prefix}:{int(ch)}")]


# ---------------------------------------------------------------------------------------------------- metrics
def auc(rows: list[dict], probs: list[float]) -> float | None:
    from sklearn.metrics import roc_auc_score

    ys = [(r["label"], p) for r, p in zip(rows, probs, strict=True) if r["label"] is not None]
    if len({y for y, _ in ys}) < 2:
        return None
    return round(float(roc_auc_score([y for y, _ in ys], [p for _, p in ys])), 4)


def ece(pairs: list[tuple[int, float]], bins: int = 10) -> float | None:
    if not pairs:
        return None
    tot = 0.0
    for b in range(bins):
        sel = [(y, p) for y, p in pairs if (min(int(p * bins), bins - 1)) == b]
        if sel:
            tot += len(sel) / len(pairs) * abs(sum(y for y, _ in sel) / len(sel) - sum(p for _, p in sel) / len(sel))
    return round(tot, 4)


def mention_picks(rows: list[dict], probs: list[float]) -> list[tuple[dict, float]]:
    """Argmax candidate per mention (ties by self id), over labelled mentions only: the unit the pipeline decides on."""
    best: dict[tuple, tuple[float, dict]] = {}
    for r, p in zip(rows, probs, strict=True):
        if r["label"] is None:
            continue
        k = (r["ds"], r["doc"], r["mid"])
        if k not in best or (p, r["self"]) > (best[k][0], best[k][1]["self"]):
            best[k] = (p, r)
    return [(r, p) for p, r in best.values()]


def decision_at(picks: list[tuple[dict, float]], thr: float) -> dict:
    acc = [(r, p) for r, p in picks if p >= thr]
    fp = sum(r["false_pairs"] for r, _ in acc)
    pairs = sum(r["n_anchor"] for r, _ in acc)
    wrong = sum(1 for r, _ in acc if r["label"] == 0)
    n = len(picks)
    return {"thr": round(thr, 4), "mentions": n, "accepted": len(acc), "coverage_pct": round(100 * len(acc) / n, 2) if n else None,
            "precision_pct": round(100 * (len(acc) - wrong) / len(acc), 2) if acc else None, "wrong_links": wrong,
            "false_pairs_exact": fp, "pairs_added": pairs, "false_pair_pct": round(100 * fp / pairs, 2) if pairs else None,
            "false_merges_per_100_links": round(100 * wrong / len(acc), 2) if acc else None}


def thr_for_coverage(picks: list[tuple[dict, float]], target_pct: float) -> float:
    ps = sorted((p for _r, p in picks), reverse=True)
    k = max(1, round(target_pct / 100 * len(ps)))
    return ps[min(k, len(ps)) - 1]


# ------------------------------------------------------------------------------------------------------ realiser
def realise(ds: w.Dataset, doc: w.Doc, cfg: dict, scorer, chooser_factory=None, links_out: list | None = None) -> list:
    """`w.Doc.realise` with a learned scorer (cfg["scorer"] given as `scorer`) and an optional collective chooser."""
    tmp = WORK / f"tmp13_{doc.uid}.db"
    WORK.mkdir(parents=True, exist_ok=True)
    shutil.copy(doc.none_db if cfg["base"] == "none" else doc.src_db, tmp)
    st = Store(str(tmp))
    if cfg.get("tier"):
        t = cfg["tier"]
        sel = [p for p in doc.props if p.n_sources >= t["min_sources"]]
        chooser = chooser_factory(st, doc) if chooser_factory else None
        pc.apply_proposals(st, doc.nid, sel, scorer, min_p=t["thr"], chooser=chooser)
        if links_out is not None:
            links_out.extend((doc.uid, r[0], r[1]) for r in st.conn.execute(
                "SELECT id, target_id FROM mention WHERE method=? AND target_id IS NOT NULL", (ResolutionMethod.PRONOUN_PROPOSAL.value,)))
    if cfg.get("chains") is not None:
        pcn.apply_chains(st, doc.nid, doc.cands, ds.chain_scorer if ds.kind.startswith("pp_") else ds.fold_of[doc.uid], min_p=cfg["chains"])
        pcn.merge_provisional_by_designation(st, doc.nid)
    from echotales.pipeline.eval.litbank import system_mentions as lb_sys

    out = w.fc.db_spans(tmp, doc.nid) if doc.uid.startswith("pp") else lb_sys(st, doc.nid, persons_only=True)
    st.close()
    tmp.unlink(missing_ok=True)
    return out


def units_of(ds: w.Dataset, cfg: dict, scorer_of, chooser_factory=None, links_out: list | None = None) -> dict:
    """Same shape as `Dataset.units_of`; `scorer_of(doc)` returns the scorer to use for that document."""
    if ds.kind.startswith("pp_"):
        d = ds.docs[0]
        lo, hi = (1, 20) if ds.kind == "pp_dev" else (21, 61)
        return w.fc.spans4_to_units(realise(ds, d, cfg, scorer_of(d), chooser_factory, links_out), lo, hi)
    out = {}
    for d in ds.docs:
        sp = realise(ds, d, cfg, scorer_of(d), chooser_factory, links_out)
        out[d.uid] = [(a, b, f"{d.uid}:{cl}") for a, b, cl in sp]
    return out


def score_units(ds: w.Dataset, name: str, units: dict, cfg_note: dict) -> dict:
    ds.run.add(name, units)
    m = ds.run.full(name)
    keys = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "pred_links", "false_merge_links", "false_merge_per_100_pred_links",
            "split_per_100_gold_links", "linking_coverage_pct", "linked_aligned_mentions")
    res = {k: m[k] for k in keys}
    res["cfg"] = cfg_note
    ds.results[name] = res
    return res


def git_sha() -> str:
    return w.package_version()


def dump(path: Path, obj: dict) -> None:
    path.write_text(json.dumps(obj, indent=1) + "\n")


# ----------------------------------------------------------------------------------------- frozen-config systems
FROZEN = ROOT / "data/eval/replan/wp13_frozen_configs.json"


def dev_rows() -> list[dict]:
    """Labelled dev rows (P&P ch 1-20 + LitBank-80). Cached pickles are the dev builds; test is never read here."""
    rows: list[dict] = []
    for kind in ("pp_dev", "lb"):
        f = WORK / f"rows_{kind}.pkl"
        rows.extend(pickle.loads(f.read_bytes()) if f.exists() else build_rows(kind)[1])
    return rows


def prepare(ds: w.Dataset) -> None:
    """Add the packet features to every proposal of every document (the scored feature vector of a learned scorer)."""
    for d in ds.docs:
        st = Store(str(d.none_db))
        ls.augment(d.props, st, d.nid, chapter_text(st, d.nid))
        st.close()


def _scorer_for(ds: w.Dataset, name: str, rows: list[dict]):
    """(scorer_of(doc), tag). `current`: the shipped logistic. A learned arm: the cross-fit fold model for any dev document
    (the model never saw it); the single all-dev fit for P&P test (which no model has seen)."""
    if name == "current":
        cur = pc.HybridScorer.default()
        return (lambda _d: cur), "shipped logistic"
    kind, sub = model_defs()[name]
    labelled = [(r["feats"] if sub is None else {n: r["feats"].get(n, 0.0) for n in sub}, r["label"]) for r in rows if r["label"] is not None]
    if ds.kind == "pp_test":
        full = ls.fit_structured(labelled, kind)
        return (lambda _d: full), "fit on all labelled dev rows (P&P ch1-20 + LitBank-80)"
    _probs, models = crossfit(rows)
    fold = fold_of_group(rows)
    if ds.kind == "pp_dev":
        fs = FoldScorer(models[name], fold, "pp_dev")
        return (lambda _d: fs), "5-fold cross-fit"
    return (lambda d: models[name][fold_get(fold, f"lb:{d.uid}")]), "5-fold cross-fit (by document)"


def wp13_systems(kind: str, view: str = "person") -> dict:
    """Frozen WP13 systems as `name -> units`, built through the real write path (apply_proposals + chains) like wp11_systems."""
    cfgs = json.loads(FROZEN.read_text())["configs"] if FROZEN.exists() else {}
    if not cfgs:
        return {}
    ds = w.Dataset(kind).build(view)
    ds.load()
    prepare(ds)
    rows = dev_rows()
    out = {}
    cache: dict[str, object] = {}
    for name, c in cfgs.items():
        c = c["config"]
        key = c["scorer"]
        if key not in cache:
            cache[key] = _scorer_for(ds, key, rows)[0]
        scorer_of = cache[key]
        cfg = {"base": "none", "tier": {"min_sources": 1, "thr": c["thr"]}, "chains": c["chains"]}
        factory = None
        if c.get("mode"):
            from wp13_h_dev import name_context_index

            def factory(st, doc, c=c):
                return col.make_chooser(c["mode"], weights=col.Weights(**c.get("weights", {})), store=st, novel_id=doc.nid,
                                        name_contexts=name_context_index(st, doc.nid))
        out[name] = units_of(ds, cfg, scorer_of, factory)
    return out
