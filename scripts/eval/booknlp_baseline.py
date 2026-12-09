"""Score BookNLP's off-the-shelf P&P coreference on the exact EGIS test split.

Why this exists: `egis_verify.py` reports EGIS on Pride and Prejudice chapters
21-61 (the held-out half) but BookNLP's own predictions, shipped with BookCoref,
were only used for sentence tokenisation. Without a BookNLP row scored by the
same `score_bookcoref` on the same gold slice, "EGIS beats BookNLP" would be
asserted rather than measured. Pure CPU, no model calls.

Two variants are reported because BookNLP's `clusters` include non-person
entities while its `characters` are person clusters; EGIS is scored
persons-only, so `characters` is the like-for-like row.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from echotales.pipeline.eval.bookcoref import (
    load_bookcoref_record,
    score_bookcoref,
    split_into_chapters,
    to_gold_set,
)
from echotales.pipeline.eval.gold import GoldSet

ROOT = Path(__file__).resolve().parents[2]
# Reuse EGIS's own wrong-merge counter so both systems are measured by one definition.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from egis_verify import _wrong_merges  # noqa: E402

TEST = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
PRED = ROOT / "data/external/bookcoref/predictions/off_the_shelf/booknlp.jsonl"
OUT = ROOT / "data/eval/booknlp_pnp_baseline.json"
DOC = "pride_and_prejudice_1342"
FIRST_TEST_CHAPTER = 21  # same split as egis_verify.py::_run_pnp_test


def _spans(
    clusters: dict[str, list[list[int]]], chapters: list, ntok: int
) -> list[tuple[float, int, int, str]]:
    out: list[tuple[float, int, int, str]] = []
    for cid, mentions in clusters.items():
        for tok_start, tok_end in mentions:
            if tok_start < 0 or tok_end >= ntok or tok_start > tok_end:
                continue
            for ch_num, ch_lo, ch_hi, _text, char_spans in chapters:
                if ch_lo <= tok_start < ch_hi:
                    if ch_num >= FIRST_TEST_CHAPTER and tok_end < ch_hi:
                        out.append(
                            (
                                ch_num,
                                char_spans[tok_start - ch_lo][0],
                                char_spans[tok_end - ch_lo][1],
                                cid,
                            )
                        )
                    break
    return out


def main() -> None:
    doc = load_bookcoref_record(TEST, doc_key=DOC, sentences_jsonl=PRED)
    chapters = split_into_chapters(doc.tokens)
    gold_all, meta = to_gold_set(doc, novel_id="pride-and-prejudice")
    gold = GoldSet(
        novel_id="pride-and-prejudice",
        mentions=[m for m in gold_all.mentions if m.chapter >= FIRST_TEST_CHAPTER],
    )
    pred = next(
        json.loads(line)
        for line in PRED.read_text(encoding="utf-8").splitlines()
        if DOC in line[:80]
    )
    results = {}
    for name, key in (("booknlp_characters_persons", "characters"), ("booknlp_all_clusters", None)):
        clusters = (
            pred["characters"] if key else {str(i): c for i, c in enumerate(pred["clusters"])}
        )
        spans = _spans(clusters, chapters, len(doc.tokens))
        results[name] = score_bookcoref(gold, meta, spans, mention_types=None, key_restricted=False)
        gm = {
            (int(m.chapter), m.offset, m.offset + len(m.surface)): m.identity
            for m in gold.mentions
            if m.identity
        }
        sm = {(int(c), a, b): cl for c, a, b, cl in spans}
        results[name]["wrong_merges"] = _wrong_merges(gm, sm)
    OUT.write_text(
        json.dumps(
            {
                "doc": DOC,
                "split": f"chapters >= {FIRST_TEST_CHAPTER}",
                "n_test_chapters": len({int(m.chapter) for m in gold.mentions}),
                "scorer": "bookcoref.score_bookcoref (same as egis_verify.py)",
                "results": results,
            },
            indent=2,
        )
    )
    for k, v in results.items():
        print(
            k,
            {
                x: v[x]
                for x in (
                    "LEA_P",
                    "LEA_R",
                    "LEA_F1",
                    "CoNLL_F1",
                    "system_mentions",
                    "gold_mentions",
                )
            },
        )


if __name__ == "__main__":
    main()
