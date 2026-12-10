"""Adapter: local BookNLP output -> the cluster-proposal format the f-coref proposal path already uses.

f-coref proposals are `{"chapters": [{"chapter": n, "clusters": [[[start, end], ...], ...]}]}` with chapter-local,
end-exclusive character offsets over the chapter text (`split_into_chapters`), clusters of >=2 mentions
(`FCorefPredictor.predict_clusters` / proposal_overlap.py's FC_CACHE). BookNLP is book-level, so a cluster spanning
chapters is split into one chapter-local cluster per chapter (what chapter-by-chapter f-coref would also yield; the
cross-chapter links stay available as `book_clusters`). Singletons are dropped because f-coref never emits them.

    from booknlp_proposals import pnp_proposals, litbank_proposals
    pnp_proposals("small", person_only=True, lo=1, hi=20)   # -> {"chapters": [...]} like FC_CACHE
    litbank_proposals("small", "1023_bleak_house", person_only=True)  # -> [[(start, end), ...], ...] doc char offsets

CLI writes data/scratch/replan/booknlp_runs/booknlp_pnp_<filter>_dev_clusters.json in the FC_CACHE shape.
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import booknlp_score as bs  # noqa: E402
import scoreboard as sb  # noqa: E402
from echotales.pipeline.eval.bookcoref import split_into_chapters  # noqa: E402


def pnp_proposals(model: str = "small", *, person_only: bool = True, lo: int = 1, hi: int = 10_000) -> dict:
    run = json.loads((bs.RUNS / f"pnp_{model}.json").read_text())
    doc = sb.load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    chapters = split_into_chapters(doc.tokens)
    bs.mark_characters(run)
    toks, _al = bs.align_pnp(run, bs.FILTERS["person" if person_only else "all"])
    by_ch: dict[int, dict[str, list]] = collections.defaultdict(lambda: collections.defaultdict(list))
    book: dict[str, list] = collections.defaultdict(list)
    for a, b, cid in toks:
        hit = sb._chapter_of(chapters, a)
        if hit is None:
            continue
        ch, clo, chi, cs = hit
        if b >= chi or not (lo <= ch <= hi):
            continue
        span = [cs[a - clo][0], cs[b - clo][1]]
        by_ch[int(ch)][cid].append(span)
        book[cid].append([int(ch), *span])
    out = [{"chapter": ch, "clusters": [sorted(v) for v in cl.values() if len(v) >= 2]} for ch, cl in sorted(by_ch.items())]
    return {"device": "cpu", "wallclock_s": run["wallclock_s"], "source": f"booknlp {model} local ({'PER only' if person_only else 'all clusters'})",
            "chapters": out, "book_clusters": [v for v in book.values() if len(v) >= 2]}


def litbank_proposals(model: str, doc: str, *, person_only: bool = True) -> list[list[tuple[int, int]]]:
    run = json.loads((bs.RUNS / f"litbank80_{model}.json").read_text())
    filt = bs.FILTERS["person" if person_only else "all"]
    cl: dict[str, list] = collections.defaultdict(list)
    for m in run["docs"][doc]["mentions"]:
        if filt(m):
            cl[m["cluster"]].append((m["start"], m["end"]))
    return [sorted(v) for v in cl.values() if len(v) >= 2]


def main() -> None:
    model = sys.argv[1] if len(sys.argv) > 1 else "small"
    for person_only in (True, False):
        p = pnp_proposals(model, person_only=person_only, lo=1, hi=20)
        dest = bs.RUNS / f"booknlp_pnp_{'person' if person_only else 'all'}_dev_clusters.json"
        dest.write_text(json.dumps(p))
        print(dest.name, sum(len(c["clusters"]) for c in p["chapters"]), "chapter-local clusters")


if __name__ == "__main__":
    main()
