"""Run local BookNLP and save raw mentions with character offsets (no scoring, no tuning).

Executed with the BookNLP env's python, never the main .venv (see scripts/eval/booknlp_env/setup.sh):

    data/scratch/booknlp_venv/bin/python scripts/eval/booknlp_run.py pnp [--model small]
    data/scratch/booknlp_venv/bin/python scripts/eval/booknlp_run.py litbank [--model small]

Why raw output only: the harness that scores BookNLP (booknlp_score.py, main venv) must be able to re-score the same
predictions under different mention filters (all clusters vs person-only) without re-running a 20-minute model. Each
record keeps BookNLP's entity category so the filter is a scoring decision, not a run-time one.

Inputs are exactly what the gold scorers see: P&P is the BOOKCOREF token list joined by single spaces (the same text
`split_into_chapters` builds per chapter), LitBank is the brat .txt. LitBank docs with index i%5==0 are the untouched
final holdout and are never listed here, so they cannot be run or opened.
"""

from __future__ import annotations

import argparse
import csv
import json
import resource
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "data/scratch/replan/booknlp_runs"
BOOKCOREF_TEST = ROOT / "data/external/bookcoref/annotations/bookcoref_annotations/full/test.jsonl"
BOOKCOREF_SENTS = ROOT / "data/external/bookcoref/predictions/off_the_shelf/booknlp.jsonl"
LITBANK_TXT = ROOT / "data/external/litbank/coref/brat"  # the text whose offsets the gold uses
DOC = "pride_and_prejudice_1342"


def pnp_text() -> tuple[str, list[list[int]]]:
    """Whole-book text as BOOKCOREF tokens joined by one space, plus each token's (start, end) char span."""
    row = next(json.loads(ln) for ln in BOOKCOREF_TEST.read_text(encoding="utf-8").splitlines() if DOC in ln[:80])
    sents = row.get("sentences")
    if not sents:
        sents = next(json.loads(ln) for ln in BOOKCOREF_SENTS.read_text(encoding="utf-8").splitlines() if DOC in ln[:80])["sentences"]
    tokens = [t for s in sents for t in s]
    spans, parts, pos = [], [], 0
    for i, t in enumerate(tokens):
        if i:
            parts.append(" ")
            pos += 1
        parts.append(t)
        spans.append([pos, pos + len(t)])
        pos += len(t)
    return "".join(parts), spans


def litbank_docs() -> list[str]:
    all_docs = sorted(p.name.removesuffix("_brat.txt") for p in LITBANK_TXT.glob("*_brat.txt"))
    return [d for i, d in enumerate(all_docs) if i % 5 != 0]  # i%5==0 holdout is never opened


def run_booknlp(text: str, tag: str, model: str, pipeline: str) -> dict:
    from booknlp.booknlp import BookNLP

    with tempfile.TemporaryDirectory(prefix="booknlp_") as td:
        inp = Path(td) / f"{tag}.txt"
        inp.write_text(text, encoding="utf-8")
        out = Path(td) / "out"
        t0 = time.perf_counter()
        BookNLP("en", {"pipeline": pipeline, "model": model}).process(str(inp), str(out), tag)
        wall = time.perf_counter() - t0
        # Measured on P&P (curly quotes): the `byte_onset`/`byte_offset` columns are already CHARACTER offsets into the input,
        # so decoding them as UTF-8 bytes drifted every mention after the first non-ASCII character (exact alignment 4.7%).
        tok_char: dict[int, tuple[int, int]] = {}
        with open(out / f"{tag}.tokens", encoding="utf-8") as fh:
            for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
                tok_char[int(r["token_ID_within_document"])] = (int(r["byte_onset"]), int(r["byte_offset"]))
        ments = []
        with open(out / f"{tag}.entities", encoding="utf-8") as fh:
            for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
                a, b = int(r["start_token"]), int(r["end_token"])
                if a not in tok_char or b not in tok_char:
                    continue
                ments.append({"cluster": r["COREF"], "cat": r["cat"], "prop": r["prop"], "start_token": a, "end_token": b,
                              "start": tok_char[a][0], "end": tok_char[b][1], "text": r["text"]})
        book = json.loads((out / f"{tag}.book").read_text(encoding="utf-8"))
        chars = [{"id": c["id"], "count": c.get("count"), "names": [n["n"] for n in c.get("mentions", {}).get("proper", [])][:5]} for c in book.get("characters", [])]
    return {"mentions": ments, "n_tokens": len(tok_char), "wallclock_s": round(wall, 1), "book_characters": chars}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", choices=["pnp", "litbank", "litbank20"])
    ap.add_argument("--model", default="small", choices=["small", "big"])
    ap.add_argument("--limit", type=int, default=0, help="litbank: first N exposed docs (smoke only)")
    a = ap.parse_args()
    RUNS.mkdir(parents=True, exist_ok=True)
    pipeline = "entity,quote,coref"  # BookNLP refuses coref without quote attribution
    if a.target == "pnp":
        text, spans = pnp_text()
        res = run_booknlp(text, "pnp", a.model, pipeline)
        res.update({"doc": DOC, "model": a.model, "gold_token_spans": spans, "n_gold_tokens": len(spans), "text_chars": len(text)})
        res["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
        (RUNS / f"pnp_{a.model}.json").write_text(json.dumps(res))
        print("pnp", a.model, len(res["mentions"]), "mentions", res["wallclock_s"], "s rss", res["peak_rss_mb"], "MB")
        return
    if a.target == "litbank20":  # final pass only; BookNLP is LitBank-contaminated, labelled so in the report
        allp = sorted(p.name.removesuffix("_brat.txt") for p in LITBANK_TXT.glob("*_brat.txt"))
        docs = [d for i, d in enumerate(allp) if i % 5 == 0]
        assert len(docs) == 20, len(docs)
    else:
        docs = litbank_docs()
        assert len(docs) == 80, len(docs)
    if a.limit:
        docs = docs[: a.limit]
    out_p = RUNS / (f"litbank20_{a.model}.json" if a.target == "litbank20" else f"litbank80_{a.model}.json")
    done = json.loads(out_p.read_text()) if out_p.exists() and not a.limit else {"model": a.model, "docs": {}}
    t0 = time.perf_counter()
    for d in docs:
        if d in done["docs"]:
            continue
        text = (LITBANK_TXT / f"{d}_brat.txt").read_text(encoding="utf-8")
        r = run_booknlp(text, "doc", a.model, pipeline)
        r["text_chars"] = len(text)
        done["docs"][d] = r
        out_p.write_text(json.dumps(done))
        print(d, len(r["mentions"]), r["wallclock_s"], "s", flush=True)
    done["total_wallclock_s"] = round(sum(r["wallclock_s"] for r in done["docs"].values()), 1)
    done["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    out_p.write_text(json.dumps(done))
    print("litbank done", len(done["docs"]), "docs", done["total_wallclock_s"], "s rss", done["peak_rss_mb"], "MB")


if __name__ == "__main__":
    sys.exit(main())
