"""Independent fair comparison of every coreference system from saved outputs (protocol: data/eval/replan/FAIR_COMPARISON_PROTOCOL.md).

Run by an auditor who built none of the compared systems. Every system is reduced to `{unit: [(start, end, cluster)]}`
and scored by ONE alignment + scoring path (`echotales.pipeline.eval.fair`). Only low-level gold loaders and the
system *output* readers are shared with the earlier runners; none of their scoring helpers is used.

    ECHOTALES_LLM_MODE=stub HF_HUB_OFFLINE=1 python scripts/eval/fair_compare.py                 # P&P dev/test + LitBank-80
    ECHOTALES_LLM_MODE=stub python scripts/eval/fair_compare.py --datasets pp_test
    ECHOTALES_FINAL_HOLDOUT=1 python scripts/eval/fair_compare.py --final-holdout               # reviewer only, once

Declared scope rules (per dataset, identical for every system):
  P&P (BOOKCOREF characters): predicted clusters are kept iff >= 1 mention aligns to a gold character mention; singleton
    predicted clusters are dropped (gold has none). Sensitivity: no scope filter.
  LitBank person view (primary): same rule against person-cluster gold; singletons dropped on both sides (link-based
    scoring). LitBank all-entities view: gold = every class, no filter on predictions (EGIS emits persons only, so its
    recall is capped; reported, not hidden).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
from echotales.pipeline.eval import fair  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    split_into_chapters,
    to_gold_set,
)
from echotales.pipeline.eval.litbank import parse_document, person_clusters  # noqa: E402

FINAL = ROOT / "data/scratch/final"
WP5 = ROOT / "data/scratch/replan/wp5"
CACHE = ROOT / "data/scratch/replan/fair"
OUT_JSON = ROOT / "data/eval/replan/fair_comparison.json"
OUT_MD = ROOT / "data/eval/replan/FAIR_COMPARISON_RESULTS.md"
FINAL_JSON = ROOT / "data/eval/replan/final_holdout_litbank20.json"
FINAL_MD = ROOT / "data/eval/replan/FINAL_HOLDOUT_RESULTS.md"
BOOKCOREF_TEST = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
PRED_DIR = ROOT / "data/external/bookcoref/predictions/off_the_shelf"
FT_DIR = ROOT / "data/external/bookcoref/predictions/finetuned_bookcoref"
LITBANK = ROOT / "data/external/litbank/coref"
BOOKNLP_RUNS = ROOT / "data/scratch/replan/booknlp_runs"
DOC, NOVEL = "pride_and_prejudice_1342", "pride-and-prejudice"
PRIMARY_EGIS = "wp5_max_coverage"
SECONDARY_EGIS = ["egis_none", "egis_experimental", "hybrid_high_coverage", "wp5_gate"]
PRIMARY_BASELINES = ["booknlp_local", "fcoref_raw", "egis_experimental"]  # booknlp_local falls back to pending
FALLBACK_BOOKNLP = "booknlp_precomputed"
HALF_DRAWS = 100
PERM_DRAWS = 2000

# Training data / contamination (looked up from the repo's own research notes and the BOOKCOREF/Maverick papers;
# "unknown" = could not be verified offline and is not assumed clean).
PROVENANCE = {
    "booknlp_local": {"training": "LitBank (+PreCo) coref model per BookNLP README (docs/research/NOVELTY_SUPPORT.md); per-doc split not published", "litbank_contaminated": True},
    "booknlp_local_big": {"training": "BookNLP 'big' model: LitBank (+PreCo) per README", "litbank_contaminated": True},
    "booknlp_local_small": {"training": "BookNLP 'small' model: LitBank (+PreCo) per README", "litbank_contaminated": True},
    "booknlp_precomputed": {"training": "same model as booknlp_local (BOOKCOREF authors' run)", "litbank_contaminated": True},
    "booknlp_characters": {"training": "same model; BookNLP 'characters' dict (named-character clusters)", "litbank_contaminated": True},
    "fcoref_raw": {"training": "biu-nlp/f-coref: distilled from LingMess, OntoNotes (model card, not available offline: unverified)", "litbank_contaminated": False},
    "maverick_xl_ft": {"training": "predictions/finetuned_bookcoref: fine-tuned on BOOKCOREF silver train (in-domain; not LitBank per dir name)", "litbank_contaminated": "no (BOOKCOREF train); README of the local repo does not state the base checkpoint's corpus"},
    "longdoc_ft": {"training": "predictions/finetuned_bookcoref: fine-tuned on BOOKCOREF silver train", "litbank_contaminated": "no (BOOKCOREF train); base checkpoint corpus not stated locally"},
    "dualcache_ft": {"training": "predictions/finetuned_bookcoref: fine-tuned on BOOKCOREF silver train", "litbank_contaminated": "no (BOOKCOREF train); base checkpoint corpus not stated locally"},
    "maverick_xl": {"training": "BOOKCOREF off-the-shelf Maverick; variants exist trained on OntoNotes and on LitBank (maverick-mes-litbank): which one the BOOKCOREF authors ran is UNKNOWN here", "litbank_contaminated": "unknown"},
    "longdoc": {"training": "predictions/off_the_shelf = NOT fine-tuned on BOOKCOREF; local README/dataset card say nothing about the source corpus and the paper text is not local (checked data/external/bookcoref/README.md): LitBank vs OntoNotes UNKNOWN, treat as possibly LitBank-contaminated", "litbank_contaminated": "unknown"},
    "dualcache": {"training": "predictions/off_the_shelf = NOT fine-tuned on BOOKCOREF; source corpus not stated locally: UNKNOWN, treat as possibly LitBank-contaminated", "litbank_contaminated": "unknown"},
    "egis": {"training": "no neural coref trained by us; f-coref (OntoNotes) as evidence; scorers fitted on BOOKCOREF-derived labels (P&P dev) and LitBank-80 (WP5 chain scorer)", "litbank_contaminated": False},
}
TUNED_ON = {
    "egis_none": ["P&P dev ch1-20 (config design)", "LitBank-80 (E1 development)"],
    "egis_experimental": ["P&P dev ch1-20 (discourse config)", "LitBank-80"],
    "hybrid_high_coverage": ["P&P dev ch1-20 (scorer fit + threshold)"],
    "wp5_gate": ["P&P dev ch1-20", "LitBank-80 (chain scorer fit + threshold)"],
    "wp5_max_coverage": ["P&P dev ch1-20", "LitBank-80 (chain scorer fit + threshold)"],
}

WP11_FROZEN = ROOT / "data/eval/replan/wp11_frozen_configs.json"


def wp11_cfg() -> dict:
    return json.loads(WP11_FROZEN.read_text()) if WP11_FROZEN.exists() else {}


for _n in wp11_cfg().get("configs", {}):  # WP11 configs are EGIS-family: tuned on dev, scorer/threshold fixed before scoring
    TUNED_ON[_n] = ["P&P dev ch1-20", "LitBank-80 (WP11 operating point on dev, frozen before scoring)"]


def wp11_systems(kind: str, view: str = "person") -> dict:
    """WP11 systems (chain-nominal attachment, multi-source tier) built by the frozen configs through the real write paths."""
    cfg = wp11_cfg()
    if not cfg:
        return {}
    import wp11_lib as w

    ds = w.Dataset(kind).build(view)
    ds.load()
    return {n: ds.units_of(c["config"]) for n, c in cfg["configs"].items()}


WP13_FROZEN = ROOT / "data/eval/replan/wp13_frozen_configs.json"


def wp13_cfg() -> dict:
    return json.loads(WP13_FROZEN.read_text()) if WP13_FROZEN.exists() else {}


for _n in wp13_cfg().get("configs", {}):  # WP13 configs: scorer/decoder/threshold fixed on dev (P&P ch1-20 + LitBank-80 cross-fit) before scoring
    TUNED_ON[_n] = ["P&P dev ch1-20", "LitBank-80 (WP13 scorer cross-fit / decoder weights / threshold on dev, frozen before scoring)"]


def wp13_systems(kind: str, view: str = "person") -> dict:
    """WP13 systems (Phase G learned scorer, Phase H collective decoders) built by the frozen configs through the real write path."""
    if not wp13_cfg():
        return {}
    import wp13_lib as w13

    return w13.wp13_systems(kind, view)


def primary_name() -> str:
    """Primary EGIS config. Changed only by a `primary` declared in the frozen WP11 file (written before any scoring)."""
    return wp11_cfg().get("primary", PRIMARY_EGIS)


# ------------------------------------------------------------------------------------------------------------ gold
def pp_gold(lo: int, hi: int):
    doc = load_bookcoref_record(BOOKCOREF_TEST, doc_key=DOC, sentences_jsonl=PRED_DIR / "booknlp.jsonl")
    g, _meta = to_gold_set(doc, novel_id=NOVEL)
    gold: dict = {}
    for m in g.mentions:
        if m.identity and lo <= int(m.chapter) <= hi:
            gold.setdefault(int(m.chapter), []).append((m.offset, m.offset + len(m.surface), m.identity))
    return doc, gold


def lb_docs(holdout: bool) -> list[str]:
    allp = sorted(p.name.removesuffix("_brat.txt") for p in (LITBANK / "brat").glob("*_brat.txt"))
    return [d for i, d in enumerate(allp) if (i % 5 == 0) == holdout]


def lb_gold(docs: list[str], view: str):
    gold, parsed = {}, {}
    for d in docs:
        txt, gms = parse_document(LITBANK / "brat" / f"{d}_brat.txt", LITBANK / "conll" / f"{d}_brat.conll", LITBANK / "brat" / f"{d}_brat.ann")
        parsed[d] = txt
        people = person_clusters(gms)
        gold[d] = [(g.start, g.end, f"{d}:{g.cluster}") for g in gms if view == "all" or g.cluster in people]
    return gold, parsed


# ---------------------------------------------------------------------------------------------------- system output
def token_spans_to_chapter(rec_clusters, chapters, ntok, lo_ch, hi_ch, prefix: str) -> dict:
    """BOOKCOREF-format token clusters -> {chapter: [(char_start, char_end, cluster)]} (own conversion, same for all)."""
    starts = [(c[1], c[2], c) for c in chapters]
    out: dict = {}
    import bisect
    los = [s[0] for s in starts]
    for ci, cl in enumerate(rec_clusters):
        for a, b in cl:
            if a < 0 or b >= ntok or a > b:
                continue
            i = bisect.bisect_right(los, a) - 1
            if i < 0:
                continue
            ch_num, lo, hi, _t, cs = chapters[i]
            if a >= hi or b >= hi or not (lo_ch <= int(ch_num) <= hi_ch):
                continue
            out.setdefault(int(ch_num), []).append((cs[a - lo][0], cs[b - lo][1], f"{prefix}{ci}"))
    return out


def pred_record(name: str, base: Path | None = None) -> dict:
    for line in ((base or PRED_DIR) / f"{name}.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip() and json.loads(line).get("doc_key") == DOC:
            return json.loads(line)
    raise KeyError(name)


def _pred_clusters(name: str, base: Path | None = None) -> list:
    """Predicted token clusters. longdoc/dualcache ship the gold in `clusters` and their output in `predicted_clusters`
    as subtoken indices, mapped to word indices through `subtoken_map`."""
    rec = pred_record(name, base)
    if "predicted_clusters" not in rec:
        return rec["clusters"]
    sm = rec["subtoken_map"]
    return [[(sm[a], sm[b]) for a, b in cl] for cl in rec["predicted_clusters"]]


def spans4_to_units(spans, lo, hi, prefix="") -> dict:
    out: dict = {}
    for c, a, b, cl in spans:
        if lo <= int(c) <= hi:
            out.setdefault(int(c), []).append((int(a), int(b), f"{prefix}{cl}"))
    return out


def fcoref_units(cache: dict, lo, hi) -> dict:
    out: dict = {}
    for c in cache["chapters"]:
        if lo <= c["chapter"] <= hi:
            for i, cl in enumerate(c["clusters"]):
                for a, b in cl:
                    out.setdefault(int(c["chapter"]), []).append((a, b, f"fc{c['chapter']}_{i}"))
    return out


def db_spans(db: Path, nid: str) -> list:
    from echotales.core.store import Store

    st = Store(str(db))
    out = []
    for m in st.get_mentions(nid):
        if m.entity_label not in (None, "", "character", "person"):  # EGIS's own native person scope (as in its saved spans)
            continue
        out.append((m.chapter, m.offset, m.offset + len(m.text), m.target_id or f"__single__{m.id}"))
    st.close()
    return out


def pp_egis_states(split: str, lo: int, hi: int, cache_dict: dict) -> dict[str, dict]:
    """EGIS family on P&P. wp5_* are produced by calling the (unmodified) write path on a copy of the saved hhc state."""
    CACHE.mkdir(parents=True, exist_ok=True)
    cf = CACHE / f"pp_{split}_egis.json"
    if cf.exists():
        return {k: {int(c): [tuple(x) for x in v] for c, v in d.items()} for k, d in json.loads(cf.read_text()).items()}
    from echotales.core.store import Store
    from echotales.pipeline.anaphora import provisional_chains as pcn
    from echotales.pipeline.anaphora.speaker_model import SpeakerModel

    pre = "dev" if split == "pp_dev" else "full"
    res: dict = {}
    for nm in ("none", "experimental"):
        res[f"egis_{nm}"] = spans4_to_units(json.loads((FINAL / f"{pre}_{nm}.json").read_text()), lo, hi)
    src = WP5 / ("pp_dev_hhc.db" if split == "pp_dev" else "pp_test_hhc.db")
    work = CACHE / f"{split}_work.db"
    shutil.copy(src, work)
    res["hybrid_high_coverage"] = spans4_to_units(db_spans(work, NOVEL), lo, hi)
    cfg = json.loads((ROOT / "data/eval/replan/wp5_frozen_configs.json").read_text())
    sc = json.loads((ROOT / "data/eval/replan/wp5_chain_scorers.json").read_text())["pp_test"]
    scorer = SpeakerModel(sc["features"], sc["mean"], sc["scale"], sc["coef"], sc["intercept"], sc.get("meta"))
    cmap = {float(c["chapter"]): [[(a, b) for a, b in cl] for cl in c["clusters"]] for c in cache_dict["chapters"]}
    st = Store(str(work))
    cands, _rep = pcn.build_chain_candidates(st, NOVEL, cmap, chapters=[float(i) for i in range(lo, hi + 1)])
    st.close()
    for name, c in cfg["configs"].items():
        s2 = Store(str(work))
        pcn.apply_chains(s2, NOVEL, cands, scorer, min_p=c["threshold"])
        pcn.merge_provisional_by_designation(s2, NOVEL)
        s2.close()
        res[name] = spans4_to_units(db_spans(work, NOVEL), lo, hi)
        s3 = Store(str(work))
        pcn.retract_provisional_chains(s3, NOVEL)
        s3.close()
    cf.write_text(json.dumps({k: {str(c): v for c, v in d.items()} for k, d in res.items()}))
    return res


def _local_model_files(pattern: str) -> dict[str, Path]:
    """`<runs>/pnp_{small,big}.json` / `litbank80_{small,big}.json` from scripts/eval/booknlp_run.py."""
    return {m: BOOKNLP_RUNS / pattern.format(m=m) for m in ("big", "small") if (BOOKNLP_RUNS / pattern.format(m=m)).exists()}


def booknlp_local_pp(chapters, ntok, lo, hi) -> dict[str, dict]:
    """Local BookNLP on P&P: mentions carry char offsets in the run's own text; `gold_token_spans` maps them to BOOKCOREF tokens."""
    out = {}
    for model, f in _local_model_files("pnp_{m}.json").items():
        r = json.loads(f.read_text())
        toks = [tuple(x) for x in r["gold_token_spans"]]
        clusters: dict[str, list] = {}
        for m in r["mentions"]:
            sp = fair.chars_to_token_span(toks, m["start"], m["end"])
            if sp is not None:
                clusters.setdefault(str(m["cluster"]), []).append(sp)
        out[model] = token_spans_to_chapter(list(clusters.values()), chapters, ntok, lo, hi, "bl")
    return out


