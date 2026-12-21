"""Local caption pass: short manga captions for NARRATION letters, with a deterministic grounding check.

Why: the RI ch1 adaptation pasted every source sentence verbatim into captions (about half of each page was text; a
2026-12-12 blind analysis attributed 21% of defects to verbatim text dumps). `Letter.text` must stay the exact source
evidence (source_validation, survival and the scorecard match it verbatim), so the shortened words go in
`Letter.display_text`, and narration the art already shows goes in `display_omit`.

A small local model asked to shorten text also invents: a name, a number, a relation. So the model never gets the last
word. Every returned caption is checked against the sentence it replaces, and anything that fails falls back to the
exact text (the pre-pass behaviour), recorded with its reason in the receipts.
"""

from __future__ import annotations

import re
from typing import Literal

from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.storyboard.schema import Letter, LetterKind, Panel, Storyboard
from pydantic import BaseModel, Field

MAX_CAPTION_WORDS = 12
#: Panels per call. Bounded so the prompt and the answer both fit the 8 GB card's context.
BATCH_PANELS = 8


class CaptionItem(BaseModel):
    panel_id: str
    letter_index: int
    action: Literal["caption", "omit"]
    display_text: str = ""


class CaptionAnswers(BaseModel):
    items: list[CaptionItem] = Field(default_factory=list)


_SYSTEM = (
    "You letter a manga adaptation. For each NARRATION line, either write a short caption or omit it. "
    f"A caption is at most {MAX_CAPTION_WORDS} words, in present tense, keeps every name exactly as written, and adds "
    "no fact, number, name or relation that is not in the line. Use action \"omit\" only when the panel's visual "
    "already shows what the line says. Never omit a line that carries a plot fact, a name, a number or interior "
    "thought; caption it instead. Answer with JSON only."
)

