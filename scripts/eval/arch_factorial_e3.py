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

BLOCK_TOKENS = 60_000  # est. tokens per P&P chunk: well inside 200k even with markers and the answer
# Worst-case compact output per chunk is 8 tokens x candidates + 300. 700 candidates -> 5,900 <= 6,000, which leaves headroom under the
# smallest max output of any planned model (8,192: DeepSeek V3.2, Qwen3 32B). Measured defect it fixes: the first chunking (whole
# chapters, up to 3,636 candidates/chunk, answers up to 29k tokens) made all five P&P TEST chunks unanswerable on those two models.
MAX_CAND_PER_CHUNK = 700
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
    chapters_text = {int(c[0]): c[3] for c in chapters}
    for split, lo, hi, ev in (("pp_test", 21, 61, "exposed_test"), ("pp_dev", 1, 20, "development")):
        cache = json.loads((F.FINAL / ("fcoref_dev_clusters.json" if split == "pp_dev" else "fcoref_test_clusters.json")).read_text())
        egis = json.loads((F.CACHE / f"pp_{split}_egis.json").read_text())["egis_none"]
        fc = F.fcoref_units(cache, lo, hi)
        _, gold = F.pp_gold(lo, hi)
        chunks, kept, dropped, cross = [], {}, 0, 0
        cur: list[tuple[int, int, int]] = []  # segments (chapter, start, end) of the chunk being built
        cur_c = cur_tok = 0

        def flush() -> None:
            nonlocal cur, cur_c, cur_tok
            if cur:
                chunks.append(cur)
            cur, cur_c, cur_tok = [], 0, 0

        for c in chapters:
            n, ctext = int(c[0]), c[3]
            if not lo <= n <= hi:
                continue
            raw = [(a, b) for a, b, _ in egis.get(str(n), [])] + [(a, b) for a, b, _ in fc.get(n, [])]
            sp, d = prune([x for x in raw if x[1] <= len(ctext)])
            dropped += d
            pos, paras = 0, []
            for line in ctext.split("\n"):  # P&P paragraphs are single-newline separated
                if line.strip():
                    paras.append((pos, pos + len(line)))
                pos += len(line) + 1
            seg_start = seg_end = None
            for ps, pe in paras:
                inside = [(a, b) for a, b in sp if a >= ps and b <= pe]
                cross += sum(1 for a, b in sp if ps <= a < pe and b > pe)
                est = int((pe - ps + 12 * len(inside)) / 3.2 * 1.15)
                if cur_c + len(inside) > MAX_CAND_PER_CHUNK or (cur_tok + est > BLOCK_TOKENS and (cur or seg_start is not None)):
                    if seg_start is not None:
                        cur.append((n, seg_start, seg_end))
                        seg_start = seg_end = None
                    flush()
                if seg_start is None:
                    seg_start = ps
                seg_end = pe
                cur_c += len(inside)
                cur_tok += est
                kept.setdefault(n, []).extend(inside)
            if seg_start is not None:
                cur.append((n, seg_start, seg_end))
        flush()
        cand_by_ch = {int(c[0]): sorted(kept.get(int(c[0]), [])) for c in chapters}
        for bi, segs in enumerate(chunks):
            text, spans = "", []
            for ch, s0, e0 in segs:
                spans += [(a - s0 + len(text), b - s0 + len(text)) for a, b in cand_by_ch[ch] if a >= s0 and b <= e0]
                text += chapters_text[ch][s0:e0] + "\n\n"
            rows.append(_row(split, f"{split}_b{bi}", text, spans, ev,
                             chapters=sorted({s[0] for s in segs}), segments=[list(s) for s in segs]))
        hit = tot = 0
        for n, g in gold.items():
            h, t = _recall([(a, b) for a, b, _ in g], cand_by_ch.get(n, []))
            hit, tot = hit + h, tot + t
        rec[split] = {"gold_mentions": tot, "gold_overlapped_by_candidate": hit, "candidate_recall": round(hit / tot, 4), "dropped_overlap": dropped,
                      "dropped_crossing_paragraph": cross, "chunks": len(chunks)}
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


# ---------------------------------------------------------------------------------------------------- round 2: cross-chunk linking
# A chunk's entity ids (E1, E2, ...) are only meaningful inside that chunk, so whole-book coreference needs a second pass. It runs
# chunk by chunk (output stays small and under every model's max output): the model sees the KNOWN book entities so far (id plus up to
# three surface forms) and the NEW chunk's entities (id, top three surface forms, the sentence of the first mention), and answers
# `cK:En=Bm` for each new entity, reusing a known Bm or opening a new one. Prompts are built from round-1 outputs, so they cannot
# exist before round 1 has run; the dry-run estimator sizes them from expected entity counts instead (estimated_only rows).
import collections  # noqa: E402
import re  # noqa: E402

