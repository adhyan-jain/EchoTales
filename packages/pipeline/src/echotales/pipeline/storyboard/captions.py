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

MAX_CAPTION_WORDS = 16
#: Panels per call. Bounded so the prompt and the answer both fit the 8 GB card's context.
BATCH_PANELS = 8


class CaptionItem(BaseModel):
    panel_id: str
    letter_index: int
    action: Literal["caption", "omit"]
    display_text: str = ""


class CaptionAnswers(BaseModel):
    items: list[CaptionItem] = Field(default_factory=list)


# A run asked for "a short caption in present tense" and got notes on the picture ("X in torn robes, disheveled hair,
# bloodied body") under a picture that showed just that. A caption is the narrator speaking, in the book's words.
_SYSTEM = (
    "You letter a manga adaptation of a novel. A caption box is the novel's narrator speaking to the reader. For each "
    "NARRATION line, either cut it down to a caption or omit it.\n"
    f"A caption is one or two whole sentences, at most {MAX_CAPTION_WORDS} words in all. Build it from the line's own "
    "words and keep its tense and its force; leave out the lesser details. Who somebody is or used to be, where they come "
    "from and why something happens are never lesser details. Never write a list of features or a note "
    "about the picture, and add no fact, number, name or relation that is not in the line. Keep the line's \"the\" and "
    "\"a\", and a line told in the past stays in the past.\n"
    "Line: The old ferryman had waited on that bank since noon, his coat soaked through, and still nobody had come to "
    "tell him that the war was over.\n"
    "Good: Still nobody had come to tell him that the war was over.\n"
    "Bad: Old ferryman on bank, coat soaked, waiting.\n"
    "Use action \"omit\" when the line only tells what the visual already shows: how somebody looks, stands, moves or "
    "what they wear. Never omit a plot fact, a number, a passage of time or what somebody thinks; caption it. "
    "Answer with JSON only."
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


#: Small words a whole sentence needs; "were still" had thrown a good caption away.
_COMMON = _FUNCTION_WORDS | {"were", "have", "been", "still", "already", "even", "despite", "only", "just", "into",
                             "them", "him", "who", "what", "every", "again", "until", "without", "remained", "became"}
_SMALL = re.compile(r"\b(?:the|an?|his|her|its|their|my|your|our|this|that|these|those|was|were|is|are|had|has|have|did|"
                    r"would|could|he|she|it|they|there|no|every|everyone|nobody)\b", re.I)


_DETERMINERS = frozenset(
    ["a", "an", "the", "his", "her", "its", "their", "my", "your", "our", "this", "that", "these", "those", "one", "no",
     "some", "any", "every", "another", "each", "such", "half", "what"]
)
#: "the last to leave" and "a few" read well without their article.
_ARTICLE_OPTIONAL = frozenset(
    ["few", "lot", "little", "couple", "most", "same", "very", "first", "last", "next", "rest", "other", "only"]
)


def _dropped_article(display_text: str, source_text: str) -> bool:
    """True when a singular thing the line calls "a X" or "the X" stands bare in the caption.

    Why: `note_form` passes any one small word and skips captions under seven words, so "Guards all take long step back"
    and "Sun sets on far side of hill" reached the page.
    """
    words = _WORD_RE.findall(source_text)
    with_article, bare = set(), set()
    for i, w in enumerate(words):
        article = words[i - 1].lower() if i else ""
        # "the young hunters": the article goes with the plural head, so the describing word may stand bare too.
        plural_head = (article == "the" and _name_word(w) == w.lower() and i + 1 < len(words)
                       and words[i + 1].lower().endswith("s"))
        (with_article if article in {"a", "an", "the"} and not plural_head else bare).add(_name_word(w))
    # Names (capitalised after the article) and plurals are good English without one.
    named = {_name_word(w) for i, w in enumerate(words) if i and w[0].isupper()}
    needs = {w for w in with_article - bare - named - _ARTICLE_OPTIONAL if not w.endswith("s") and not w[0].isdigit()}
    said = _WORD_RE.findall(display_text)
    return any(
        _name_word(w) in needs
        and not any(x.lower() in _DETERMINERS or x.lower().endswith(("'s", "’s")) for x in said[max(0, i - 2): i])
        for i, w in enumerate(said)
    )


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
    if failure := _fact_failure(display_text, source_text, known_names):
        return failure
    # Captions reuse the narrator's words, while staging can describe grounded gestures in its own words.
    if len(added := _added_words(display_text, source_text, known_names)) > 1:  # one is a paraphrase
        return f"added_words:{' '.join(added)}"
    if n_words >= 7 and _SMALL.search(source_text) and not _SMALL.search(display_text):
        return "note_form"  # "Group of guards suddenly alerted, all took big step back" is a telegram, not a narrator
    if _dropped_article(display_text, source_text):
        return "dropped_article"
    return ""


def _added_words(display_text: str, source_text: str, known_names: set[str]) -> list[str]:
    """Longer words that no word of the line resembles; the visual's "blades of pale blue light" once got in this way."""
    def stem(word):
        return _name_word(word)[:4]
    said = {stem(w) for w in _WORD_RE.findall(source_text)} | {stem(w) for n in known_names for w in _WORD_RE.findall(n)}
    return [w for w in _WORD_RE.findall(display_text)
            if len(w) > 3 and stem(w) not in said and w.lower() not in _COMMON and not _NUM_RE.fullmatch(w)]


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
        # The 2026-12-21 RI pass lost 29 of 34 captions to length; a name or number that was made up is not asked again.
        repairs = []
        for p in batch:
            for i, letter in enumerate(p.letters):
                item = answers.get((p.panel_id, i))
                if (letter.kind == LetterKind.NARRATION and item is not None and item.action == "caption"
                        and grounding_failure(item.display_text, letter.text, known_names).startswith(
                            ("too_long:", "note_form", "dropped_article", "added_words:"))):
                    repairs.append((p.panel_id, i, letter, item))
        repaired_answers: dict[tuple[str, int], CaptionItem] = {}
        if repairs:
            prompt = (
                f"Write each previous caption again: whole sentences with their small words (the, a, was), at most "
                f"{MAX_CAPTION_WORDS} words, only words of the source line, and no added facts. Return caption actions only, one item per line, as JSON: "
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
            # Asked twice and still clipped: true and short beats the whole paragraph pasted over the picture.
            # Not when articles are gone too: that reads broken, and the exact words are split into balloons anyway.
            if not reason or (reason == "note_form" and before > MAX_CAPTION_WORDS
                              and not _dropped_article(item.display_text, letter.text)):
                action, after = "caption", len(item.display_text.split())
                letter.display_text = item.display_text.strip()
        else:
            # A person the picture shows is not lost with the line that says how they turn or stand.
            shown = {w.lower() for m in panel.cast for w in _WORD_RE.findall(m.name)}
            reason = omit_failure(letter.text, {n for n in known_names
                                                if not {w.lower() for w in _WORD_RE.findall(n)} <= shown})
            if not reason:
                action, after = "omit", 0
                letter.display_omit = True
    return {
        "panel_id": panel.panel_id, "letter_index": i, "action": action, "reason": reason,
        "words_before": before, "words_after": after,
        "source_text": letter.text,
        "display_text": None if letter.display_omit else (letter.display_text or letter.text),
    }