def booknlp_local_lb(models: list[str], docs: list[str], pattern: str = "litbank80_{m}.json") -> dict[str, dict]:
    """Local BookNLP on LitBank-80: `litbank80_<model>.json` {docs: {doc: {mentions: [{cluster, start, end}]}}}; all 80 docs or nothing."""
    out = {}
    for model, f in _local_model_files(pattern).items():
        r = json.loads(f.read_text())
        if all(d in r["docs"] for d in docs):
            out[model] = {d: [(m["start"], m["end"], f"{d}:bl{m['cluster']}") for m in r["docs"][d]["mentions"]] for d in docs}
    return out


# ----------------------------------------------------------------------------------------------------------- scoring
VIEWS = ("strict", "shared_person", "gold_anchored")


class Run:
    """All alignments + the stats for one dataset view; systems are added by name.

    Three scope views per system: strict (no filter), shared_person (gold-free shared NER rule; the HEADLINE when the
    dataset has a person-only gold), gold_anchored (lenient: reads gold to delete spurious clusters, optimistic).
    """

    def __init__(self, gold: dict, units: list, singleton_rule: bool, tag=None, headline: str = "shared_person") -> None:
        self.gold, self.units, self.tag = gold, units, tag
        self.headline = headline if (tag is not None or headline != "shared_person") else "strict"
        self.sys_units: dict[str, dict] = {}
        self.al: dict[str, dict] = {}
        self.al_strict: dict[str, dict] = {}
        self.scopes: dict[str, dict] = {}
        self.drop_gold_singletons = singleton_rule

    def add(self, name: str, sys: dict) -> None:
        sys = {u: sys.get(u, []) for u in self.units}
        self.sys_units[name] = sys
        self.al[name] = fair.align_dataset(self.gold, sys, relaxed=True)
        self.al_strict[name] = fair.align_dataset(self.gold, sys, relaxed=False)
        self.scopes[name] = {"strict": None,
                             "shared_person": fair.shared_person_scope(self.al[name], self.tag) if self.tag else None,
                             "gold_anchored": fair.anchored_scope(self.al[name])}

    def light(self, name: str, chosen, *, strict_align=False, view=None):
        al = self.al_strict[name] if strict_align else self.al[name]
        return fair.light_metrics(al, chosen, scope=self.scopes[name][view or self.headline], drop_sys_singletons=True, drop_gold_singletons=self.drop_gold_singletons)

    def full(self, name: str, view=None):
        return fair.full_metrics(self.al[name], self.units, scope=self.scopes[name][view or self.headline], drop_sys_singletons=True, drop_gold_singletons=self.drop_gold_singletons)


