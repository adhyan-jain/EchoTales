"""The world glossary, learned per novel from its own text.

No term list is written by hand. Candidates are noun phrases that recur across many chapters and are rare in other
novels (a contrast corpus supplies "rare elsewhere" without any English word list); a model then keeps the ones that are
world terms (titles, roles, institutions, practices, system terms) and drafts each entry from up to 12 usage sentences
spread over the volume. Every claim is tagged `text` (with a quote that must occur in the gathered contexts) or
`general_knowledge` (the model's prior, flagged): the owner's rule is that "elder" means what this book's text makes it
mean, and only falls back on a prior when the text is silent.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.knowledge.common import (
    artifact_id,
    get_artifact,
    model_id_of,
    norm,
    put_artifact,
    quote_in,
)
from echotales.pipeline.llm.tasks import Task
from pydantic import BaseModel, Field

FIELDS = ("definition", "holder_age", "holder_appearance", "holder_dress", "manifestation", "cost", "relation", "other")
_NUMBERS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
# "a" is left out on purpose: "A few", "A gust" outnumber every real "A" rung in all three test novels.
_RUNG = re.compile(rf"\b([a-z]{{3,}})[ -]({'|'.join(_NUMBERS)}|\d{{1,2}})\b", re.IGNORECASE)
_LETTER_RUNG = re.compile(r"(?<![\w'’])([A-FS])[ -]([a-z]{3,})\b")
_SENT = re.compile(r"(?<=[.!?”\"])\s+")
_WORD = re.compile(r"[a-z][a-z'-]+")


class KeepItem(BaseModel):
    term: str
    category: str = ""


class KeepOut(BaseModel):
    terms: list[KeepItem] = Field(default_factory=list)


class Claim(BaseModel):
    field: str = "other"
    text: str
    source: str = "general_knowledge"
    quote: str = ""


class Related(BaseModel):
    term: str
    relation: str = ""


class TermOut(BaseModel):
    claims: list[Claim] = Field(default_factory=list)
    related: list[Related] = Field(default_factory=list)


class LadderOut(BaseModel):
    ranks: str = "label"
    top: str = ""
    quote: str = ""


def _story_texts(store: Store, novel_id: str, limit: int) -> list[tuple[float, str]]:
    numbers = store.chapter_numbers(novel_id)
    if len(numbers) > limit:
        step = len(numbers) / limit
        numbers = [numbers[int(i * step)] for i in range(limit)]
    out = []
    for n in numbers:
        ch = store.get_chapter(novel_id, n)
        if ch is not None:
            out.append((n, ch.story_text))
    return out


def _ngram_df(texts: Sequence[str], max_n: int = 3) -> Counter[str]:
    """Number of documents each 1-3 word sequence occurs in."""
    df: Counter[str] = Counter()
    for text in texts:
        words = _WORD.findall(text.lower())
        seen: set[str] = set()
        for n in range(1, max_n + 1):
            seen.update(" ".join(words[i:i + n]) for i in range(len(words) - n + 1))
        df.update(seen)
    return df


def contrast_df(other_dbs: Sequence[str], per_novel: int = 40) -> tuple[Counter[str], int]:
    """Document frequencies over chapters of other novels: what is ordinary English prose rather than this book's world."""
    total = Counter[str]()
    docs = 0
    for path in other_dbs:
        with Store(path) as other:
            for nov in other.list_novels():
                texts = [t for _n, t in _story_texts(other, nov["id"], per_novel)]
                total.update(_ngram_df(texts))
                docs += len(texts)
    return total, docs


