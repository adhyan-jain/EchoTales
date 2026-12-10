"""E3 coreference packs: the frontier links SYSTEM-detected candidate mentions only, never gold mentions.

Candidates are the union of the EGIS detector spans and f-coref spans cached by the replan (data/scratch/replan/fair,
data/scratch/final). Gold appears only in `candidate_recall`, a separate report: mention recall of any E3 result is bounded
by the candidate set, and LitBank-80 here measures annotation quality, not EGIS generalisation (EGIS was tuned on it).
Overlapping candidates cannot both carry an inline marker, so the earlier-starting (then longer) one is kept and the rest are
counted as `dropped_overlap`.
"""

from __future__ import annotations

import json
from typing import Any

import arch_factorial_packs as P
import fair_compare as F
from echotales.pipeline.eval.bookcoref import load_bookcoref_record, split_into_chapters

BLOCK_TOKENS = 60_000  # est. tokens per P&P block: well inside 200k even with markers and the answer
SYSTEM = ("You group mentions of the same person in a novel. Mentions are marked inline as <mN>text</m>. For each marked mention "
          "output `mN:En` where En is a person entity id you invent (E1, E2, ...; the same id for every mention of the same "
          "person), or `mN:X` if the mention is not a person. Output the pairs separated by spaces and nothing else.")
USER = "Text:\n{text}\n\nOutput one pair per marked mention, in order."


def prune(spans: list[tuple[int, int]]) -> tuple[list[tuple[int, int]], int]:
    s = sorted(set(spans), key=lambda x: (x[0], -(x[1] - x[0])))
    keep: list[tuple[int, int]] = []
    for a, b in s:
        if not keep or a >= keep[-1][1]:
            keep.append((a, b))
    return keep, len(s) - len(keep)


def mark(text: str, spans: list[tuple[int, int]]) -> str:
    out, pos = [], 0
    for n, (a, b) in enumerate(spans):
        out += [text[pos:a], f"<m{n}>", text[a:b], "</m>"]
        pos = b
    return "".join(out + [text[pos:]])


def _recall(gold: list[tuple[int, int]], cand: list[tuple[int, int]]) -> tuple[int, int]:
    hit = sum(any(a < d and c < b for c, d in cand) for a, b in gold)
    return hit, len(gold)


def _row(split: str, item: str, text: str, spans: list[tuple[int, int]], evidence: str, **meta: Any) -> dict:
    return P.row("e3", "D", item, split_source(split), SYSTEM, USER.format(text=mark(text, spans)), "mN:En pairs",
                 min(32_000, 8 * len(spans) + 300), evidence=evidence, candidates=len(spans), **meta)


def split_source(split: str) -> str:
    return "pride_and_prejudice" if split.startswith("pp") else "litbank"


def e3() -> tuple[list[dict], dict]:
    rows: list[dict] = []
    rec: dict[str, Any] = {}
    doc = load_bookcoref_record(F.BOOKCOREF_TEST, doc_key=F.DOC, sentences_jsonl=F.PRED_DIR / "booknlp.jsonl")
    chapters = split_into_chapters(doc.tokens)
    for split, lo, hi, ev in (("pp_test", 21, 61, "exposed_test"), ("pp_dev", 1, 20, "development")):
        cache = json.loads((F.FINAL / ("fcoref_dev_clusters.json" if split == "pp_dev" else "fcoref_test_clusters.json")).read_text())
        egis = json.loads((F.CACHE / f"pp_{split}_egis.json").read_text())["egis_none"]
        fc = F.fcoref_units(cache, lo, hi)
        _, gold = F.pp_gold(lo, hi)
        block: list[tuple[int, str, list]] = []
        used, bi, hit, tot, dropped = 0, 0, 0, 0, 0

        def flush() -> None:
            nonlocal block, used, bi
            if block:
                text = ""
                spans: list[tuple[int, int]] = []
                for ch, t, sp in block:
                    spans += [(a + len(text), b + len(text)) for a, b in sp]
                    text += t + "\n\n"
                rows.append(_row(split, f"{split}_b{bi}", text, spans, ev, chapters=[b[0] for b in block]))
                bi += 1
            block, used = [], 0

        for c in chapters:
            n = int(c[0])
            if not lo <= n <= hi:
                continue
            raw = [(a, b) for a, b, _ in egis.get(str(n), [])] + [(a, b) for a, b, _ in fc.get(n, [])]
            sp, d = prune([x for x in raw if x[1] <= len(c[3])])
            dropped += d
            h, t = _recall([(a, b) for a, b, _ in gold.get(n, [])], sp)
            hit, tot = hit + h, tot + t
            est = int((len(c[3]) + 12 * len(sp)) / 3.2 * 1.15)
            if block and used + est > BLOCK_TOKENS:
                flush()
            block.append((n, c[3], sp))
            used += est
        flush()
        rec[split] = {"gold_mentions": tot, "gold_overlapped_by_candidate": hit, "candidate_recall": round(hit / tot, 4), "dropped_overlap": dropped}
    docs = F.lb_docs(False)
    gold, parsed = F.lb_gold(docs, "person")
    hit = tot = dropped = 0
    for d in docs:
        meta = json.loads((F.CACHE / "lb_work" / f"{d}.json").read_text())
        raw = [(a, b) for a, b, _ in meta["spans"]["egis_none"]] + [(a, b) for a, b, _ in meta["spans"]["fcoref_raw"]]
        sp, dr = prune(raw)
        dropped += dr
        h, t = _recall([(a, b) for a, b, _ in gold[d]], sp)
        hit, tot = hit + h, tot + t
        r = _row("litbank", d, parsed[d], sp, "development", doc=d)
        r["meta"]["offsets"] = sp  # lossless candidate offsets so outputs convert to Studio machine candidates
        rows.append(r)
    rec["litbank80"] = {"gold_person_mentions": tot, "gold_overlapped_by_candidate": hit, "candidate_recall": round(hit / tot, 4),
                        "dropped_overlap": dropped}
    return rows, rec


def pilot_docs(k: int = 5) -> list[str]:
    return sorted(F.lb_docs(False), key=lambda d: P.rank(d, "pilot"))[:k]