def evaluate(run: Run, systems: list[str], pending: list[str], *, label: str, primary: str, baselines: list[str], secondary: list[str]) -> dict:
    res: dict = {"headline_scope_view": run.headline, "label": label, "n_units": len(run.units), "systems": {}, "pending": pending}
    for s in systems:
        t = time.perf_counter()
        scoped = run.full(s)
        res["systems"][s] = {
            "alignment_before_scope": fair.alignment_coverage(run.al[s]),
            "headline_view": run.headline,
            "scoped_metrics": scoped,
            "scope_views": {v: {k: m[k] for k in ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "false_merge_per_100_pred_links", "split_per_100_gold_links", "pred_links", "linking_coverage_pct", "conditioned_LEA_F1")}
                            for v in VIEWS for m in [scoped if v == run.headline else run.full(s, v)]},
            "sensitivity": {"strict_exact_alignment": run.light(s, run.units, strict_align=True)},
            "score_s": round(time.perf_counter() - t, 1),
        }
    needed = {primary, *secondary, *baselines} & set(systems)
    pv = {s: fair.jackknife_pseudovalues(lambda ch, s=s: run.light(s, ch), run.units) for s in needed}  # pooled-metric pseudo-values
    per_unit = {s: {u: {m: pv[s][m][u] for m in pv[s]} for u in run.units} for s in needed}
    comp: dict = {}
    for b in baselines:
        if b not in systems:
            continue
        fam_lea, fam_fm = {}, {}
        for x in [primary, *[c for c in secondary if c != b]]:
            if x not in systems or x == b:
                continue
            pl = fair.sign_flip_p([per_unit[x][u]["LEA_F1"] - per_unit[b][u]["LEA_F1"] for u in run.units], PERM_DRAWS)
            pf = fair.sign_flip_p([per_unit[x][u]["false_merge_per_100_pred_links"] - per_unit[b][u]["false_merge_per_100_pred_links"] for u in run.units], PERM_DRAWS)
            comp[f"{x}-{b}"] = {"permutation_LEA_F1": pl, "permutation_false_merge": pf}
            if x != primary:
                fam_lea[f"{x}-{b}"], fam_fm[f"{x}-{b}"] = pl["p_two_sided"], pf["p_two_sided"]
        for k, v in fair.holm(fam_lea).items():
            comp[k]["permutation_LEA_F1"]["holm_p_secondary_family"] = round(v, 4)
        for k, v in fair.holm(fam_fm).items():
            comp[k]["permutation_false_merge"]["holm_p_secondary_family"] = round(v, 4)
        if primary in systems:
            comp[f"{primary}-{b}"]["paired_halfsample"] = fair.halfsample_paired(
                lambda ch, p=primary: run.light(p, ch), lambda ch, bb=b: run.light(bb, ch), run.units, HALF_DRAWS)
    res["paired_comparisons"] = comp
    return res


