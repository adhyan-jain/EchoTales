"""Map PDNC (Pride and Prejudice) gold quote speakers/addressees onto BOOKCOREF chapter text, dev chapters only.

Why: the gold-speaker/addressee oracles need the true speaker of each quote in the coordinates of the
text EGIS ran on (BOOKCOREF tokens joined by spaces, one block per chapter). PDNC addresses a different
text (byte spans into novel_text.txt), so the two are aligned on the alphanumeric stream: each PDNC
sub-quotation is searched, in order, in the BOOKCOREF alphanumeric stream of chapters 1-20.

Dev discipline: only chapters 1..DEV_LAST of the BOOKCOREF text are ever loaded, and PDNC rows are cut at
the PDNC byte position of the end of chapter 20 (located from dev text only), so no chapter 21+ text or
label is touched.
"""

from __future__ import annotations

import ast
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import scoreboard as sb  # noqa: E402
from echotales.pipeline.anaphora.discourse import _QUOTE_RE  # noqa: E402
from echotales.pipeline.eval.bookcoref import (  # noqa: E402
    load_bookcoref_record,
    split_into_chapters,
)

PDNC = ROOT / "data/external/pdnc/PrideAndPrejudice"
DEV_LAST = 20
SLACK = 300  # fuzzy matches can overshoot the true end by edition spelling differences
WIDE = 40000
WINDOW = 6000  # alnum chars a sub-quotation may lie after the previous match (quotes are monotone)

# PDNC main name -> BOOKCOREF character name. Built once from PDNC character_info.csv and the BOOKCOREF
# `characters` list; kinship/alias differences (Miss Bingley = Caroline Bingley) are why this is explicit.
NAME_MAP = {
    "Elizabeth": "Elizabeth Bennet", "Mrs. Bennet": "Mrs Bennet", "Mr. Bennet": "Mr Bennet",
    "Mr. Darcy": "Mr. Darcy", "Jane": "Jane Bennet", "Lady Catherine De Bourgh": "Lady Catherine de Bourgh",
    "Miss Bingley": "Caroline Bingley", "George Wickham": "George Wickham", "Mr. Collins": "Mr William Collins",
    "Mr. Bingley": "Charles Bingley", "Mrs. Gardiner": "Mrs Gardiner", "Lydia": "Lydia Bennet",
    "Charlotte Lucas": "Charlotte Lucas", "Colonel Fitzwilliam": "Colonel Fitzwilliam",
    "Mrs. Reynolds": "Mrs. Reynolds", "Mr. Gardiner": "Mr Gardiner", "Kitty": "Catherine Bennet",
    "Mary": "Mary Bennet", "Maria": "Maria Lucas", "Sir William Lucas": "Sir William Lucas",
    "Lady Lucas": "Lady Lucas", "Mrs. Hurst": "Mrs. Hurst", "Mr. Hurst": "Mr. Hurst",
    "Miss Darcy": "Georgiana Darcy", "Mrs. Philips": "Mrs Philips", "Mr. Philips": "Mr Philips",
    "Mrs. Hill": "Mrs. Hill", "Mrs. Forster": "Mrs. Forster", "Colonel Forster": "Colonel Forster",
    "Miss de Bourgh": "Miss de Bourgh", "Mr. Jones": "Mr. Jones", "Mrs. Jenkinson": "Mrs. Jenkinson",
    "Mrs. Younge": "Mrs. Younge", "Mr. Denny": "Mr. Denny", "Denny": "Mr. Denny",
}


def _alnum(text: str) -> tuple[str, list[int]]:
    out, idx = [], []
    for i, c in enumerate(text):
        if c.isalnum():
            out.append(c.lower())
            idx.append(i)
    return "".join(out), idx


def _names(cell: str) -> list[str]:
    try:
        v = ast.literal_eval(cell)
    except (ValueError, SyntaxError):
        return []
    return [str(x) for x in v] if isinstance(v, (list, tuple)) else []