def candidates(
    store: Store, novel_id: str, other_dbs: Sequence[str] = (), *, max_chapters: int = 150, top: int = 150,
) -> list[dict[str, Any]]:
    """Recurring noun phrases ranked by spread across chapters times rarity elsewhere."""
    import spacy

    nlp = spacy.load("en_core_web_sm", disable=["ner", "lemmatizer"])
    nlp.max_length = 3_000_000
    texts = _story_texts(store, novel_id, max_chapters)
    # Person names are excluded by their words, learned from the book's own resolved people (no list).
    name_words = {w for e in store.all_selves(novel_id) if e.kind.is_person for w in _WORD.findall(e.canonical_label.lower())}
    chapters_of: dict[str, set[float]] = defaultdict(set)
    counts: Counter[str] = Counter()
    for (number, _text), doc in zip(texts, nlp.pipe([t for _n, t in texts], batch_size=4), strict=True):
        for chunk in doc.noun_chunks:
            toks = [t for t in chunk if t.pos_ in ("NOUN", "PROPN", "ADJ") and t.is_alpha and not t.is_stop]
            if not toks or toks[-1].pos_ not in ("NOUN", "PROPN") or len(toks) > 3:
                continue
            phrase = " ".join(t.text.lower() for t in toks)
            if all(w in name_words for w in phrase.split()) or len(phrase) < 3:
                continue
            counts[phrase] += 1
            chapters_of[phrase].add(number)
    # "gu masters" and "gu master" are one term: fold a plural into its singular when both occur (RI top-80 held both).
    for phrase in [p for p in counts if p.endswith("s") and p[:-1] in counts]:
        counts[phrase[:-1]] += counts.pop(phrase)
        chapters_of[phrase[:-1]] |= chapters_of.pop(phrase)
    other_df, other_docs = contrast_df(other_dbs) if other_dbs else (Counter(), 0)
    n_docs = max(len(texts), 1)
    floor = max(5, int(0.03 * n_docs))
    scored = []
    for phrase, n in counts.items():
        spread = len(chapters_of[phrase])
        if spread < floor:
            continue
        elsewhere = other_df.get(phrase, 0) / other_docs if other_docs else 0.0
        score = (spread / n_docs) / (elsewhere + 0.03) * math.log1p(n)
        scored.append({"term": phrase, "count": n, "chapters": spread, "elsewhere": round(elsewhere, 3), "score": score})
    scored.sort(key=lambda r: -r["score"])
    return scored[:top]


def contexts_for(store: Store, novel_id: str, term: str, k: int = 12) -> list[dict[str, Any]]:
    """Up to `k` sentences using the term, one per chosen chapter, evenly spread over the chapters that use it."""
    rx = re.compile(r"\b" + re.escape(term) + r"s?\b", re.IGNORECASE)
    hits: list[tuple[float, str]] = []
    for n in store.chapter_numbers(novel_id):
        ch = store.get_chapter(novel_id, n)
        if ch is None or not rx.search(ch.story_text):
            continue
        for block in ch.blocks:
            m = rx.search(block.text)
            if m:
                sent = next((s for s in _SENT.split(block.text) if rx.search(s)), block.text)
                hits.append((n, sent.strip()[:300]))
                break
    if len(hits) > k:
        step = len(hits) / k
        hits = [hits[int(i * step)] for i in range(k)]
    return [{"chapter": n, "text": t} for n, t in hits]