# ---------------------------------------------------------------------------------------------- shared NER tagger
def ner_ents(texts: dict, cache_name: str) -> dict:
    """ONE spaCy en_core_web_sm NER pass over the common text (cached), reused for every system."""
    cf = CACHE / cache_name
    if cf.exists():
        return {k if not k.lstrip("-").isdigit() else int(k): v for k, v in json.loads(cf.read_text()).items()}
    import spacy

    nlp = spacy.load("en_core_web_sm", disable=["parser", "lemmatizer", "tagger", "attribute_ruler"])
    nlp.max_length = 2_000_000
    keys = list(texts)
    ents = {k: [(e.start_char, e.end_char, e.label_) for e in d.ents] for k, d in zip(keys, nlp.pipe([texts[k] for k in keys], batch_size=4), strict=True)}
    CACHE.mkdir(parents=True, exist_ok=True)
    cf.write_text(json.dumps({str(k): v for k, v in ents.items()}))
    return ents


def make_tagger(texts: dict, ents: dict):
    """tag(unit, a, b): 'PRON' for a gendered personal pronoun, else the NER label overlapping most of the span, else None."""
    import bisect

    starts = {u: [e[0] for e in v] for u, v in ents.items()}

    def tag(u, a, b):
        if texts[u][a:b].strip().lower() in fair.GENDERED_PRONOUNS:
            return "PRON"
        es = ents.get(u, [])
        i = max(bisect.bisect_right(starts.get(u, []), a) - 3, 0)
        best, lab = 0, None
        while i < len(es) and es[i][0] < b:
            ov = min(b, es[i][1]) - max(a, es[i][0])
            if ov > best:
                best, lab = ov, es[i][2]
            i += 1
        return lab if best * 2 >= (b - a) else None

    return tag


