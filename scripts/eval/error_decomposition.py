"""Loss-stage decomposition of a system's P&P coreference output, per mention type.

Why: the plan says pronoun work is chosen from a measured decomposition, not
assumed. Each gold mention falls in exactly one bucket:
  undetected      no system span with the same (chapter, start, end)
  unlinked        detected but its cluster is a singleton (`__single__`)
  wrong_cluster   detected and linked, but to a cluster whose majority gold
                  entity differs from this mention's gold entity
  correct         detected and linked to the cluster whose majority gold
                  entity matches
Majority-gold mapping is a diagnostic proxy (it is not LEA); it is used only
to rank where the loss is. `long_distance` counts correct+wrong buckets split
by whether the gold entity's nearest previous gold mention is >1 chapter back
is NOT attempted here; distance is reported as chapters since the entity's
previous mention for the loss buckets only.
Split rules: `dev` = chapters 1-20 only; never pass `test` for tuning.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from echotales.pipeline.eval.bookcoref import load_bookcoref_record, to_gold_set

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
SENTS = ROOT / "data/external/bookcoref/predictions/off_the_shelf/booknlp.jsonl"
SPLITS = {"dev": (1, 20), "test": (21, 10_000)}


def decompose(spans: list, lo: int, hi: int) -> dict:
    doc = load_bookcoref_record(TEST, doc_key="pride_and_prejudice_1342", sentences_jsonl=SENTS)
    gold, meta = to_gold_set(doc, novel_id="pride-and-prejudice")
    gm = [m for m in gold.mentions if m.identity and lo <= m.chapter <= hi]
    sys_map = {(int(c), a, b): cl for c, a, b, cl in spans if lo <= int(c) <= hi}

    # Majority gold identity per system cluster (only clusters with >=2 mentions).
    by_cluster: dict[str, Counter] = defaultdict(Counter)
    for m in gm:
        sp = (int(m.chapter), m.offset, m.offset + len(m.surface))
        if sp in sys_map:
            by_cluster[sys_map[sp]][m.identity] += 1
    majority = {c: cnt.most_common(1)[0][0] for c, cnt in by_cluster.items()}

    last_seen: dict[str, int] = {}
    table: dict[str, Counter] = defaultdict(Counter)
    far: dict[str, Counter] = defaultdict(Counter)
    for m in sorted(gm, key=lambda x: (x.chapter, x.offset)):
        sp = (int(m.chapter), m.offset, m.offset + len(m.surface))
        mt = meta[m.key].mention_type if m.key in meta else "other"
        if sp not in sys_map:
            bucket = "undetected"
        else:
            cid = sys_map[sp]
            if cid.startswith("__single__"):
                bucket = "unlinked"
            elif majority.get(cid) == m.identity:
                bucket = "correct"
            else:
                bucket = "wrong_cluster"
        table[mt][bucket] += 1
        prev = last_seen.get(m.identity)
        gap = "first" if prev is None else ("same_chapter" if prev == int(m.chapter) else "earlier_chapter")
        far[bucket][gap] += 1
        last_seen[m.identity] = int(m.chapter)
    total = Counter()
    for c in table.values():
        total.update(c)
    return {
        "n_gold": len(gm),
        "overall": dict(total),
        "by_mention_type": {k: dict(v) for k, v in table.items()},
        "bucket_by_antecedent_distance": {k: dict(v) for k, v in far.items()},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spans", required=True, help="JSON [[chapter,start,end,cluster],...]")
    ap.add_argument("--split", choices=["dev"], default="dev", help="dev only: tuning must not look at test")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    lo, hi = SPLITS[a.split]
    spans = json.loads(Path(a.spans).read_text())
    res = decompose(spans, lo, hi)
    Path(a.out).write_text(json.dumps(res, indent=2))
    n = res["n_gold"]
    print("n_gold", n, {k: f"{100 * v / n:.1f}%" for k, v in res["overall"].items()})
    for mt, c in sorted(res["by_mention_type"].items(), key=lambda kv: -sum(kv[1].values())):
        t = sum(c.values())
        print(f"  {mt:8s} n={t:5d}", {k: f"{100 * v / t:.0f}%" for k, v in c.items()})


if __name__ == "__main__":
    main()
