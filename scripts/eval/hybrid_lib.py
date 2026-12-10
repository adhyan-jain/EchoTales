"""Shared pieces for the WP2 hybrid pronoun linking runs (dev tuning, frozen test, LitBank).

Why a library: dev operating points are chosen on cross-fitted dev probabilities and then applied *unchanged* to
test and LitBank, so the scoring, span rewriting and link-selection code must be the same function in all three.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import oracle_decomposition as od  # noqa: E402
import scoreboard as sb  # noqa: E402
from echotales.pipeline.eval.bookcoref import load_bookcoref_record, to_gold_set  # noqa: E402
from echotales.pipeline.eval.gold import GoldSet  # noqa: E402

KEYS = ("LEA_P", "LEA_R", "LEA_F1", "CoNLL_F1", "MUC_F1", "B3_F1", "CEAFe_F1")
EXTRA = ("wrong_per_100_gold", "wrong_per_100_linked", "linked_coverage_pct", "mention_R")


class RangeCtx:
    """P&P gold restricted to chapters lo..hi, scored through the one scoreboard definition."""

    def __init__(self, lo: int, hi: int) -> None:
        doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
        g, self.meta = to_gold_set(doc, novel_id=sb.NOVEL)
        self.lo, self.hi = lo, hi
        self.gold = GoldSet(novel_id=sb.NOVEL, mentions=[m for m in g.mentions if lo <= m.chapter <= hi])
        self.gm = {(int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity for m in self.gold.mentions if m.identity}
        self.chapters = sorted({int(m.chapter) for m in self.gold.mentions})

    def score(self, spans: list) -> dict:
        r = sb._score(self.gold, self.meta, [tuple(x) for x in spans])
        sm = {(int(c), a, b): cl for c, a, b, cl in spans}
        out = {k: round(r[k], 2) for k in KEYS + EXTRA}
        out["merge_precision_pct"] = round(100 - r["wrong_per_100_linked"], 2)
        out["wrong_merged_mentions"] = r["wrong_merges"]["wrong"]
        out["linked_mentions"] = r["wrong_merges"]["linked"]
        out["n_gold"] = len(self.gm)
        out["split"] = od.split_stats(self.gm, sm)
        return out


def in_range(spans: list, lo: int, hi: int) -> list:
    return [tuple(x) for x in spans if lo <= int(x[0]) <= hi]


def link_spans(base_spans: list, links: dict[tuple[int, int, int], str]) -> list:
    """Frozen no-discourse EGIS spans with the hybrid's pronoun links written in as cluster ids (Self ids)."""
    return [(c, a, b, links.get((int(c), a, b), cl)) for c, a, b, cl in base_spans]


def fcoref_raw_spans(cache: dict, lo: int, hi: int) -> list:
    out = []
    for c in cache["chapters"]:
        if lo <= c["chapter"] <= hi:
            for i, cl in enumerate(c["clusters"]):
                for a, b in cl:
                    out.append((c["chapter"], a, b, f"fc{c['chapter']}_{i}"))
    return out


def fcoref_clusters_by_chapter(cache: dict) -> dict[float, list[list[tuple[int, int]]]]:
    return {float(c["chapter"]): [[(a, b) for a, b in cl] for cl in c["clusters"]] for c in cache["chapters"]}


def best_links(props: list, prob: dict[int, float], thr: float) -> dict[str, tuple]:
    """mention id -> (p, proposal) of the best checker-passing candidate with p >= thr. `prob` is keyed by id(proposal)."""
    best: dict[str, tuple] = {}
    for p in props:
        if p.violations:
            continue
        pr = prob[id(p)]
        cur = best.get(p.mention.id)
        if cur is None or (pr, p.self_id) > (cur[0], cur[1].self_id):
            best[p.mention.id] = (pr, p)
    return {k: v for k, v in best.items() if v[0] >= thr}


def links_to_spans_map(best: dict[str, tuple]) -> dict[tuple[int, int, int], str]:
    return {(int(p.mention.chapter), p.mention.offset, p.mention.offset + len(p.mention.text)): p.self_id for _pr, p in best.values()}


def load_json(p: Path):
    return json.loads(p.read_text())