SYSTEM_LINK = ("You link person entities across consecutive chunks of one novel. KNOWN lists book entities as `Bn: name; name; name`. NEW lists "
               "entities of the next chunk as `cK:En: name; name; name | first mention: sentence`. For each NEW entity output `cK:En=Bn`, where Bn "
               "is the KNOWN book entity it is the same person as, or a new id Bn (continue numbering after the highest known id) if it is nobody "
               "known. Output the pairs separated by spaces and nothing else.")
_LINK = re.compile(r"c(\d+):E(\d+)\s*=\s*B(\d+)")


def chunk_index(item_id: str) -> int:
    return int(item_id.rsplit("_b", 1)[1])


def entity_summaries(row: dict, answer: str) -> dict[int, dict]:
    """Round-1 answer -> {entity number: {forms: top 3 surface forms, first: first-mention sentence}} (non-person `X` dropped)."""
    plain, spans = _parse(row)
    pairs = {int(i): int(e) for i, e in re.findall(r"m(\d+)\s*:\s*E(\d+)\b", answer) if int(i) in spans}
    forms: dict[int, collections.Counter] = collections.defaultdict(collections.Counter)
    first: dict[int, int] = {}
    for i in sorted(pairs):
        a, b = spans[i]
        forms[pairs[i]][plain[a:b].strip()] += 1
        first.setdefault(pairs[i], a)
    out = {}
    for e, c in forms.items():
        a = first[e]
        lo = max(plain.rfind(x, 0, a) for x in (". ", "? ", "! ", "\n")) + 1
        hi = min([k for k in (plain.find(x, a) for x in (". ", "? ", "! ", "\n")) if k >= 0] or [len(plain)])
        out[e] = {"forms": [f for f, _ in c.most_common(3)], "first": plain[lo:hi + 1].strip()[:220]}
    return out


def _parse(row: dict) -> tuple[str, dict[int, tuple[int, int]]]:
    import arch_factorial_score as S
    return S.parse_marked(row["messages"][0]["content"])


class Linker:
    """Sequential cross-chunk linker for one split. `ask(row) -> answer text` is the model call (a fake in tests)."""

    def __init__(self, split: str, evidence: str) -> None:
        self.split, self.evidence = split, evidence
        self.registry: dict[int, collections.Counter] = {}
        self.mapping: dict[tuple[int, int], int] = {}

    def build(self, k: int, summaries: dict[int, dict]) -> dict:
        known = "\n".join(f"B{b}: " + "; ".join(f for f, _ in c.most_common(3)) for b, c in sorted(self.registry.items())) or "(none yet)"
        new = "\n".join(f"c{k}:E{e}: " + "; ".join(s["forms"]) + f" | first mention: {s['first']}" for e, s in sorted(summaries.items()))
        user = f"KNOWN:\n{known}\n\nNEW:\n{new}\n\nOutput one pair per NEW entity."
        return P.row("e3", "D", f"{self.split}_link{k}", "pride_and_prejudice", SYSTEM_LINK, user, "cK:En=Bn pairs",
                     min(8_000, 12 * len(summaries) + 100), rnd=2, evidence=self.evidence, candidates=len(summaries) * 2)

    def apply(self, k: int, summaries: dict[int, dict], answer: str) -> None:
        got = {(int(c), int(e)): int(b) for c, e, b in _LINK.findall(answer) if int(c) == k and int(e) in summaries}
        nxt = max(self.registry, default=0)
        for e, s in sorted(summaries.items()):
            b = got.get((k, e))
            if b is None:  # model skipped it: keep it as its own book entity rather than guessing a merge
                nxt += 1
                b = nxt
            nxt = max(nxt, b)
            self.mapping[(k, e)] = b
            self.registry.setdefault(b, collections.Counter()).update(dict.fromkeys(s["forms"], 1))


def run_link_round(split: str, evidence: str, chunk_rows: list[dict], round1: dict[str, str], ask: Any) -> tuple[dict[tuple[int, int], int], list[dict]]:
    """Walk the chunks in order, build each linking prompt from round-1 outputs, ask, update the registry. Returns (mapping, rows asked)."""
    lk, asked = Linker(split, evidence), []
    for r in sorted(chunk_rows, key=lambda r: chunk_index(r["item_id"])):
        k = chunk_index(r["item_id"])
        summ = entity_summaries(r, round1.get(r["item_id"], ""))
        if not summ:
            continue
        lrow = lk.build(k, summ)
        asked.append(lrow)
        lk.apply(k, summ, ask(lrow))
    return lk.mapping, asked
