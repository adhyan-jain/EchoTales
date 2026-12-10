"""WP11 shared pieces: states for P&P and LitBank-80, config application, fair-harness scoring.

One code path serves dev tuning and the frozen scoring. A config is a dict:
  base   "hhc" (WP2 hybrid_high_coverage pronoun links already applied) or "none" (those links retracted)
  tier   {"min_sources": k, "thr": p}  pronoun links promoted only when >= k independent systems back the (pronoun, Self)
  chains float | None  WP5 provisional chains at this threshold (+ designation merge)
  attach {"sources": [...], "min_sources": k} | None  chain-nominal attachment (chain_attach.py)
Every state is produced by calling the real write paths on a private copy of the saved DB, scored with the fair harness
(`echotales.pipeline.eval.fair` through `fair_compare.Run`), and discarded; no analytic shortcut.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import fair_compare as fc  # noqa: E402
import wp5_lib as wl  # noqa: E402
import wp5_prepare as prep  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import chain_attach as ca  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora import provisional_chains as pcn  # noqa: E402
from echotales.pipeline.anaphora.speaker_model import CrossFitModel, SpeakerModel  # noqa: E402
from echotales.pipeline.eval import fair  # noqa: E402
from echotales.pipeline.eval.bookcoref import split_into_chapters  # noqa: E402
from echotales.pipeline.eval.litbank import system_mentions as lb_sys  # noqa: E402

WORK = ROOT / "data/scratch/replan/wp11"
NOVEL = fc.NOVEL
SOURCES = ("fcoref", "booknlp")
ALL_SRC = ("discourse", "fcoref", "booknlp")


def _cl(raw) -> list[list[tuple[int, int]]]:
    return [[(int(a), int(b)) for a, b in cl] for cl in raw]


class Doc:
    """One database to score: a P&P chapter range or one LitBank doc."""

    def __init__(self, uid: str, src_db: Path, nid: str, chapters: list[float], srcs: dict[str, dict[float, list]], scorer) -> None:
        self.uid, self.src_db, self.nid, self.chapters, self.srcs, self.scorer = uid, src_db, nid, chapters, srcs, scorer
        self.none_db = WORK / f"{uid}.none.db"
        self.props: list | None = None
        self.cands: list | None = None

    def make_none(self) -> None:
        WORK.mkdir(parents=True, exist_ok=True)
        if not self.none_db.exists():
            shutil.copy(self.src_db, self.none_db)
            st = Store(str(self.none_db))
            pc.retract_proposal_links(st, self.nid)
            st.close()

    def load(self) -> None:
        """Proposals (discourse + f-coref + BookNLP) and chain candidates, both built once on the states they apply to."""
        self.make_none()
        st = Store(str(self.none_db))
        self.props, _n = pc.build_proposals(st, self.nid, self.srcs["fcoref"], chapters=self.chapters,
                                            extra_clusters={"booknlp": self.srcs["booknlp"]})
        st.close()
        st = Store(str(self.src_db))
        self.cands, _rep = pcn.build_chain_candidates(st, self.nid, self.srcs["fcoref"], chapters=self.chapters)
        st.close()

    def realise(self, cfg: dict, chain_scorer: SpeakerModel) -> list:
        """Apply `cfg` to a private copy, return the person mention spans (chapter, a, b, cluster), retract nothing: copy is dropped."""
        tmp = WORK / f"tmp_{self.uid}.db"
        shutil.copy(self.none_db if cfg["base"] == "none" else self.src_db, tmp)
        st = Store(str(tmp))
        if cfg.get("tier"):
            t = cfg["tier"]
            sel = [p for p in self.props if p.n_sources >= t["min_sources"]]
            pc.apply_proposals(st, self.nid, sel, self.scorer, min_p=t["thr"])
        if cfg.get("chains") is not None:
            pcn.apply_chains(st, self.nid, self.cands, chain_scorer, min_p=cfg["chains"])
            pcn.merge_provisional_by_designation(st, self.nid)
        if cfg.get("attach"):
            a = cfg["attach"]
            atts, _r = ca.build_attachments(st, self.nid, {n: self.srcs[n] for n in a["sources"]}, chapters=self.chapters)
            ca.apply_attachments(st, self.nid, atts, min_sources=a["min_sources"])
        out = fc.db_spans(tmp, self.nid) if self.uid.startswith("pp") else lb_sys(st, self.nid, persons_only=True)
        st.close()
        tmp.unlink(missing_ok=True)
        return out


def _wp5_pp_scorer() -> SpeakerModel:
    d = json.loads((ROOT / "data/eval/replan/wp5_chain_scorers.json").read_text())["pp_test"]
    return SpeakerModel(d["features"], d["mean"], d["scale"], d["coef"], d["intercept"], d.get("meta"))


class Dataset:
    def __init__(self, kind: str) -> None:
        self.kind = kind  # pp_dev | pp_test | lb
        self.docs: list[Doc] = []
        self.chain_scorer: object = None
        self.run: fc.Run | None = None
        self.results: dict[str, dict] = {}
        self.sys_units: dict[str, dict] = {}

    # ------------------------------------------------------------------------------------------ construction
    def build(self, view: str = "person") -> Dataset:
        return self._build_pp() if self.kind.startswith("pp_") else self._build_lb(view)

    def _build_pp(self) -> Dataset:
        import booknlp_proposals as bp

        split = self.kind
        lo, hi = (1, 20) if split == "pp_dev" else (21, 61)
        doc, gold = fc.pp_gold(lo, hi)
        chapters = split_into_chapters(doc.tokens)
        cache = json.loads((fc.FINAL / ("fcoref_dev_clusters.json" if split == "pp_dev" else "fcoref_test_clusters.json")).read_text())
        fcm = {float(c["chapter"]): _cl(c["clusters"]) for c in cache["chapters"]}
        bn = bp.pnp_proposals("small", person_only=True, lo=lo, hi=hi)
        bnm = {float(c["chapter"]): _cl(c["clusters"]) for c in bn["chapters"]}
        src_db = fc.WP5 / ("pp_dev_hhc.db" if split == "pp_dev" else "pp_test_hhc.db")
        d = Doc(split.replace("_", ""), src_db, NOVEL, [float(i) for i in range(lo, hi + 1)], {"fcoref": fcm, "booknlp": bnm}, pc.HybridScorer.default())
        self.docs = [d]
        self.chain_scorer = _wp5_pp_scorer()
        texts = {int(c[0]): c[3] for c in chapters if lo <= int(c[0]) <= hi}
        tag = fc.make_tagger(texts, fc.ner_ents(texts, f"ner_{split}.json"))
        self.run = fc.Run(gold, sorted(gold), singleton_rule=False, tag=tag)
        return self

    def _build_lb(self, view: str) -> Dataset:
        import booknlp_proposals as bp

        docs = prep.litbank_docs()  # i%5 != 0 only: the final holdout is never listed
        lb_dir = fc.WP5 / "lb"
        gold, parsed = fc.lb_gold(docs, view)
        folds = {int(q): wl.load_scorer(d) for q, d in json.loads(wl.SCORERS.read_text())["lb_fold"].items()}
        par = {d: i % 2 for i, d in enumerate(docs)}
        self.docs, self.fold_of = [], {}
        for d in docs:
            meta = json.loads((lb_dir / f"{d}.json").read_text())
            fcm = {1.0: _cl(meta["clusters"])}
            bnm = {1.0: [[(int(a), int(b)) for a, b in cl] for cl in bp.litbank_proposals("small", d, person_only=True)]}
            doc = Doc(d, lb_dir / f"{d}.db", f"litbank-{d}", [1.0], {"fcoref": fcm, "booknlp": bnm}, pc.HybridScorer.default())
            self.docs.append(doc)
            self.fold_of[d] = folds[par[d]]
        tag = fc.make_tagger(parsed, fc.ner_ents(parsed, "ner_lb_80.json")) if view == "person" else None
        self.run = fc.Run(gold, docs, singleton_rule=True, tag=tag, headline="shared_person" if view == "person" else "strict")
        return self

    # ------------------------------------------------------------------------------------------------ scoring
    def load(self) -> None:
        for d in self.docs:
            d.load()

    def units_of(self, cfg: dict) -> dict:
        if self.kind.startswith("pp_"):
            d = self.docs[0]
            lo, hi = (1, 20) if self.kind == "pp_dev" else (21, 61)
            return fc.spans4_to_units(d.realise(cfg, self.chain_scorer), lo, hi)
        out = {}
        for d in self.docs:
            sp = d.realise(cfg, self.fold_of[d.uid])
            out[d.uid] = [(a, b, f"{d.uid}:{cl}") for a, b, cl in sp]
        return out

    def score(self, name: str, cfg: dict) -> dict:
        units = self.units_of(cfg)
        self.run.add(name, units)
        m = self.run.full(name)
        keys = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "pred_links", "false_merge_links", "false_merge_per_100_pred_links",
                "split_per_100_gold_links", "linking_coverage_pct", "linked_aligned_mentions")
        res = {k: m[k] for k in keys}
        res["cfg"] = cfg
        self.results[name] = res
        return res

    def marginal(self, name: str, base: str) -> dict:
        a, b = self.results[name], self.results[base]
        dl = a["pred_links"] - b["pred_links"]
        df = a["false_merge_links"] - b["false_merge_links"]
        return {**(_link_wrong(self, name, base) if base == "none" else {}), "d_pred_links": dl, "d_false_links": df, "marginal_false_pct": round(100 * df / dl, 2) if dl > 0 else None,
                "d_linked_mentions": a["linked_aligned_mentions"] - b["linked_aligned_mentions"], "d_LEA_F1": round(a["LEA_F1"] - b["LEA_F1"], 2)}


def _link_wrong(ds: Dataset, name: str, base: str) -> dict:
    """Mention-level check of the links `name` added to `base`: a mention that was a singleton in `base` and sits in a
    cluster with other aligned mentions in `name` is *wrong* when its gold entity differs from the plurality gold entity
    of that cluster's mentions that were already clustered in `base` (anchors). Complements the exact pairwise rate,
    which also charges a correct link for the base cluster's own impurity (the marginal-pairwise number is a ceiling)."""
    from collections import Counter

    units = ds.run.units
    kw = {"scope": None, "drop_sys_singletons": False, "drop_gold_singletons": False}
    _g, sm_b, ga = fair.build_maps(ds.run.al[base], units, **kw)
    _g2, sm_n, _ga = fair.build_maps(ds.run.al[name], units, **kw)
    size_b = Counter(sm_b.values())
    members: dict = {}
    for k, c in sm_n.items():
        members.setdefault(c, []).append(k)
    added = wrong = no_anchor = 0
    for c, ks in members.items():
        anchors = [k for k in ks if size_b.get(sm_b.get(k), 0) > 1 and k in ga]
        new = [k for k in ks if size_b.get(sm_b.get(k), 1) <= 1 and k in ga and len(ks) > 1]
        if not new:
            continue
        if not anchors:
            no_anchor += len(new)
            continue
        top = Counter(ga[k] for k in anchors).most_common(1)[0][0]
        added += len(new)
        wrong += sum(1 for k in new if ga[k] != top)
    return {"link_added": added, "link_wrong": wrong, "link_wrong_pct": round(100 * wrong / added, 2) if added else None, "link_no_anchor": no_anchor}


def package_version() -> str:
    import subprocess

    return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