_WORD_NUMBERS = {
    **{w: i for i, w in enumerate(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"])},
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
    "hundred": 100, "thousand": 1000, "million": 10**6,
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
    "ninth": 9, "tenth": 10,
}
_NUM_RE = re.compile(r"\b(\d[\d,]*(?:\.\d+)?|" + "|".join(_WORD_NUMBERS) + r")\b", re.I)
_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’\-]*")
#: Capitalised words that are only capitalised because a sentence starts with them; they are not names.
_FUNCTION_WORDS = frozenset(
    ["a", "an", "the", "he", "she", "it", "they", "we", "you", "i", "his", "her", "its", "their", "our", "your", "this", "that", "these", "those", "there", "here", "then", "now", "when", "while", "as", "if", "but", "and", "or", "so", "yet", "no", "not", "nor", "of", "in", "on", "at", "to", "for", "from", "with", "by", "after", "before", "once", "suddenly", "slowly"]
)


def _number_values(text: str) -> set[float]:
    out: set[float] = set()
    for m in _NUM_RE.finditer(text):
        tok = m.group(1).lower()
        out.add(float(_WORD_NUMBERS[tok]) if tok in _WORD_NUMBERS else float(tok.replace(",", "")))
    return out


def _name_sequences(text: str) -> list[list[str]]:
    """Runs of consecutive capitalised words, minus a sentence-initial function word ('The', 'He')."""
    words = _WORD_RE.findall(text)
    # A sentence start is the first word, or the word after . ! ? or a quote opening.
    starts = {0}
    for m in re.finditer(r"[.!?][\"'”’)]*\s+([A-Za-z0-9])", text):
        starts.add(len(_WORD_RE.findall(text[: m.start(1)])))
    seqs: list[list[str]] = []
    cur: list[str] = []
    for i, w in enumerate(words):
        if w[0].isupper() and not (i in starts and w.lower() in _FUNCTION_WORDS):
            cur.append(w)
        else:
            if cur:
                seqs.append(cur)
            cur = []
    if cur:
        seqs.append(cur)
    return seqs


def _vocab(text: str, known_names: set[str]) -> set[str]:
    words = {_name_word(w) for w in _WORD_RE.findall(text)}
    for n in known_names:
        words.update(_name_word(w) for w in _WORD_RE.findall(n))
    return words


def _name_word(word: str) -> str:
    # The 2026-12-21 caption pass rejected a known name when the caption made it possessive.
    return re.sub(r"['’](?:s)?$", "", word.lower())


def grounding_failure(display_text: str, source_text: str, known_names: set[str]) -> str:
    """'' when the caption invents nothing; otherwise the reason it fails."""
    n_words = len(display_text.split())
    if not display_text.strip():
        return "empty_caption"
    if n_words > MAX_CAPTION_WORDS:
        return f"too_long:{n_words}_words"
    return _fact_failure(display_text, source_text, known_names)


def _fact_failure(display_text: str, source_text: str, known_names: set[str]) -> str:
    vocab = _vocab(source_text, known_names)
    for seq in _name_sequences(display_text):
        if any(_name_word(w) not in vocab for w in seq):
            return f"invented_name:{' '.join(seq)}"
    extra = _number_values(display_text) - _number_values(source_text)
    if extra:
        return f"invented_number:{sorted(extra)[0]:g}"
    return ""


def _has_name(text: str, known_names: set[str]) -> bool:
    for n in known_names:
        if n and re.search(rf"\b{re.escape(n)}\b", text, re.I):
            return True
        # A single name word ('Lin') still names the person; matched case-sensitively so 'han' the verb is not one.
        for w in _WORD_RE.findall(n):
            if len(w) >= 3 and w[0].isupper() and re.search(rf"\b{re.escape(w)}\b", text):
                return True
    return False


def omit_failure(text: str, known_names: set[str]) -> str:
    """'' when the narration may be dropped from the page; omission would silently delete a name or a number."""
    if _has_name(text, known_names):
        return "omit_refused:name"
    if _NUM_RE.search(text):
        return "omit_refused:number"
    return ""


def _prompt(panels: list[Panel]) -> str:
    blocks = []
    for p in panels:
        cast = ", ".join(m.name for m in p.cast) or "(none)"
        lines = "\n".join(
            f"  [{i}] {let.text}" for i, let in enumerate(p.letters) if let.kind == LetterKind.NARRATION
        )
        blocks.append(f"panel_id: {p.panel_id}\nvisual: {p.visual or '(none)'}\ncast: {cast}\nnarration:\n{lines}")
    return (
        "Panels and their narration lines. Answer one item per line: "
        '{"items":[{"panel_id":"...","letter_index":0,"action":"caption","display_text":"..."}]}\n'
        "For action omit, leave display_text empty.\n\n" + "\n\n".join(blocks)
    )


def _batches(panels: list[Panel]) -> list[list[Panel]]:
    out: list[list[Panel]] = []
    for p in panels:
        if not any(let.kind == LetterKind.NARRATION for let in p.letters):
            continue
        # Consecutive in board order: a narration-free panel between two narrated ones does not split a batch.
        if out and out[-1][0].segment_id == p.segment_id and len(out[-1]) < BATCH_PANELS:
            out[-1].append(p)
        else:
            out.append([p])
    return out


def write_captions(board: Storyboard, llm, *, known_names: set[str]) -> tuple[Storyboard, list[dict]]:
    """Return a new board whose narration letters carry `display_text` / `display_omit`, and per-letter receipts.

    `llm` is a `ModelClient` (anything with `.complete(task, prompt, schema, system=, novel_id=, chapter=)`).
    Non-narration letters are never touched: dropping or rewording speech and thought would silently change what a
    character says.
    """
    new = board.model_copy(deep=True)
    by_id = {p.panel_id: p for p in new.panels}
    receipts: list[dict] = []
    for batch in _batches(new.panels):
        answers: dict[tuple[str, int], CaptionItem] = {}
        error = ""
        try:
            res = llm.complete(
                Task.CAPTION, _prompt(batch), CaptionAnswers, system=_SYSTEM, novel_id=board.novel_id,
                chapter=board.chapter,
            )
            answers = {(it.panel_id, it.letter_index): it for it in res.value.items}
        except LLMError as exc:
            error = f"llm_error:{type(exc).__name__}"
        # The 2026-12-21 RI pass lost 29 of 34 captions to length; retry only when no other check fails.
        repairs = []
        for p in batch:
            for i, letter in enumerate(p.letters):
                item = answers.get((p.panel_id, i))
                if (letter.kind == LetterKind.NARRATION and item is not None and item.action == "caption"
                        and grounding_failure(item.display_text, letter.text, known_names).startswith("too_long:")
                        and not _fact_failure(item.display_text, letter.text, known_names)):
                    repairs.append((p.panel_id, i, letter, item))
        repaired_answers: dict[tuple[str, int], CaptionItem] = {}
        if repairs:
            prompt = (
                f"Shorten each previous caption to at most {MAX_CAPTION_WORDS} words, preserving the same content "
                "and adding no facts. Return caption actions only, one item per line, as JSON: "
                '{"items":[{"panel_id":"...","letter_index":0,"action":"caption","display_text":"..."}]}\n\n'
                + "\n\n".join(
                    f"panel_id: {pid}\nletter_index: {i}\nsource line: {letter.text}\n"
                    f"previous caption ({len(item.display_text.split())} words): {item.display_text}"
                    for pid, i, letter, item in repairs
                )
            )
            try:
                res = llm.complete(Task.CAPTION, prompt, CaptionAnswers, system=_SYSTEM,
                                   novel_id=board.novel_id, chapter=board.chapter)
                repaired_answers = {(it.panel_id, it.letter_index): it for it in res.value.items}
            except LLMError:
                pass
        repair_keys = {(pid, i) for pid, i, _, _ in repairs}
        for p in batch:
            for i, letter in enumerate(p.letters):
                if letter.kind != LetterKind.NARRATION:
                    continue
                key = (p.panel_id, i)
                item = answers.get(key)
                repaired = repaired_answers.get(key)
                if key in repair_keys and repaired is not None and repaired.action == "caption":
                    first_display_text = item.display_text
                    item = repaired
                else:
                    first_display_text = None
                receipt = _decide(by_id[p.panel_id], i, letter, item, error, known_names)
                if key in repair_keys:
                    receipt["repaired"] = True
                if first_display_text is not None:
                    receipt["first_display_text"] = first_display_text
                receipts.append(receipt)
    return new, receipts


def _decide(panel: Panel, i: int, letter: Letter, item: CaptionItem | None, error: str, known_names: set[str]) -> dict:
    before = len(letter.text.split())
    reason = error or ("no_answer" if item is None else "")
    action = "kept_exact"
    after = before
    if item is not None and not error:
        if item.action == "caption":
            reason = grounding_failure(item.display_text, letter.text, known_names)
            if not reason:
                action, after = "caption", len(item.display_text.split())
                letter.display_text = item.display_text.strip()
        else:
            reason = omit_failure(letter.text, known_names)
            if not reason:
                action, after = "omit", 0
                letter.display_omit = True
    return {
        "panel_id": panel.panel_id, "letter_index": i, "action": action, "reason": reason,
        "words_before": before, "words_after": after,
        "source_text": letter.text,
        "display_text": None if letter.display_omit else (letter.display_text or letter.text),
    }