def build() -> dict:
    """Return {'quotes': [...], 'stats': {...}, 'sys_quotes': {chapter: [(qa,qb),...]}}.

    Each quote: {id, speaker, addressees, sub: [(chapter, a, b)]} in chapter-text char offsets.
    """
    doc = load_bookcoref_record(sb.TEST, doc_key=sb.DOC, sentences_jsonl=sb.PRED_DIR / "booknlp.jsonl")
    chapters = [c for c in split_into_chapters(doc.tokens) if c[0] <= DEV_LAST]
    book, bmap = [], []  # alnum stream and (chapter, char offset) of each alnum char
    for ch_num, _lo, _hi, text, _sp in chapters:
        a, idx = _alnum(text)
        book.append(a)
        bmap.extend((int(ch_num), i) for i in idx)
    book_s = "".join(book)
    sys_quotes = {int(c[0]): [(m.start(), m.end()) for m in _QUOTE_RE.finditer(c[3])] for c in chapters}

    ntext = (PDNC / "novel_text.txt").read_text(encoding="utf-8")
    nal, nidx = _alnum(ntext)
    # The last ~150 chars differ between the two editions (spelling), so anchor 200 chars before the end.
    anchor = book_s[-260:-200]
    pos = nal.find(anchor)
    if pos < 0:
        raise RuntimeError("could not locate end of dev text in PDNC")
    end_byte = nidx[min(pos + 260, len(nidx) - 1)]  # PDNC byte where chapter 20 ends (+-few chars)

    with (PDNC / "quotation_info.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cursor, prev_start = 0, -1
    quotes, n_rows, n_mapped = [], 0, 0
    for r in rows:
        spans = ast.literal_eval(r["quoteByteSpans"])
        if spans[0][0] >= end_byte:
            break
        n_rows += 1
        sub: list[tuple[int, int, int]] = []
        ok = True
        cur, first = cursor, None
        for a, b in spans:
            s, _ = _alnum(ntext[a:b])
            if len(s) < 3:
                ok = False
                break
            # Editions differ in spelling (teazing/teasing), so fall back from the whole sub-quotation to
            # 24-char chunks at its start, middle and end; the first hit anchors the span.
            lo = max(cur - SLACK, prev_start + 1)
            pos = -1
            # Narrow window first (a short quotation must not match far ahead); a long gap without
            # dialogue (chapter 15 to 16 is ~11k chars) needs the wide window, only for long quotations.
            for win in (WINDOW, WIDE) if len(s) >= 40 else (WINDOW,):
                hi = cur + win + len(s)
                pos = book_s.find(s, lo, hi)
                if pos < 0 and len(s) >= 24:
                    for off in (0, max(0, len(s) // 2 - 12), len(s) - 24):
                        hit = book_s.find(s[off : off + 24], lo, hi)
                        if hit >= 0:
                            pos = max(hit - off, lo)
                            break
                if pos >= 0:
                    break
            if pos < 0:
                ok = False
                break
            pos = min(pos, len(bmap) - 1)
            s = s[: len(bmap) - pos]
            ch_a, off_a = bmap[pos]
            ch_b, off_b = bmap[pos + len(s) - 1]
            if ch_a != ch_b:
                ok = False
                break
            sub.append((ch_a, off_a, off_b + 1))
            cur = pos + len(s)
            first = pos if first is None else first
        if not ok:
            continue
        cursor, prev_start = cur, first
        n_mapped += 1
        quotes.append({"id": r["quoteID"], "speaker": r["speaker"], "addressees": _names(r["addressees"]), "sub": sub})
    return {
        "quotes": quotes,
        "sys_quotes": sys_quotes,
        "stats": {"pdnc_quotes_in_dev_range": n_rows, "pdnc_quotes_mapped": n_mapped},
    }


def assign(m: dict) -> dict[tuple[int, int], dict]:
    """(chapter, system quote index) -> {'speaker','addressees','pdnc_id'} by maximal char overlap."""
    out: dict[tuple[int, int], dict] = {}
    best: dict[tuple[int, int], int] = {}
    for q in m["quotes"]:
        for ch, a, b in q["sub"]:
            for qi, (qa, qb) in enumerate(m["sys_quotes"][ch]):
                ov = min(b, qb) - max(a, qa)
                if ov > 0 and ov >= 0.5 * (qb - qa) and ov > best.get((ch, qi), 0):
                    best[(ch, qi)] = ov
                    out[(ch, qi)] = {"speaker": q["speaker"], "addressees": q["addressees"], "pdnc_id": q["id"]}
    return out


if __name__ == "__main__":
    m = build()
    a = assign(m)
    nq = sum(len(v) for v in m["sys_quotes"].values())
    print(m["stats"], "system quotes", nq, "with gold", len(a))
    from collections import Counter
    print(Counter(v["speaker"] for v in a.values()).most_common(30))
    print(re.sub(r"\s+", " ", str(sorted({s for q in m['quotes'] for s in [q['speaker']]}))))
