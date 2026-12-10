"""WP13b: text pairs for the Phase G cross-encoder arm, one per labelled-or-not proposal row of wp13_lib.label_doc.

Why text built from the none-state store only: the candidate packet must be what a causal reader knows at the pronoun,
so every name, designation and event sentence comes from mentions of that Self strictly BEFORE the pronoun (names-only
state, no pronoun links), never from the gold or from later text. Row order is identical to `label_doc` (live proposals
in `doc.props` order) so the text list lines up with the cached rows_*.pkl; `align_ok` checks that by (mention id, self).
"""

from __future__ import annotations

import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wp13_lib as L  # noqa: N812
from echotales.core.store import Store

WINDOW = 320  # chars of mention context each side: ~60 words, fits max_len 256 together with the packet
EVENT_CHARS = 110


def sent_around(text: str, a: int, b: int, span: int = EVENT_CHARS) -> str:
    return " ".join(text[max(0, a - span // 2): b + span].split())


def mention_context(text: str, off: int, length: int) -> str:
    lo, hi = max(0, off - WINDOW), min(len(text), off + length + WINDOW // 2)
    return " ".join((text[lo:off] + " [[ " + text[off:off + length] + " ]] " + text[off + length:hi]).split())


def candidate_packet(prior: list[tuple[int, str]], text: str) -> str:
    """`prior`: (offset, surface) of this Self's name mentions before the pronoun, in offset order."""
    if not prior:
        return "no earlier name mention"
    cnt = collections.Counter(s for _o, s in prior)
    names = ", ".join(n for n, _ in cnt.most_common(3))
    recent = []
    for _o, s in reversed(prior):
        if s not in recent:
            recent.append(s)
        if len(recent) == 3:
            break
    last_o, last_s = prior[-1]
    return f"names: {names} | recent: {', '.join(recent)} | last seen: {sent_around(text, last_o, last_o + len(last_s))}"


def doc_texts(doc) -> list[tuple[str, str, str, str]]:
    """(mention id, self id, mention_ctx, packet) per live proposal, in label_doc order."""
    st = Store(str(doc.none_db))
    text_of = L.chapter_text(st, doc.nid)
    by_self: dict[tuple, list[tuple[int, str]]] = collections.defaultdict(list)
    for m in st.get_mentions(doc.nid):
        if m.target_id and m.entity_label in (None, "", "character", "person"):
            by_self[(m.target_id, float(m.chapter))].append((m.offset, m.text))
    chapters = sorted({k[1] for k in by_self})
    for v in by_self.values():
        v.sort()
    out = []
    for p in (p for p in doc.props if not p.violations):
        m = p.mention
        t = text_of(float(m.chapter))
        cur = [(o, s) for o, s in by_self.get((p.self_id, float(m.chapter)), []) if o < m.offset]
        if cur:
            pk = candidate_packet(cur, t)
        else:
            # offsets of an older chapter index another text, so only the names (not an event sentence) carry over
            old = [s for c in chapters if c < float(m.chapter) for _o, s in by_self.get((p.self_id, c), [])]
            pk = f"names: {', '.join(list(dict.fromkeys(reversed(old)))[:3])} | earlier chapter only" if old else candidate_packet([], t)
        out.append((m.id, p.self_id, mention_context(t, m.offset, len(m.text)), pk))
    st.close()
    return out


def align_ok(rows: list[dict], texts: list[tuple[str, str, str, str]]) -> bool:
    return len(rows) == len(texts) and all(r["mid"] == t[0] and r["self"] == t[1] for r, t in zip(rows, texts, strict=True))