def timing_table() -> dict:
    """B9: wallclock / peak RSS where we ran the system locally; precomputed systems were not run here."""
    t: dict = {}

    def rd(p):
        try:
            return json.loads(Path(p).read_text())
        except Exception:
            return {}

    fd, ft = rd(FINAL / "fcoref_dev_clusters.json"), rd(FINAL / "fcoref_test_clusters.json")
    t["fcoref_raw"] = {"wallclock_s": {"P&P dev ch1-20": fd.get("wallclock_s"), "P&P test ch21-61": ft.get("wallclock_s")}, "device": fd.get("device", "cpu"), "peak_rss_mb": "not recorded", "source": "scratch/final/fcoref_*_clusters.json"}
    t["hybrid_high_coverage"] = {"wallclock_s": {"P&P dev (proposals+scorer fit)": rd(ROOT / "data/eval/replan/hybrid_dev.json").get("wallclock_s"), "P&P test": rd(ROOT / "data/eval/replan/hybrid_test_frozen.json").get("wallclock_s")}, "peak_rss_mb": "not recorded", "source": "eval/replan/hybrid_*.json (include f-coref time)"}
    t["wp5_max_coverage"] = {"wallclock_s": {"P&P dev": rd(ROOT / "data/eval/replan/wp5_dev.json").get("wallclock_s"), "P&P test": rd(ROOT / "data/eval/replan/wp5_test_frozen.json").get("wallclock_s")}, "peak_rss_mb": "not recorded", "source": "eval/replan/wp5_*.json (chain stage on top of hhc)"}
    res = rd(ROOT / "data/eval/replan/resources_new_stages.json")
    t["egis_new_stages_P&P_dev"] = {k: {"wallclock_s": v.get("wallclock_s"), "peak_rss_mb": v.get("peak_rss_mb")} for k, v in res.get("stages", {}).items()}
    for m in ("big", "small"):
        r = rd(BOOKNLP_RUNS / f"pnp_{m}.json")
        if r:
            t[f"booknlp_local_{m}"] = {"wallclock_s": {"P&P whole book": r.get("wallclock_s")}, "peak_rss_mb": r.get("peak_rss_mb"), "source": "booknlp_runs/pnp_*.json"}
    for n in ("booknlp_precomputed", "maverick_xl", "longdoc", "dualcache"):
        t[n] = {"wallclock_s": "not measured locally (precomputed BOOKCOREF outputs)", "peak_rss_mb": "not measured locally"}
    return t


# ------------------------------------------------------------------------------------------------------------ main
def run_pp(split: str) -> dict:
    lo, hi = (1, 20) if split == "pp_dev" else (21, 61)
    doc, gold = pp_gold(lo, hi)
    chapters = split_into_chapters(doc.tokens)
    ntok = len(doc.tokens)
    units = sorted(gold)
    cache = json.loads((FINAL / ("fcoref_dev_clusters.json" if split == "pp_dev" else "fcoref_test_clusters.json")).read_text())
    systems = pp_egis_states(split, lo, hi, cache)
    systems["fcoref_raw"] = fcoref_units(cache, lo, hi)
    systems.update(wp11_systems(split))
    systems.update(wp13_systems(split))
    for n, key in (("booknlp_precomputed", "booknlp"), ("maverick_xl", "maverick_xl"), ("longdoc", "longdoc"), ("dualcache", "dualcache")):
        systems[n] = token_spans_to_chapter(_pred_clusters(key), chapters, ntok, lo, hi, f"{n}_")
    for n in ("maverick_xl", "longdoc", "dualcache"):  # fine-tuned on BOOKCOREF train: in-domain, shown separately
        systems[f"{n}_ft"] = token_spans_to_chapter(_pred_clusters(n, FT_DIR), chapters, ntok, lo, hi, f"{n}ft_")
    rec = pred_record("booknlp")
    systems["booknlp_characters"] = token_spans_to_chapter(list(rec["characters"].values()), chapters, ntok, lo, hi, "bc_")
    local = booknlp_local_pp(chapters, ntok, lo, hi)
    pending = []
    if local:
        systems["booknlp_local"] = local.get("big") or local["small"]  # BookNLP's default 'big' model is the primary row
        for k, v in local.items():
            systems[f"booknlp_local_{k}"] = v
    else:
        pending.append("booknlp_local (no pnp_{big,small}.json under data/scratch/replan/booknlp_runs/)")
    texts = {int(c[0]): c[3] for c in chapters if lo <= int(c[0]) <= hi}
    tag = make_tagger(texts, ner_ents(texts, f"ner_{split}.json"))
    run = Run(gold, units, singleton_rule=False, tag=tag)
    for k, v in systems.items():
        run.add(k, v)
    names = list(systems)
    baselines = [b for b in PRIMARY_BASELINES if b in systems] + ([FALLBACK_BOOKNLP] if "booknlp_local" not in systems else [])
    label = {"pp_dev": "P&P dev ch1-20: TUNING split for every EGIS config (biased toward EGIS; wp5 scorer in-sample)",
             "pp_test": "P&P test ch21-61: EXPOSED test (no EGIS config tuned here, but scored repeatedly in earlier runs); book-scale claim"}[split]
    return evaluate(run, names, pending, label=label, primary=primary_name(), baselines=baselines, secondary=[*SECONDARY_EGIS, *wp11_cfg().get("configs", {}), *wp13_cfg().get("configs", {})])


