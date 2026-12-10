"""LitBank holdout for the discourse pronoun linker (EGIS full config, with and without the linker).

LitBank was NOT used to tune the linker (all tuning is P&P ch 1-20). It is the independent holdout for the
claims in `data/eval/COREF_PROGRESS.md`. Same 80 test docs as `egis_verify._run_litbank_test` (`i % 5 != 0`;
the other 20 are the earlier E1 dev docs and are not scored here). One pipeline run per doc, then the linker is
applied at each operating point and retracted again, so every row shares identical mentions and E1 links.

Run (needs the isolated fastcoref env, see scripts/eval/fastcoref_env/):
    HF_HUB_OFFLINE=1 PYTHONPATH=data/scratch/fc_site ECHOTALES_LLM_MODE=stub \
        python scripts/eval/litbank_discourse.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import egis_verify as ev
import fastcoref_compat
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import (
    OPERATING_POINTS,
    config_for,
    link_pronouns_discourse,
    retract_discourse_links,
)
from echotales.pipeline.anaphora.fcoref_evidence import FCorefPredictor, apply_coref_evidence
from echotales.pipeline.config import Settings
from echotales.pipeline.eval.litbank import ingest_document, parse_document
from echotales.pipeline.eval.litbank import score as score_litbank
from echotales.pipeline.eval.litbank import system_mentions as lb_sys
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.runner import detect_mentions
from echotales.pipeline.resolve.runner import resolve_novel

OUT = ev.ROOT / "data/eval/litbank_discourse.json"
KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1")


def main() -> int:
    fastcoref_compat.apply()
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in (ev.LITBANK_BASE / "brat").glob("*_brat.txt"))
    docs = [d for i, d in enumerate(all_docs) if i % 5 != 0]
    cached = ev._load_cached_spans(ev.SRC_E1_DIR / "litbank_e1.db")
    replay = ev.StoredReplayDetector(cached)
    predictor = FCorefPredictor(device="cpu")
    lex = Lexicon()
    cfg = Settings(mentions_detector="multichannel", lexicon_path=ev.ROOT / "data" / "lexicon.yaml")
    variants = ["none", *OPERATING_POINTS]
    sys_by: dict[str, dict[str, list]] = {v: {} for v in variants}
    parsed = {}
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "lb.db")
        replay.reset()
        for i, d in enumerate(docs, 1):
            nid = f"litbank-{d}"
            txt, gms = parse_document(
                ev.LITBANK_BASE / "brat" / f"{d}_brat.txt",
                ev.LITBANK_BASE / "conll" / f"{d}_brat.conll",
                ev.LITBANK_BASE / "brat" / f"{d}_brat.ann",
            )
            parsed[d] = (txt, gms)
            ingest_document(store, nid, txt)
            detect_mentions(nid, store, detector=replay, lexicon=lex, settings=cfg, use_commonness_filter=False)
            resolve_novel(nid, store, lexicon=lex, settings=cfg)
            apply_coref_evidence(store, nid, predictor=predictor, conflict_policy="decline")
            store.conn.commit()
            sys_by["none"][d] = lb_sys(store, nid, persons_only=True)
            for point in OPERATING_POINTS:
                link_pronouns_discourse(store, nid, config=config_for(point))
                sys_by[point][d] = lb_sys(store, nid, persons_only=True)
                retract_discourse_links(store, nid)
            if i % 10 == 0:
                print(f"[{i}/{len(docs)}] {time.perf_counter() - t0:.0f}s", flush=True)
        store.close()
    out: dict = {"docs": len(docs), "split": "LitBank i%5!=0 (80 docs), never tuned on", "variants": {}}
    for v in variants:
        sc = score_litbank({d: (parsed[d][1], sys_by[v][d]) for d in docs}, prop_only=False, key_restricted=False)
        gm, sm = ev._litbank_maps(parsed, docs, sys_by[v])
        wm = ev._wrong_merges(gm, sm)
        out["variants"][v] = {
            **{k: sc[k] for k in KEYS},
            "wrong_per_100_gold": round(100 * wm["wrong"] / max(len(gm), 1), 2),
            "wrong_per_100_linked": wm["rate_pct"],
            "linked_coverage_pct": round(100 * wm["linked"] / max(len(gm), 1), 2),
        }
        print(v, out["variants"][v], flush=True)
    out["runtime_s"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
