"""WP5 state preparation: build, once, the per-doc / dev states that dev tuning and the frozen runs both read.

Each LitBank doc (the 80 exposed docs, i%5!=0 only; the i%5==0 holdout is never listed) goes through the same steps as
`hybrid_litbank.py` up to the frozen `hybrid_high_coverage` pronoun links (final WP2 scorer, threshold 0.15), then its
database and the baseline span lists (EGIS none/experimental, raw f-coref, hybrid_high_coverage) are saved under
data/scratch/replan/wp5/lb/. Nothing here depends on WP5 code, so the cache is valid for dev and for the frozen run.

    HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site ECHOTALES_LLM_MODE=stub python scripts/eval/wp5_prepare.py litbank
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import egis_verify as ev  # noqa: E402
import fastcoref_compat  # noqa: E402
from echotales.core.store import Store  # noqa: E402
from echotales.pipeline.anaphora import proposal_checker as pc  # noqa: E402
from echotales.pipeline.anaphora.discourse import config_for, link_pronouns_discourse, retract_discourse_links  # noqa: E402
from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor, apply_coref_evidence  # noqa: E402
from echotales.pipeline.config import Settings  # noqa: E402
from echotales.pipeline.eval.litbank import ingest_document  # noqa: E402
from echotales.pipeline.eval.litbank import parse_document  # noqa: E402
from echotales.pipeline.eval.litbank import system_mentions as lb_sys  # noqa: E402
from echotales.pipeline.mentions.lexicon import Lexicon  # noqa: E402
from echotales.pipeline.mentions.runner import detect_mentions  # noqa: E402
from echotales.pipeline.resolve.runner import resolve_novel  # noqa: E402

OUT = ROOT / "data/scratch/replan/wp5/lb"
HHC_THRESHOLD = 0.15  # data/eval/replan/hybrid_frozen_configs.json hybrid_high_coverage


def litbank_docs() -> list[str]:
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (ev.LITBANK_BASE / "brat").glob("*_brat.txt"))
    return [d for i, d in enumerate(all_docs) if i % 5 != 0]  # i%5==0 is the untouched final holdout: never opened


def holdout_docs() -> list[str]:
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (ev.LITBANK_BASE / "brat").glob("*_brat.txt"))
    return [d for i, d in enumerate(all_docs) if i % 5 == 0]  # final-pass only: same steps and frozen HHC threshold, no tuning


def prepare_litbank(holdout: bool = False) -> None:
    global OUT
    if holdout:
        OUT = ROOT / "data/scratch/replan/wp5/lb_holdout"
    OUT.mkdir(parents=True, exist_ok=True)
    fastcoref_compat.apply()
    docs = holdout_docs() if holdout else litbank_docs()
    cached = ev._load_cached_spans(ev.SRC_E1_DIR / "litbank_e1.db")
    replay = ev.StoredReplayDetector(cached)
    predictor = FCorefPredictor(device="cpu")
    lex = Lexicon()
    cfg = Settings(mentions_detector="multichannel", lexicon_path=ev.ROOT / "data" / "lexicon.yaml")
    scorer = pc.HybridScorer.default()
    replay.reset()
    t0 = time.perf_counter()
    for i, d in enumerate(docs, 1):
        db, js = OUT / f"{d}.db", OUT / f"{d}.json"
        if js.exists():
            continue
        if db.exists():
            db.unlink()
        nid = f"litbank-{d}"
        txt, _gms = parse_document(ev.LITBANK_BASE / "brat" / f"{d}_brat.txt", ev.LITBANK_BASE / "conll" / f"{d}_brat.conll", ev.LITBANK_BASE / "brat" / f"{d}_brat.ann")
        store = Store(str(db))
        ingest_document(store, nid, txt)
        detect_mentions(nid, store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
        resolve_novel(nid, store, lexicon=lex, settings=cfg)
        apply_coref_evidence(store, nid, predictor=predictor, conflict_policy="decline")
        store.conn.commit()
        spans = {"egis_none": lb_sys(store, nid, persons_only=True)}
        link_pronouns_discourse(store, nid, config=config_for("experimental"))
        spans["egis_experimental"] = lb_sys(store, nid, persons_only=True)
        retract_discourse_links(store, nid)
        clusters = pc.predict_chapter_clusters(store, nid, predictor, [1.0])
        spans["fcoref_raw"] = [(a, b, f"fc{ci}") for ci, cl in enumerate(clusters[1.0]) for a, b in cl]
        props, _ = pc.build_proposals(store, nid, clusters, chapters=[1.0])
        pc.apply_proposals(store, nid, props, scorer, min_p=HHC_THRESHOLD)
        spans["hybrid_high_coverage"] = lb_sys(store, nid, persons_only=True)
        store.close()
        js.write_text(json.dumps({"doc": d, "nid": nid, "clusters": [[list(s) for s in cl] for cl in clusters[1.0]], "spans": spans}))
        print(f"[{i}/{len(docs)}] {d} {time.perf_counter() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    {"litbank": prepare_litbank, "litbank_holdout": lambda: prepare_litbank(True)}[sys.argv[1]]()