def run_litbank(holdout: bool, view: str) -> dict:
    import wp5_lib as wl
    import wp5_prepare as prep

    docs = lb_docs(holdout)
    lb_dir = WP5 / ("lb_holdout" if holdout else "lb")
    if holdout and not (lb_dir / f"{docs[0]}.json").exists():
        raise SystemExit(f"holdout states missing in {lb_dir}: run wp5_prepare with prep.OUT={lb_dir} and prep.litbank_docs=holdout docs (reviewer step)")
    gold, parsed = lb_gold(docs, view)
    CACHE.mkdir(parents=True, exist_ok=True)
    work = CACHE / ("lb_holdout" if holdout else "lb_work")
    work.mkdir(exist_ok=True)
    for d in docs:
        for ext in ("db", "json"):
            if not (work / f"{d}.{ext}").exists():
                shutil.copy(lb_dir / f"{d}.{ext}", work / f"{d}.{ext}")
    prep.OUT = work  # the wp5 helpers read states from prep.OUT; point them at our private copy
    cfg = json.loads(wl.FROZEN.read_text())
    folds = {int(q): wl.load_scorer(d) for q, d in json.loads(wl.SCORERS.read_text())["lb_fold"].items()}
    par = {d: i % 2 for i, d in enumerate(docs)}
    sysu: dict[str, dict] = {k: {} for k in ("egis_none", "egis_experimental", "fcoref_raw", "hybrid_high_coverage", *cfg["configs"])}
    for d in docs:
        meta = json.loads((work / f"{d}.json").read_text())
        for k in ("egis_none", "egis_experimental", "fcoref_raw", "hybrid_high_coverage"):
            sysu[k][d] = [(a, b, f"{d}:{cl}") for a, b, cl in meta["spans"][k]]
        cands, _m = wl.doc_candidates(d)
        for name, c in cfg["configs"].items():
            sp = wl.lb_sweep_doc(d, cands, folds[par[d]], [c["threshold"]])[c["threshold"]]
            sysu[name][d] = [(a, b, f"{d}:{cl}") for a, b, cl in sp]
    if not holdout:  # WP11 states are built on the 80 exposed docs only; the holdout stays reviewer-only
        sysu.update(wp11_systems("lb", view))
        sysu.update(wp13_systems("lb", view))
    bl_local = booknlp_local_lb(["big", "small"], docs, "litbank20_{m}.json" if holdout else "litbank80_{m}.json")
    pending = []
    if bl_local:
        sysu["booknlp_local"] = bl_local.get("big") or bl_local["small"]
        for k, v in bl_local.items():
            sysu[f"booknlp_local_{k}"] = v
    else:
        pending.append("booknlp_local (no complete litbank80_{big,small}.json under data/scratch/replan/booknlp_runs/)")
    tag = make_tagger(parsed, ner_ents(parsed, f"ner_lb_{'holdout' if holdout else '80'}.json")) if view == "person" else None
    run = Run(gold, docs, singleton_rule=True, tag=tag, headline="shared_person" if view == "person" else "strict")
    for k, v in sysu.items():
        run.add(k, v)
    baselines = [b for b in PRIMARY_BASELINES if b in sysu]
    label = (("LitBank-20 holdout (scored once)" if holdout else "LitBank-80 exposed: EGIS-tuned (E1, WP5 scorer fit/threshold), biased in EGIS's favour") + f"; view={view}")
    out = evaluate(run, list(sysu), pending, label=label, primary=(PRIMARY_EGIS if holdout else primary_name()), baselines=baselines, secondary=[*SECONDARY_EGIS, *(wp11_cfg().get("configs", {}) if not holdout else {}), *(wp13_cfg().get("configs", {}) if not holdout else {})])
    out["contamination_note"] = "BookNLP was trained on LitBank: excluded from LitBank headline claims; shown for reference only"
    return out