def ladders(store: Store, novel_id: str, *, max_chapters: int = 400) -> list[dict[str, Any]]:
    """Ordered rank systems the text itself counts out ("rank three", "Sequence 9", "B grade"), with where each rung
    first appears.

    Found by shape, not by a list of rank words, because the word is the novel's own. A noun is a ladder when a real
    share of all its uses carry a rung: "with two" and "zone 5" are numbers beside a word, "rank two" is what the word is
    for. The text does not say which end is the top, so the rungs are ordered but no direction is claimed.
    """
    import spacy

    nlp = spacy.load("en_core_web_sm", disable=["ner", "lemmatizer", "parser"])
    texts = _story_texts(store, novel_id, max_chapters)
    uses: Counter[str] = Counter()
    seen: dict[tuple[str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
    spread: dict[tuple[str, str], set[float]] = defaultdict(set)
    for number, text in texts:
        uses.update(_WORD.findall(text.lower()))
        for kind, rx in (("number", _RUNG), ("letter", _LETTER_RUNG)):
            for m in rx.finditer(text):
                head, value = (m[1], m[2]) if kind == "number" else (m[2], m[1])
                key = (head.lower(), kind)
                if key[0].endswith("s") and (key[0][:-1], kind) in seen:
                    key = (key[0][:-1], kind)
                value = value.lower() if kind == "number" else value
                value = str(_NUMBERS.index(value)) if value in _NUMBERS else value
                start = max(text.rfind(c, 0, m.start()) for c in ".!?\n") + 1
                sentence = _SENT.split(text[start:m.end() + 200].strip())[0][:300]
                rung = seen[key].setdefault(value, {"value": value, "count": 0, "first_chapter": number, "quote": sentence})
                rung["count"] += 1
                spread[key].add(number)
    out = []
    for (head, kind), rungs in seen.items():
        total = sum(r["count"] for r in rungs.values())
        if len(rungs) < 3 or len(spread[head, kind]) < 3 or total < 0.12 * uses[head] or nlp.vocab[head].is_stop:
            continue
        tags = [t.pos_ for d in nlp.pipe(r["quote"] for r in rungs.values()) for t in d if t.lower_ == head]
        if sum(t in ("NOUN", "PROPN") for t in tags) * 2 <= len(tags):
            continue
        order = sorted(rungs.values(), key=lambda r: int(r["value"]) if kind == "number" else "SABCDEF".index(r["value"]))
        out.append({"head": head, "kind": kind, "count": total, "chapters": len(spread[head, kind]), "rungs": order})
    return sorted(out, key=lambda r: -r["chapters"])


def _describe_ladder(client: Any, novel_id: str, ladder: dict[str, Any]) -> dict[str, Any]:
    """What a counted series ranks. Shape alone also finds money ("three soli") and doors ("exit 4")."""
    first, last = ladder["rungs"][0]["value"], ladder["rungs"][-1]["value"]
    lines = "\n".join(f'- {r["value"]}: {r["quote"]}' for r in ladder["rungs"])
    prompt = (
        f'A novel counts out a series with the word "{ladder["head"]}". One example per step:\n{lines}\n\n'
        'ranks: what the series orders, one of "power" (how strong a person, creature or ability is), "talent", "item", '
        '"office", "place", "money", "label" (only a number, nothing is better or worse).\n'
        f'top: which end is the strongest or best, "{first}" or "{last}", only if a sentence above shows it, else empty. '
        "quote: the words that show it, copied exactly, else empty.\nAnswer with JSON only."
    )
    out = client.complete(Task.READER, prompt, LadderOut, novel_id=novel_id, max_tokens=300).value
    # Which end is the top differs between novels (rank 9 is high in one, Sequence 9 is low in another), so a guess is dropped.
    proven = out.top in (first, last) and any(quote_in(out.quote, r["quote"]) for r in ladder["rungs"])
    return {**ladder, "ranks": out.ranks, "top": out.top if proven else "", "quote": out.quote if proven else ""}


def _keep_prompt(batch: list[dict[str, Any]], ctx: dict[str, str]) -> str:
    lines = "\n".join(f'- "{r["term"]}" ({r["chapters"]} chapters). Example: {ctx.get(r["term"], "")}' for r in batch)
    return (
        "These phrases recur in one novel. Keep only the ones that are terms of its fictional world a reader must learn: "
        "titles, ranks, roles, institutions, factions, practices or customs, power-system or cultivation terms, special "
        "substances or beings. Drop ordinary words (body parts, times, generic objects, abstract nouns) and personal names.\n"
        f"{lines}\n\n"
        'Answer {"terms": [{"term": "<phrase exactly as listed>", "category": "title|role|institution|practice|system|item|being"}]}.'
    )


def _term_prompt(term: str, ctx: list[dict[str, Any]]) -> str:
    lines = "\n".join(f'[ch{c["chapter"]:g}] {c["text"]}' for c in ctx)
    return (
        f'Write a glossary entry for "{term}" in this novel, from these usage sentences:\n{lines}\n\n'
        f"Each claim has field (one of {', '.join(FIELDS)}), text (one short sentence), source and quote. "
        "source is \"text\" when the sentences above show it (then quote is copied EXACTLY from one sentence, at most 10 words) "
        "and \"general_knowledge\" when it is only your prior knowledge of such terms (then quote is empty). "
        "Include: definition; holder_age (typical age of people who hold or are called this, if implied); "
        "holder_appearance and holder_dress (only if implied); manifestation (what a reader would SEE when it is used or "
        "present: light, shape, colour, effect on things); cost (what using or gaining it takes); relation claims naming "
        "related terms. "
        'related lists other terms: {"term": ..., "relation": "above|below|part_of|opposes|requires|..."}.\n'
        "Do not state as text what the sentences do not show."
    )


def build_glossary(
    store: Store, client: Any, novel_id: str, other_dbs: Sequence[str] = (), *, keep: int = 40, say: Any = print,
) -> dict[str, Any]:
    cands = candidates(store, novel_id, other_dbs)
    say(f"glossary: {len(cands)} candidates")
    first: dict[str, str] = {}
    for r in cands:
        ctx = contexts_for(store, novel_id, r["term"], 1)
        first[r["term"]] = ctx[0]["text"][:160] if ctx else ""
    kept: dict[str, str] = {}
    for i in range(0, len(cands), 20):
        out = client.complete(Task.READER, _keep_prompt(cands[i:i + 20], first), KeepOut, novel_id=novel_id, max_tokens=900).value
        listed = {r["term"] for r in cands[i:i + 20]}
        for item in out.terms:
            if item.term.lower().strip() in listed:
                kept[item.term.lower().strip()] = item.category
    stats = {r["term"]: r for r in cands}
    terms = []
    for term in sorted(kept, key=lambda t: -stats[t]["chapters"])[:keep]:
        ctx = contexts_for(store, novel_id, term, 12)
        out = client.complete(Task.READER, _term_prompt(term, ctx), TermOut, novel_id=novel_id, max_tokens=1200).value
        claims, demoted = [], 0
        for c in out.claims:
            src = "text" if c.source == "text" else "general_knowledge"
            shown = next((x["chapter"] for x in ctx if quote_in(c.quote, x["text"])), None) if src == "text" else None
            if src == "text" and shown is None:
                src, demoted = "general_knowledge", demoted + 1  # a text claim whose quote is not in the sentences is a prior
            field = c.field if c.field in FIELDS else "other"
            claims.append({"field": field, "text": c.text.strip(), "source": src, "quote": c.quote.strip() if src == "text" else "",
                           # Without the chapter a chapter-1 panel could use what chapter 150 reveals.
                           "chapter": shown})
        terms.append({
            "term": term, "category": kept[term], "count": stats[term]["count"], "chapters": stats[term]["chapters"],
            "contexts": ctx, "claims": claims, "related": [r.model_dump() for r in out.related], "demoted_claims": demoted,
        })
        say(f"glossary: {term} ({len(claims)} claims)")
    payload = {"novel_id": novel_id, "model": model_id_of(client), "candidates": len(cands), "terms": terms,
               "ladders": [_describe_ladder(client, novel_id, r) for r in ladders(store, novel_id)]}
    put_artifact(store, artifact_id("glossary", novel_id), payload)
    return payload


def load_glossary(store: Store, novel_id: str) -> dict[str, Any] | None:
    return get_artifact(store, artifact_id("glossary", novel_id))


def entry(store: Store, novel_id: str, term: str) -> dict[str, Any] | None:
    g = load_glossary(store, novel_id)
    return next((t for t in (g or {}).get("terms", []) if norm(t["term"]) == norm(term)), None)


def disclosed_ladders(
    glossary: dict[str, Any] | None, *, chapter: float, block: int | None = None,
) -> list[dict[str, Any]]:
    """Rank ladders filtered to rungs disclosed up to (chapter, block), omitting label-only series."""
    if not glossary:
        return []
    out: list[dict[str, Any]] = []
    for ladder in glossary.get("ladders") or ():
        if ladder.get("ranks", "") == "label":
            continue
        rungs = []
        for rung in ladder.get("rungs") or ():
            first_ch = rung.get("first_chapter")
            if first_ch is None or first_ch > chapter:
                continue
            first_blk = rung.get("first_block")
            if first_ch == chapter and block is not None and first_blk is not None and first_blk > block:
                continue
            rungs.append(rung)
        if not rungs:
            continue
        top = str(ladder.get("top") or "")
        # Never expose the top rung label before that rung itself has been disclosed.
        if top and all(str(r.get("value")) != top for r in rungs):
            top = ""
        out.append({**ladder, "rungs": rungs, "top": top})
    return out


def format_rank_context(
    glossary: dict[str, Any] | None, *, chapter: float, block: int | None = None,
) -> str:
    """Compact prompt line listing only rank ladder terms disclosed by (chapter, block)."""
    parts = []
    for ladder in disclosed_ladders(glossary, chapter=chapter, block=block):
        head = str(ladder.get("head") or "").strip()
        if not head:
            continue
        terms = ", ".join(f"{head} {r['value']}" for r in ladder["rungs"])
        kind = f" ({ladder['ranks']})" if ladder.get("ranks") else ""
        top = f", top {head} {ladder['top']}" if ladder.get("top") else ""
        parts.append(f"{head}{kind}: {terms}{top}")
    return "; ".join(parts)
