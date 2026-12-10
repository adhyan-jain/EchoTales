"""Run EGIS on a P&P chapter *prefix* and dump spans for `scoreboard.py` / `error_decomposition.py`.

Why a prefix: `egis_verify.py` ingests the whole book, so chapter 5's links could
be shaped by chapter 50. For a development run we ingest only chapters
1..max_chapter, so a dev result can never use later narrative or any gold label.
The cached NER replay is restricted to the `fast` detector by default because
cached `gazetteer` spans were built over the whole book (future-name leak).

Pure CPU (FCoref on cpu), stub LLM mode. One run ~2 min for 20 chapters.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import egis_verify as ev
from echotales.core.store import Store
from echotales.pipeline.anaphora.fcoref_evidence import (
    FCorefPredictor,
    apply_coref_evidence,
)
from echotales.pipeline.config import Settings
from echotales.pipeline.eval.bookcoref import (
    ingest_bookcoref_chapters,
    load_bookcoref_record,
    split_into_chapters,
    system_mentions_from_store,
)
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.runner import detect_mentions
from echotales.pipeline.resolve.runner import resolve_novel

MODES = {"baseline_fast": ("fast", False), "tuned_e1": ("fast", True), "egis_full": ("multichannel", True)}


def main() -> int:
    import fastcoref_compat

    fastcoref_compat.apply()
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=list(MODES), required=True)
    ap.add_argument("--max-chapter", type=int, required=True)
    ap.add_argument("--detectors", default="fast", help="comma list of cached detectors to replay")
    ap.add_argument("--discourse", default="", help="comma list of DiscourseConfig flags to turn OFF, or 'all' for none; empty = skip layer")
    ap.add_argument("--points", default="", help="comma list of none,high_precision,balanced,experimental: write <out>_<point>.json for each from ONE pipeline run")
    ap.add_argument("--resources", default="", help="write wallclock/peak-RSS/linker-time json here")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    det_mode, use_e1 = MODES[a.mode]

    doc = load_bookcoref_record(ev.BOOKCOREF_TEST, doc_key="pride_and_prejudice_1342", sentences_jsonl=ev.BOOKCOREF_SENTS)
    chapters = [c for c in split_into_chapters(doc.tokens) if c[0] <= a.max_chapter]
    cached = ev._load_cached_spans(ev.SRC_E1_DIR / "pnp_e1.db", detectors=tuple(a.detectors.split(",")))
    replay = ev.StoredReplayDetector(cached)
    t0 = time.perf_counter()
    store = Store(Path(a.out).with_suffix(".db"))
    lex = Lexicon()
    cfg = Settings(mentions_detector=det_mode, lexicon_path=ev.ROOT / "data" / "lexicon.yaml")
    ingest_bookcoref_chapters(store, "pride-and-prejudice", chapters)
    detect_mentions("pride-and-prejudice", store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
    resolve_novel("pride-and-prejudice", store, lexicon=lex, settings=cfg)
    if use_e1:
        predictor = FCorefPredictor(device="cpu")
        apply_coref_evidence(store, "pride-and-prejudice", predictor=predictor, conflict_policy="decline")
    if a.discourse:
        from echotales.pipeline.anaphora.discourse import DiscourseConfig, link_pronouns_discourse

        off = {} if a.discourse == "on" else {k: False for k in a.discourse.split(",")}
        rep = link_pronouns_discourse(store, "pride-and-prejudice", config=DiscourseConfig(**off))
        print("discourse:", rep)
    store.conn.commit()
    t_link = 0.0
    if a.points:
        import resource

        from echotales.pipeline.anaphora.discourse import (
            config_for,
            link_pronouns_discourse,
            retract_discourse_links,
        )

        for point in a.points.split(","):
            if point != "none":
                t1 = time.perf_counter()
                link_pronouns_discourse(store, "pride-and-prejudice", config=config_for(point))
                t_link += time.perf_counter() - t1
            sp = system_mentions_from_store(store, "pride-and-prejudice", persons_only=True)
            Path(f"{a.out[:-5]}_{point}.json").write_text(json.dumps([list(x) for x in sp]))
            retract_discourse_links(store, "pride-and-prejudice")
            print(f"point {point}: {len(sp)} spans")
        if a.resources:
            Path(a.resources).write_text(json.dumps({
                "mode": a.mode, "max_chapter": a.max_chapter, "device": "cpu (no GPU used)",
                "wallclock_s": round(time.perf_counter() - t0, 1), "linker_s_all_points": round(t_link, 1),
                "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024), "vram_mb": 0,
            }, indent=1) + "\n")
    spans = system_mentions_from_store(store, "pride-and-prejudice", persons_only=True)
    store.close()
    Path(a.out).write_text(json.dumps([list(s) for s in spans]))
    print(f"{a.mode}: {len(spans)} spans, chapters<= {a.max_chapter}, {time.perf_counter() - t0:.0f}s -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