B_CHECK = [
    ("B1", "tuning asymmetry", "Partly. Headline = P&P test + LitBank-20 holdout; LitBank-80 and P&P dev labelled EGIS-tuned. LitBank-20 holdout scored once (final_holdout_litbank20.json); P&P test is exposed, so the book-scale claim stays labelled exposed.", "partial"),
    ("B2", "training contamination", "Provenance table per system; BookNLP flagged contaminated on LitBank (trained on LitBank) and excluded from LitBank headline; Maverick/longdoc/dualcache training corpus UNKNOWN offline, flagged unknown.", "satisfied with unknowns"),
    ("B3", "mention-scope asymmetry", "Three views for every system: strict (no filter), shared_person (HEADLINE: gold-free rule, one spaCy en_core_web_sm NER pass, keep cluster iff PERSON-tagged or gendered-pronoun mention and no non-person tag dominates; LitBank all-entities = strict), gold_anchored (lenient, reads gold, optimistic). BookNLP characters dict also shown.", "satisfied"),
    ("B4", "proxy wrong-merge", "Exact pairwise false-merge / split counts are primary; majority proxy kept as a secondary column; unit test test_B4_majority_proxy_undercounts_big_wrong_cluster demonstrates the undercount.", "satisfied"),
    ("B5", "multiple comparisons", "One primary config (wp5_max_coverage) declared before scoring; secondary configs Holm-adjusted per baseline; P&P test labelled exposed.", "satisfied"),
    ("B6", "alignment loss", "One alignment function (exact then IoU>=0.5 one-to-one); predicted exact/partial/lost % and gold exact/partial/missed % per system; strict-exact sensitivity.", "satisfied"),
    ("B7", "coverage asymmetry", "linking_coverage_pct and pred_links beside every false-merge rate; no matched-coverage claim made (BookNLP/Maverick have no confidence).", "satisfied"),
    ("B8", "mention detection", "End-to-end and gold-mention-conditioned LEA (only aligned system mentions) both reported.", "satisfied"),
    ("B9", "model resources", "Timing table (wallclock, peak RSS where recorded) for EGIS stages, f-coref and BookNLP-local (when run); precomputed systems 'not measured locally'. Peak RSS for f-coref/hhc not recorded; VRAM not measured.", "partial"),
    ("B10", "precomputed vs local runs", "booknlp_local is the primary BookNLP row when present; precomputed shown for reference. Local BookNLP small (big skipped for memory) run on P&P, LitBank-80 and LitBank-20; it is LitBank-contaminated, reference only on LitBank.", "satisfied with limits"),
    ("B11", "unit of resampling", "Paired half-sampling (100 draws, sd x sqrt(0.5), centred on the full estimate) and paired sign-flip permutation (2000 draws) over chapters/docs; with-replacement bootstrap not used.", "satisfied"),
    ("B12", "reporting selection", "All metrics for every system incl. where EGIS loses; results markdown is generated from the JSON by code.", "satisfied"),
]


BIASES_FOUND = [
    "Scope (B3): the old LitBank scoring counted every non-person cluster of raw f-coref as spurious. The gold-anchored rule (lenient, reads gold, optimistic) swings that to 68.7 LEA F1, but it deletes spurious clusters for free. Under the gold-free shared NER rule (headline) f-coref scores 58.6 and wp5_max_coverage 43.6 (strict, no filter: 60.9 / 52.8; old harness 53.3 / 45.1). The shared rule is itself lossy for EGIS (-9 LEA vs strict on LitBank: spaCy misses person clusters EGIS found), so all three views are reported. f-coref leads EGIS by 15.0 LEA on LitBank-80 (EGIS-tuned) under the headline view.",
    "Omitted baselines: WP5/hybrid compared only BookNLP and Maverick. Under the headline view on P&P test longdoc scores LEA F1 58.1 with 19.5 false merges per 100 links and dual-cache 45.2 / 19.0, versus primary EGIS 39.5 / 33.2; BOOKCOREF-fine-tuned longdoc 58.7 / 24.4. Off-the-shelf longdoc/dual-cache beat EGIS on both co-primary metrics.",
    "Resampling unit (B11): earlier permutation tests scored each chapter in isolation (chapter-local LEA), not the book-wide metric: f-coref vs EGIS on P&P dev read -1.8 LEA per chapter but about +31 pooled. This harness uses jackknife pseudo-values of the pooled metric.",
    "Headline P&P test numbers move little (wp5_max_coverage LEA F1 36.1 old -> 39.5, BookNLP-precomputed 37.0 -> 40.9): EGIS minus BookNLP is -1.0 LEA F1 (half-sample CI [-4.4, +1.5], permutation p 0.65), parity. Exact pairwise false-merge 33.2 vs 37.5 per 100 links, not significant (p 0.46).",
    "Proxy (B4): the majority-gold proxy understates wrong links by 1.3-1.5x on large-cluster systems (Maverick-XL 51.8 proxy vs 66.4 pairwise per 100). EGIS-vs-BookNLP ordering unchanged.",
    "Tuning asymmetry (B1) and contamination (B2) are unchanged by re-scoring: LitBank-80 and P&P dev stay EGIS-tuned (labelled), BookNLP is trained on LitBank; the off-the-shelf Maverick/longdoc/dual-cache source corpus is not stated in any local file (README, dataset card), so they are treated as possibly LitBank-contaminated.",
]


def fmt(v):
    return f"{v:.1f}" if isinstance(v, float) else str(v)


def to_markdown(res: dict) -> str:
    out_lines = ["# Fair comparison results (auditor harness, one alignment + one scoring path)", "",
         "Generated by `scripts/eval/fair_compare.py` from `data/eval/replan/fair_comparison.json`. Protocol: `FAIR_COMPARISON_PROTOCOL.md`. Primary EGIS = `wp5_max_coverage` (hhc + WP5 chains, thr 0.05).", ""]
    for key, blk in res["datasets"].items():
        out_lines += [f"## {key}: {blk['label']}", ""]
        if blk["pending"]:
            out_lines += [f"Pending: {', '.join(blk['pending'])}", ""]
        out_lines += ["| system | LEA F1 | CoNLL F1 | MUC | B3 | CEAFe | false-merge /100 pred links | split /100 gold links | proxy wrong /100 linked | cond. LEA | link cov % | pred exact/partial/lost % | gold missed % |", "|" + "---|" * 13]
        for s, v in blk["systems"].items():
            m, a = v["scoped_metrics"], v["alignment_before_scope"]
            out_lines.append(f"| {s} | {fmt(m['LEA_F1'])} | {fmt(m['CoNLL_F1'])} | {fmt(m['MUC_F1'])} | {fmt(m['B3_F1'])} | {fmt(m['CEAFe_F1'])} | {fmt(m['false_merge_per_100_pred_links'])} | {fmt(m['split_per_100_gold_links'])} | {fmt(m['proxy_wrong_per_100_linked'])} | {fmt(m['conditioned_LEA_F1'])} | {fmt(m['linking_coverage_pct'])} | {fmt(a['pred_exact_pct'])}/{fmt(a['pred_partial_pct'])}/{fmt(a['pred_lost_pct'])} | {fmt(a['gold_missed_pct'])} |")
        out_lines += ["", f"Scope views (headline = {blk['headline_scope_view']}; gold_anchored is lenient/optimistic, uses gold): LEA F1 / false-merge per 100 pred links / split per 100 gold links", "", "| system | strict | shared_person | gold_anchored |", "|---|---|---|---|"]
        for s_, v in blk["systems"].items():
            out_lines.append(f"| {s_} | " + " | ".join(f"{fmt(v['scope_views'][w]['LEA_F1'])} / {fmt(v['scope_views'][w]['false_merge_per_100_pred_links'])} / {fmt(v['scope_views'][w]['split_per_100_gold_links'])}" for w in VIEWS) + " |")
        out_lines += ["", "Paired comparisons (x - baseline): permutation p on per-unit LEA F1 / false-merge rate; Holm over the secondary family; primary half-sample 95% CI (point diff).", "",
              "| pair | dLEA F1 | perm p | Holm p | halfsample CI LEA | dFalse-merge | perm p | Holm p | CI false-merge |", "|" + "---|" * 9]
        for k, c in blk["paired_comparisons"].items():
            pl, pf, hs = c["permutation_LEA_F1"], c["permutation_false_merge"], c.get("paired_halfsample")
            ci_l = hs["LEA_F1"]["ci95"] if hs else "-"
            ci_f = hs["false_merge_per_100_pred_links"]["ci95"] if hs else "-"
            out_lines.append(f"| {k} | {pl['mean_unit_diff']:+.2f} | {pl['p_two_sided']} | {pl.get('holm_p_secondary_family', '-')} | {ci_l} | {pf['mean_unit_diff']:+.2f} | {pf['p_two_sided']} | {pf.get('holm_p_secondary_family', '-')} | {ci_f} |")
        out_lines.append("")
    out_lines += ["## Timing and resources (B9)", "", "```", json.dumps(res["timing_b9"], indent=1), "```", ""]
    out_lines += ["## Provenance, tuning and contamination", "", "| system | training data | LitBank-contaminated | tuned on |", "|---|---|---|---|"]
    for s, p in res["provenance"].items():
        out_lines.append(f"| {s} | {p['training']} | {p['litbank_contaminated']} | {'; '.join(res['tuned_on'].get(s, [])) or 'none'} |")
    out_lines += ["", "## Bias checklist B1-B12", "", "| # | bias | evidence | status |", "|---|---|---|---|"]
    for b, name, ev_, st in B_CHECK:
        out_lines.append(f"| {b} | {name} | {ev_} | {st} |")
    out_lines += ["", "## Biases found in earlier numbers", ""] + [f"- {x}" for x in res["biases_found"]]
    return "\n".join(out_lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--datasets", nargs="*", default=["pp_dev", "pp_test", "litbank80_person", "litbank80_all"])
    ap.add_argument("--final-holdout", action="store_true", help="score the untouched LitBank-20 holdout; refused unless ECHOTALES_FINAL_HOLDOUT=1")
    a = ap.parse_args()
    if a.final_holdout and os.environ.get("ECHOTALES_FINAL_HOLDOUT") != "1":
        raise SystemExit("refusing: --final-holdout needs ECHOTALES_FINAL_HOLDOUT=1, which only the reviewer sets at the very end")
    sets = ["litbank20_person", "litbank20_all"] if a.final_holdout else a.datasets
    res = json.loads(OUT_JSON.read_text()) if OUT_JSON.exists() else {"datasets": {}}
    for s in sets:
        t0 = time.perf_counter()
        print("running", s, flush=True)
        if s.startswith("pp_"):
            res["datasets"][s] = run_pp(s)
        else:
            res["datasets"][s] = run_litbank(s.startswith("litbank20"), s.rsplit("_", 1)[1])
        print("  done", s, round(time.perf_counter() - t0), "s", flush=True)
    res["provenance"] = {**PROVENANCE, **{k: PROVENANCE["egis"] for k in TUNED_ON}}
    res["tuned_on"] = TUNED_ON
    res["timing_b9"] = timing_table()
    res["bias_checklist"] = [{"id": b, "bias": n, "evidence": e, "status": s} for b, n, e, s in B_CHECK]
    res["biases_found"] = BIASES_FOUND
    if a.final_holdout:  # separate artefacts: the exposed-split comparison file is not touched by the one-shot holdout
        res["datasets"] = {k: v for k, v in res["datasets"].items() if k.startswith("litbank20")}
        res["final_holdout"] = {"scored_once": True, "env": "ECHOTALES_FINAL_HOLDOUT=1", "primary": PRIMARY_EGIS, "booknlp": "contaminated: trained on LitBank, reference only"}
        FINAL_JSON.write_text(json.dumps(res, indent=1) + "\n")
        FINAL_MD.write_text(to_markdown(res))
        print("wrote", FINAL_JSON, FINAL_MD)
        return
    OUT_JSON.write_text(json.dumps(res, indent=1) + "\n")
    OUT_MD.write_text(to_markdown(res))
    print("wrote", OUT_JSON, OUT_MD)


if __name__ == "__main__":
    main()
