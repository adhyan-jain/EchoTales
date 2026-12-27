"""World cards: what a person, group, place, item or rank looks like and where it belongs, each fact with its quote.

Replaces the per-character dossier pass. On a 199-chapter novel that pass stored one fact from chapters 2-54, kept
passing smiles as conditions, and gave one clan head two offices. It asked about one character at a time from sampled
passages, so whatever was not sampled was never read. This pass reads every block once and asks only for facts a
picture needs. A fact without a verbatim quote in the block it cites is dropped.

A quote being there does not make the fact right: about 30 of 100 card facts read by hand were figures of speech,
someone else's, denied or momentary. A second pass asks the same model to judge each fact against its passage.
"""

from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from difflib import get_close_matches
from hashlib import sha256
from pathlib import Path
from typing import Literal

from echotales.core.enums import OBSERVER_READER, TargetKind
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition
from echotales.core.store import Store
from echotales.pipeline.knowledge.common import KB_TIER
from echotales.pipeline.llm.base import LLMError, LLMProvider, LLMRequest
from echotales.pipeline.persona.split import bodies_of
from echotales.pipeline.persona.traits import _FEMALE_PRONOUNS, _MALE_PRONOUNS, _PRONOUN_MIN
from echotales.pipeline.reader.facts_pass import (
    _BUILD,
    _COLOUR,
    _FACIAL_HAIR,
    _GARMENT,
    _HAIR_WORDS,
)
from pydantic import BaseModel, Field

#: Characters of chapter text per call. At 4500 the 8B reader repeated one fact until the token cap, and the cut-off
#: reply lost the whole window (3 of 6 windows in the first trial).
WINDOW_CHARS = 2200
MAX_FACTS = 24
#: Sampling that breaks the repeat loop: greedy decoding of a list of similar objects has no reason to stop.
#: Without use_mmap=False the model file also stays mapped in system RAM (8 GB resident on a 16 GB laptop).
SAMPLING = {"repeat_penalty": 1.15, "repeat_last_n": 512, "use_mmap": False}

Kind = Literal["person", "group", "place", "item", "creature", "rank"]
Aspect = Literal[
    "gender", "age", "build", "hair", "eyes", "skin", "face", "clothing", "mark",
    "rank", "office", "member_of", "kin", "appearance", "effect", "layout", "light",
]

SYSTEM = (
    "You read a novel for an illustrator. You list facts the text states about how people, groups, places, items, "
    "creatures and power ranks look, and which group, office or rank a person holds. You never guess."
)

PROMPT = """Text blocks from chapter {chapter}, each with its number:

{text}

List every fact stated in these blocks that an illustrator needs.
subject: the name used in the text. If a block says "he" or "she", give the name of the person meant. For an unnamed \
person use the title and its group in the words of the text.
kind: person, group, place, item, creature or rank.
aspect:
- person: gender, age, build, hair, eyes, skin, face, clothing, mark (scar, wound, blood), rank (power level), \
office (title held in a group), member_of (group), kin (relation to another named person)
- group: clothing, member_of
- place: appearance, layout, light, member_of (the group that owns it)
- item or creature: appearance, effect
- rank: appearance (what shows this level), effect
value: a few plain words taken from the quote.
lasting: true if it stays true after this scene; false for wounds, torn clothes, light or anything only true now.
block: the number of the block.
quote: the exact words of that block that state the fact, at most 20 words.

Leave out feelings, passing expressions, movements, comparisons, plans, and anything only possible or imagined.
Most blocks state no such fact: skip them. State each fact once. If there is nothing, return an empty list."""


#: What each kind of card can hold. The reader filled every aspect for every kind (a person got an "effect").
ASPECTS = {
    "person": {"gender", "age", "build", "hair", "eyes", "skin", "face", "clothing", "mark", "rank", "office",
               "member_of", "kin"},
    "group": {"clothing", "member_of", "rank"},
    "place": {"appearance", "layout", "light", "member_of"},
    "item": {"appearance", "effect", "rank"},
    "creature": {"appearance", "effect", "rank"},
    "rank": {"appearance", "effect"},
}


class CardFact(BaseModel):
    # The quote comes first so the model copies the evidence before it names the fact.
    block: int
    quote: str = Field(min_length=3)
    subject: str = Field(min_length=1)
    kind: Kind
    aspect: Aspect
    value: str = Field(min_length=1)
    lasting: bool


class CardFacts(BaseModel):
    facts: list[CardFact] = Field(max_length=MAX_FACTS)


def windows(blocks: dict[int, str], limit: int = WINDOW_CHARS) -> Iterator[dict[int, str]]:
    """Whole blocks in reading order, `limit` characters at a time."""
    out: dict[int, str] = {}
    size = 0
    for index, text in sorted(blocks.items()):
        if out and size + len(text) > limit:
            yield out
            out, size = {}, 0
        out[index] = text
        size += len(text)
    if out:
        yield out


def _plain(text: str) -> str:
    text = text.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-"}))
    return re.sub(r"\s+", " ", text).strip().strip('".,;:!?').casefold()


def grounded(fact: CardFact, blocks: dict[int, str]) -> CardFact | None:
    """The fact with its true block number, or None when no block holds the quote or the block lacks the value."""
    quote = _plain(fact.quote)
    if not quote or fact.aspect not in ASPECTS[fact.kind]:
        return None
    for index in (fact.block, *blocks):
        if index in blocks and quote in (text := _plain(blocks[index])):
            words = re.findall(r"\w{3,}", _plain(fact.value))
            # Gender is read from pronouns, so its value is never in the text. Any other value the block does not
            # contain was made up: the trial got the opposite of what the block said about a build.
            if fact.aspect != "gender" and 2 * sum(w in text for w in words) < len(words):
                return None
            return fact.model_copy(update={"block": index})
    return None


def read_chapter(client: LLMProvider, chapter: float, blocks: dict[int, str]) -> tuple[list[CardFact], dict]:
    """Grounded facts of one chapter plus counts of what was dropped, so a silent loss shows."""
    kept: dict[tuple, CardFact] = {}
    stats = {"windows": 0, "proposed": 0, "ungrounded": 0, "failed_windows": 0}
    for part in windows(blocks):
        stats["windows"] += 1
        text = "\n".join(f"[{i}] {t}" for i, t in part.items())
        try:
            reply = client.complete(
                LLMRequest(stage="world_cards", system=SYSTEM, prompt=PROMPT.format(chapter=f"{chapter:g}", text=text),
                           max_tokens=2500, extra={"options": SAMPLING}),
                CardFacts,
            )
        except LLMError:
            stats["failed_windows"] += 1
            continue
        for fact in reply.value.facts:
            stats["proposed"] += 1
            checked = grounded(fact, part)
            if checked is None:
                stats["ungrounded"] += 1
            else:
                kept.setdefault((checked.block, checked.subject, checked.aspect, _plain(checked.value)), checked)
    return list(kept.values()), stats


def chapter_source(blocks: dict[int, str]) -> str:
    """Hash the indexed, non-blank text in reading order."""
    ordered = sorted((i, text) for i, text in blocks.items() if text.strip())
    return sha256(json.dumps(ordered).encode()).hexdigest()


def _matching_rows(rows: Iterable[dict], chapters: dict[float, dict[int, str]]) -> Iterator[dict]:
    sources = {chapter: chapter_source(blocks) for chapter, blocks in chapters.items()}
    for row in rows:
        if row["chapter"] in sources and row.get("source") == sources[row["chapter"]]:
            yield row


def chapters_read(out: Path, chapters: dict[float, dict[int, str]]) -> set[float]:
    if not out.exists():
        return set()
    rows = map(json.loads, out.read_text(encoding="utf-8").splitlines())
    return {row["chapter"] for row in _matching_rows(rows, chapters)}


def read_novel(
    client: LLMProvider, chapters: Iterable[tuple[float, dict[int, str]]], out: Path, *,
    current: dict[float, dict[int, str]] | None = None,
) -> None:
    """Append facts for unread chapter text, leaving failed chapters available for retry.

    Pass `current` to check saved sources before consuming a lazily scheduled chapter iterator.
    """
    if current is None:
        current = dict(chapters)
        chapters = current.items()
    done = chapters_read(out, current)
    out.parent.mkdir(parents=True, exist_ok=True)
    for chapter, blocks in chapters:
        if chapter in done:
            continue
        blocks = {i: text for i, text in blocks.items() if text.strip()}
        source = chapter_source(blocks)
        started = time.monotonic()
        facts, stats = read_chapter(client, chapter, blocks)
        if stats["failed_windows"]:
            print(f"chapter {chapter:g}: {stats['failed_windows']} windows failed, not saved", flush=True)
            continue
        stats["seconds"] = round(time.monotonic() - started)
        row = {"chapter": chapter, "source": source, "stats": stats, "facts": [f.model_dump() for f in facts]}
        with out.open("a+b") as handle:
            if handle.tell():
                handle.seek(-1, 2)  # Preserve the last row even if it has no trailing newline.
                if handle.read(1) != b"\n":
                    handle.write(b"\n")
            handle.write((json.dumps(row, ensure_ascii=False) + "\n").encode())


_TITLES = (r"head|leader|chief|elder|master|lord|lady|king|queen|emperor|empress|prince|princess|patriarch|matriarch|"
           r"captain|commander|general|guard|servant|steward|minister|official|chairman|monitor|teacher|instructor|"
           r"priest|priestess|bishop|pope|mayor|doctor|detective|disciple|student|heir|merchant|envoy|successor")
_GROUPS = (r"clan|sect|famil|faction|branch|school|academy|tribe|guild|house|village|city|army|order\b|kingdom|"
           r"empire|gang|alliance|caravan|church|company|squad|group|court|party")
#: What a value of each aspect has to mention. The reader's quotes are real, but it files a smile under face, a deed
#: under office and "shocked" under mark, and those would be drawn as someone's lasting look. Closed lists of plain
#: English words, so nothing here belongs to one novel.
FITS = {aspect: [p if isinstance(p, re.Pattern) else re.compile(rf"\b(?:{p})", re.I) for p in patterns]
        for aspect, patterns in {
    "age": [r"\d+\b|\w+teen\b|twent|thirt|fort|fift|sixt|sevent|eight|ninet|young|youth|old\b|elder|aged|middle-aged|"
            r"child|boy|girl|adult|teen|years"],
    "build": [_BUILD, r"hunch|stoop|bony|skinn|chubby|figure|muscl|shoulder|height|slight|delicate|robust"],
    "hair": [_COLOUR, _HAIR_WORDS, _FACIAL_HAIR],
    "eyes": [_COLOUR, r"narrow|large|small|round|slant|sharp|deep-set|almond|single|double|blind|one-eyed"],
    "skin": [_COLOUR, r"white|wrinkl|smooth|rough|dark|light|sunburn|scaly|tattoo"],
    "face": [r"\w+-faced|wrinkl|pock|scar|beard|moustache|mustache|freckl|cheek|jaw|chin|nose|brow|lip|handsome|"
             r"beaut|ugly|pretty|plain|ordinary|delicate|gaunt|square|oval|round|long|chubby|feature"],
    "mark": [r"scar|wound|blood|bleed|bruis|burn|tattoo|birthmark|mole\b|missing|sever|amputat|one-armed|one-eyed|"
             r"bandag|injur|cripple|limp|torn|broken|mask|branded|stain|mud|dirt"],
    "clothing": [_GARMENT],
    "rank": [r"rank|grade|level|stage|tier|class|realm|step|layer|sequence|peak"],
    # A post being talked about as a position is not somebody in it, and, not somebody in it.
    "office": [rf"^(?!.*\bpositions?\b).*(?:{_TITLES})s?\b(?! (?:by|to|for))"],
    "member_of": [_GROUPS],
    "kin": [r"father|mother|son\b|daughter|brother|sister|grand|uncle|aunt|cousin|nephew|niece|wife|husband|twin|"
            r"parent|ancestor|descendant|relative|fianc"],
    "light": [r"light|lamp|lantern|torch|candle|sun|moon|star|dark|dim|bright|shadow|fire|glow"],
}.items()}
#: A value that starts with a deed says what someone did, not what they hold or belong to.
_DEED = re.compile(r"^(?:\w+ed|called|was|had|has|be|can|could|not|no|found|gave|made|slowly|surrounding)\b", re.I)
#: What a face does. "Lips curled up" took the place of a lead's designed face in every later picture of him.
_GESTURE = re.compile(r"\b(?:curl(?:ed|ing)|sigh|smil|grin|sneer|smirk|frown|scowl|laugh|twitch|vanish|knit(?:ted)?\b|pursed|"
                      r"trembl|rais(?:ed|ing)|furrow|clench|cover(?:ed|ing) (?:his|her|their)|expression)", re.I)
_NOBODY = re.compile(r"^(?:he|she|they|it|him|her|them|you|i|we|one|someone|everyone|unknown.*|unnamed.*|speaker|people)$")
#: Where a chapter's text ends and the translator's or author's own words begin.
_NOTES = re.compile(r"^\s*(?:(?:translator|author|editor)(?:'?s)?\s*(?:notes?|thoughts?)?\s*[:\-]|t/?l?\.?/?n\b|tl note|\(1\))",
                    re.I)


def fits(aspect: str, value: str) -> bool:
    """Whether a value is the kind of thing its aspect holds."""
    if aspect not in FITS:
        return True
    if aspect in {"office", "member_of", "kin"} and _DEED.search(value):
        return False
    if aspect == "face" and _GESTURE.search(value):
        return False
    return len(value.split()) <= 8 and any(p.search(value) for p in FITS[aspect])


def says_nothing(subject: str, aspect: str, value: str) -> bool:
    """Whether a look or a membership only repeats the subject's own name, as in a hall that looks like "this hall".

    Asking the 8B model to judge every fact again cost a call per ten facts, removed 14 of the 112 that the rules
    let through in four chapters, some of them good, and still kept these. Only the whole name counts: "clan elder"
    is a member of the clan, and "dark green houses" are dark green.
    """
    said, name = (set(re.findall(r"\w+", t.lower())) - {"this", "that", "the", "a", "an", "s"} for t in (value, subject))
    return aspect in {"appearance", "member_of"} and said == name


_FORESEEN = re.compile(r"\b(?:will|would)\b.*\bbecome\b|\b(?:eventually|one day|future)\b", re.I)


def states_office(value: str, quote: str, subject: str = "") -> bool:
    """Whether the quote itself says somebody holds the title.

    The 8B reader gave a title to one who was only foretold to get it, to whoever called out to its holder,
    and from quotes with no title in them.
    """
    value, quote = (re.sub(r"\b(?:leader|chief)(?=s?\b)", "head", " ".join(t.split()), flags=re.I) for t in (value, quote))
    if _FORESEEN.search(quote):
        return False
    words = [w for w in re.findall(r"\w+", value.lower()) if w not in {"the", "a", "an", "our", "of"}]
    titles = [w for w in words if re.fullmatch(rf"(?:{_TITLES})s?", w)]
    used = [m for w in titles for m in re.finditer(rf"\b{w.removesuffix('s')}(?:s|es)?\b", quote, re.I)]
    # What may stand between the start of an utterance and the title and still be part of it: "Salt clan head".
    lead = rf"(?:(?:(?i:{'|'.join(map(re.escape, words))}|(?:{_GROUPS})\w*)|(?!(?:The|A|An|Our)\b)[A-Z][\w'-]*) )*"

    def apposition(comma: int) -> bool:
        """Whether the narration puts the title after its holder's name: "Odo Salt, clan elder, spoke"."""
        name = _plain(subject)
        spoken = quote[:comma].count('"') % 2 or re.match(r"[^“”]*”", quote[comma:])
        return bool(name and quote[comma:comma + 1] == "," and not spoken
                    and re.search(rf"\b(?:{re.escape(name)}|{re.escape(name.split()[-1])})$", _plain(quote[:comma])))

    def address(m: re.Match) -> bool:
        before, after = quote[:m.start()], quote[m.end():]
        if re.search(rf"(?i:reporting to )(?:(?:the|a|our) )?{lead}$", before):
            return True
        opening = re.search(rf"(?:^|[“\"‘,]) ?{lead}$", before)
        return bool(opening and not apposition(opening.start())
                    and re.match(r' ?(?:[,!?…”"]|\.\.\.|’(?!\w)|(?i:sir)\b)', after))

    return any(not address(m) for m in used)


def states_membership(value: str, quote: str, subject: str) -> bool:
    """Whether the quote says this person belongs to the group.

    The 8B reader put people in a group from a quote that does not name it or only has them leaving it,
    and filed being addressed by a title holder as membership of that title.
    """
    value, quote = _plain(value), _plain(quote)
    # A suspicion that somebody works for others put the person voicing it among those others.
    if re.search(r"\b(?:suspects?|possibility|perhaps|maybe|might)\b", quote):
        return False
    if re.search(rf"\b(?:{_TITLES})s?$", value.split(" of ")[0]):  # a title is not a group
        return False
    words = [w for w in re.findall(r"\w+", value) if w not in {"the", "a", "an", "our", "my", "s"}]
    if not words or not all(re.search(rf"\b{w.removesuffix('s')}", quote) for w in words):
        return False
    someone = "|".join(map(re.escape, _plain(subject).split()))
    if not (re.search(rf"\b(?:{someone}|he|she|they|we|you|i|his|her|their|our|my|your|him|them|man|woman|boy|girl|youth|"
                      rf"(?:{_TITLES})s?)\b", quote) or re.match(r"(?:is|was|became|joined|had been|has been)\b", quote)):
        return False
    before = (r"(?<!out )\b(?:of|from|within|in|among|into|joined|joins?|is|was|our|my|your|their|his|her)"
              r" (?:[\w'-]+ ){0,4}$")
    after = rf"s?(?:'s\b|'| (?:{_TITLES}|member)s?\b)"
    return any(re.search(before, quote[:m.start()]) or re.match(after, quote[m.end():])
               for m in re.finditer(rf"\b{words[-1]}", quote))


def note_blocks(blocks: dict[int, str]) -> set[int]:
    """Blocks that are credits or footnotes: a chapter's trailing notes describe the translation, not the story."""
    order = sorted(blocks)
    out = {i for i in order[:2] if _NOTES.match(blocks[i])}
    tail = next((i for i in order[len(order) // 2:] if _NOTES.match(blocks[i])), None)
    return out | ({i for i in order if i >= tail} if tail is not None else set())


def _name(text: str) -> str:
    return re.sub(r"^(?:the|a|an) ", "", _plain(text).replace(",", ""))


class Names:
    """Which known person a subject means: how this chapter uses the words first, then the whole novel.

    The chapter comes first because a title moves: "the clan head" is one person in one village and another elsewhere.
    A wording the novel uses for several people stays unresolved instead of going to the most frequent one.
    """

    def __init__(self, store: Store, novel_id: str) -> None:
        self.labels = {row["id"]: row["canonical_label"] for row in store.conn.execute(
            "SELECT id, canonical_label FROM self_entity WHERE novel_id=? AND kind='SELF'", (novel_id,))}
        self.novel: dict[str, Counter] = defaultdict(Counter)
        self.chapter: dict[tuple[float, str], Counter] = defaultdict(Counter)
        for row in store.conn.execute(
            "SELECT chapter, text, target_id FROM mention WHERE novel_id=? AND target_id IS NOT NULL", (novel_id,)):
            if row["target_id"] in self.labels:
                self.novel[_name(row["text"])][row["target_id"]] += 1
                self.chapter[row["chapter"], _name(row["text"])][row["target_id"]] += 1
        firsts = Counter(words[:i] for words in (tuple(_name(label).split()) for label in self.labels.values())
                         for i in range(1, len(words)))
        self.families = [" ".join(words) for words, count in firsts.items() if count > 1]

    def resolve(self, subject: str, chapter: float, common: bool = False) -> str | None:
        """`common`: a wording many people answer to, which only this chapter's own use of it can pin to one."""
        name = _name(subject)
        for uses in (self.chapter.get((chapter, name)), None if common else self.novel.get(name)):
            if uses:
                target, count = uses.most_common(1)[0]
                if count >= 0.9 * uses.total():
                    return target
                return None
        # "Salt Ossa Vane" is Ossa Vane, and was a second card beside hers; a typo in the family name ("Sallt") too.
        words = name.split()
        for i in range(1, len(words) - 1):
            rest = " ".join(words[i:])
            if (rest in self.novel or (chapter, rest) in self.chapter) and get_close_matches(
                    " ".join(words[:i]), self.families, cutoff=0.85):
                return self.resolve(rest, chapter, common)
        return None


def _common(name: str, text: str) -> bool:
    """Whether a wording is a role many people have, judged by how the chapters themselves use it.

    One "young man" card pooled the looks of different strangers, and every unnamed practitioner of a craft was moved
    onto the one named person whose office was that craft.
    """
    word = _name(name).removesuffix("s")
    if re.match(r"(?:young|old|elderly|middle-aged|male|female|other|another|this|that)\b", word):
        return True
    if len(re.findall(rf"\b{re.escape(word)}s\b", text, re.I)) > 1:
        return True
    # No title or group in it and written in lower case: a description, not somebody's name.
    return (not re.search(rf"\b(?:{_TITLES}|{_GROUPS})", word)
            and len(re.findall(rf"\b{re.escape(word)}\b", text)) > len(re.findall(rf"\b{re.escape(word)}\b", text, re.I)) / 2)


#: A relation that can only point one way between two people, so a card holding both ways is wrong about one.
_RELATION = re.compile(
    r"(?:(?P<owner>.+?)'s )?(?:twin |biological )?"
    r"(?:(?P<age>older|elder|big|younger|little) (?:twin )?(?:brother|sister)|(?P<parent>father|mother)|son|daughter)"
    r"(?: of (?P<of>.+))?")


def _drop_contradictions(cards: dict[str, dict], names: Names) -> int:
    """Keep the side of an opposite pair that more blocks state, neither on a tie. Returns the facts removed."""
    dropped = 0
    for card in cards.values():
        sides: dict[tuple[str, str], dict[bool, list[tuple]]] = defaultdict(lambda: defaultdict(list))
        for (aspect, value), fact in card["facts"].items():
            found = _RELATION.fullmatch(_name(value)) if aspect == "kin" else None
            if not found:
                continue
            target = found["of"] or found["owner"] or ""
            if target:
                target = names.resolve(target, fact["evidence"][0]["chapter"]) or _name(target)
            if found["age"]:
                sides["sibling", target][found["age"] not in ("younger", "little")].append((aspect, value))
            elif target:  # someone can be a father and a son, so without the other person nothing is opposed
                sides["parent", target][bool(found["parent"])].append((aspect, value))
        # "older brother" with nobody named means the one sibling the card knows of; with two it could be either.
        named = [key for key in sides if key[0] == "sibling" and key[1]]
        if len(named) == 1 and ("sibling", "") in sides:
            for side, keys in sides.pop(("sibling", "")).items():
                sides[named[0]][side] += keys
        for pair in sides.values():
            if len(pair) < 2:
                continue
            blocks = {side: len({(e["chapter"], e["block"]) for key in keys for e in card["facts"][key]["evidence"]})
                      for side, keys in pair.items()}
            for side, keys in pair.items():
                if blocks[side] <= blocks[not side]:
                    for key in keys:
                        del card["facts"][key]
                        dropped += 1
    return dropped


def build_cards(store: Store, novel_id: str, facts_file: Path, report: Counter | None = None) -> dict[str, dict]:
    """Merge chapter facts into one card per subject. Differing values stay side by side, each with its evidence.

    `report` receives the counts of matching chapters and contradicted facts.
    """
    names = Names(store, novel_id)
    cards: dict[str, dict] = {}
    saved = [json.loads(line) for line in facts_file.read_text(encoding="utf-8").splitlines()]
    report = Counter() if report is None else report
    chapters = {}
    for number in {row["chapter"] for row in saved}:
        chapter = store.get_chapter(novel_id, number)
        if chapter is not None:
            chapters[number] = {b.index: b.text for b in chapter.blocks}
    matching = list(_matching_rows(saved, chapters))
    latest = {row["chapter"]: row for row in matching}
    report["matched_chapters"] = len(latest)
    if ignored := len(saved) - len(matching):
        print(f"Ignored {ignored} world card fact rows")
    rows = latest.values()
    text = "\n".join(text for number in latest for text in chapters[number].values())
    common: dict[str, bool] = {}
    # What the novel's things are called, to tell an item's level from its owner's.
    things = {_name(f["subject"]).split()[-1] for row in rows for f in row["facts"]
              if f["kind"] in ("item", "creature") and _name(f["subject"])}
    things = {w for w in things if not re.fullmatch(rf"(?:{_TITLES})s?", w)}
    seen_in: dict[str, set[float]] = defaultdict(set)
    for row in rows:
        notes = note_blocks(chapters[row["chapter"]])
        for fact in row["facts"]:
            subject = _name(fact["subject"])
            if subject not in common:
                common[subject] = _common(fact["subject"], text)
            person = names.resolve(fact["subject"], row["chapter"], common[subject])
            kind = "person" if person else fact["kind"]
            if (fact["block"] in notes or fact["aspect"] not in ASPECTS[kind] or not fits(fact["aspect"], fact["value"])
                    or _NOBODY.match(subject) or says_nothing(fact["subject"], fact["aspect"], fact["value"])
                    or (fact["aspect"] == "office" and not states_office(fact["value"], fact["quote"], fact["subject"]))):
                continue
            if fact["aspect"] == "member_of" and (
                    re.search(rf"\b(?:{_TITLES})s?$", _plain(fact["value"]).split(" of ")[0])
                    or (kind == "person" and not states_membership(fact["value"], fact["quote"], fact["subject"]))):
                continue
            if kind == "person" and fact["aspect"] == "rank" and _plain(fact["value"]).split()[-1] in things:
                continue
            seen_in[subject].add(row["chapter"])
            alone = kind == "person" and not person and common[subject]
            key = person or f"{kind}:{subject}" + (f"@{row['chapter']:g}" if alone else "")
            card = cards.setdefault(key, {"id": key, "kind": kind, "entity_id": person,
                                          "name": names.labels.get(person, fact["subject"]), "facts": {}})
            if alone:  # the name carries the chapter: a portrait is filed by name, and two strangers must not share one
                card["chapter"] = row["chapter"]
                card["name"] = f"{card['name'].split(' (chapter ')[0]} (chapter {row['chapter']:g})"
            entry = card["facts"].setdefault((fact["aspect"], _plain(fact["value"])), {
                "aspect": fact["aspect"], "value": fact["value"], "lasting": fact["lasting"], "evidence": []})
            entry["evidence"].append({"chapter": row["chapter"], "block": fact["block"], "quote": fact["quote"]})
    # Wind, noise and a sunset came out as creatures. A thing earns a card by how it looks, by coming back, or by
    # being named; a rule on looks alone lost small creatures of which the text only says what they do.
    for key, card in list(cards.items()):
        if (card["kind"] in ("item", "creature", "place") and len(seen_in[_name(card["name"])]) < 2
                and not re.search(r"[A-Z]", re.sub(r"^(?:The|A|An) ", "", card["name"]))
                and not {aspect for aspect, _ in card["facts"]} & {"appearance", "layout", "light", "member_of"}):
            del cards[key]
    wordings = _merge_titles(cards)
    _titles_to_holders(cards)
    report["contradicted"] += _drop_contradictions(cards, names)
    _drop_young_elders(cards)
    _title_genders(store, novel_id, cards, [row["chapter"] for row in rows], wordings)
    for key, card in list(cards.items()):
        card["facts"] = list(card["facts"].values())
        if not card["facts"]:
            del cards[key]
    return cards


_ORDINAL = re.compile(r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|\d+(?:st|nd|rd|th)")
#: Offices with one seat to an organisation, in the form `_title` leaves them.
_ONE_SEAT = {"head", "king", "queen", "emperor", "empress", "patriarch", "matriarch", "mayor", "pope"}


def _title(text: str) -> frozenset[str]:
    """A title as its words, so "clan leader of the Salt clan" and "head of the Salt clan" are one title."""
    words = frozenset(re.sub(r"\b(?:leader|chief)\b", "head", _plain(text)).split())
    # Two wordings of a numbered office, with and without "generation", were two people who had held it.
    if any(_ORDINAL.fullmatch(w) for w in words):
        words -= {"generation"}
    return words - {"the", "of", "a", "an", "current", "s"}


def _generic(title: frozenset[str]) -> bool:
    """Whether a title says nothing about whose it is: "the elder", "a clan head"."""
    return all(re.fullmatch(rf"(?:{_TITLES}|{_GROUPS})s?", word) for word in title)


def _absorb(card: dict, other: dict) -> None:
    for fact_key, fact in other["facts"].items():
        entry = card["facts"].setdefault(fact_key, {**fact, "evidence": []})
        entry["evidence"] += fact["evidence"]


def _merge_titles(cards: dict[str, dict]) -> dict[str, list[str]]:
    """One card for a title worded two ways, which otherwise makes two people.

    Returns every wording of each card left, to find its paragraphs by.
    """
    same: dict[tuple, list[str]] = defaultdict(list)
    for key, card in cards.items():
        # Equal words are one wording, generic or not: a wording can be all title and group words.
        if card["kind"] == "person" and not card["entity_id"]:
            same[_title(card["name"].split(" (chapter ")[0]), card.get("chapter")].append(key)
    wordings = {}
    for keys in same.values():
        keys.sort(key=lambda k: -sum(len(f["evidence"]) for f in cards[k]["facts"].values()))
        wordings[keys[0]] = [cards[key]["name"].split(" (chapter ")[0] for key in keys]
        for key in keys[1:]:
            _absorb(cards[keys[0]], cards.pop(key))
    return wordings


def _titles_to_holders(cards: dict[str, dict]) -> None:
    """Move what the novel says of a title to the one person who holds it.

    A chapter may describe "the head of the Salt clan" long before it names them. Only a title that names its
    organisation counts, and only when one person holds it: "the elder" or "a clan head" could be anyone.
    """
    holders: dict[frozenset[str], Counter] = defaultdict(Counter)
    for key, card in cards.items():
        for (aspect, value), fact in card["facts"].items():
            if card["entity_id"] and aspect == "office":
                holders[_title(value)][key] += len(fact["evidence"])
    for key in [k for k, c in cards.items() if c["kind"] == "person" and not c["entity_id"] and "chapter" not in c]:
        title = _title(cards[key]["name"])
        if _generic(title):
            continue
        if holders[title]:
            holder, count = holders[title].most_common(1)[0]
            if count < 0.9 * holders[title].total():
                continue
        elif len(found := _bare_holders(cards, title)) == 1:
            holder = found.pop()
        else:
            continue
        _absorb(cards[holder], cards.pop(key))


def _bare_holders(cards: dict[str, dict], title: frozenset[str]) -> set[str]:
    """Members of the named organisation who hold its one-seat office in the bare words.

    The robes were given under the full title; the holder is only ever called by the short one. An ordinal or
    "former" leaves a word here that no bare office has, so a predecessor is never joined to the sitting one.
    """
    org = {w for w in title if not re.fullmatch(rf"(?:{_TITLES}|{_GROUPS})s?", w)}
    bare = title - org
    if not org or not bare & _ONE_SEAT or any(
            _ORDINAL.fullmatch(w) or w in {"former", "previous", "late", "next", "future"} for w in org):
        return set()
    return {key for key, card in cards.items() if card["entity_id"]
            and any(aspect == "office" and _title(value) in (bare, bare & _ONE_SEAT) for aspect, value in card["facts"])
            and (set(_name(card["name"]).split()[:len(org)]) == org
                 or any(aspect == "member_of" and org <= _title(value) for aspect, value in card["facts"]))}


def _drop_young_elders(cards: dict[str, dict]) -> None:
    """One slip does not make a youth an elder: the translation gave a student that title once."""
    kin = [_plain(value) for card in cards.values() for aspect, value in card["facts"] if aspect == "kin"]
    for card in cards.values():
        offices = [k for k in card["facts"] if k[0] == "office" and re.search(r"\b(?:elder|patriarch|matriarch)s?\b", k[1])]
        if not card["entity_id"] or sum(len(card["facts"][k]["evidence"]) for k in offices) != 1:
            continue
        name = re.escape(_name(card["name"]))
        young = (any(re.search(rf"\bgrand(?:father|mother|parent)s? of (?:\w+ ){{0,2}}{name}$", value) for value in kin)
                 or any((aspect == "kin" and re.match(r"grand(?:son|daughter|child)\b", value))
                        or (aspect == "age" and re.search(r"\b(?:1?\d|\w+teen|boy|girl|child|teen\w*)\b", value))
                        for aspect, value in card["facts"]))
        if young:
            del card["facts"][offices[0]]


def _title_genders(store: Store, novel_id: str, cards: dict[str, dict], chapters: list[float],
                   wordings: dict[str, list[str]]) -> None:
    """A sex for somebody known only by a title, from the narration that uses the title and names nobody."""
    # A one-word title ("elder") is anybody's.
    wanted = {key: re.compile(rf"\b(?:{'|'.join(re.escape(_name(w)) for w in wordings[key])})\b")
              for key, c in cards.items()
              if c["kind"] == "person" and not c["entity_id"] and len(_title(wordings[key][0])) > 1
              and not any(aspect == "gender" for aspect, _ in c["facts"])}
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    where: dict[str, tuple[float, int]] = {}
    for number, block, _, people, told in _narration(store, novel_id, chapters) if wanted else ():
        if people:
            continue
        for key, title in wanted.items():
            if cards[key].get("chapter", number) == number and title.search(_plain(told)):
                he, she = _count(told)
                counts[key] = [counts[key][0] + he, counts[key][1] + she]
                if he or she:
                    where.setdefault(key, (number, block.index))
    for key, (he, she) in counts.items():
        if sex := _sex(he, she):
            chapter, block_index = where[key]
            cards[key]["facts"]["gender", sex] = {
                "aspect": "gender", "value": sex, "lasting": True, "evidence": [{
                    "chapter": chapter, "block": block_index,
                    "quote": f"{he} he-words and {she} she-words in paragraphs with this title"}]}


def save_cards(store: Store, novel_id: str, cards: dict[str, dict]) -> None:
    # A rebuild merges and drops cards; an old one left behind would still be cast.
    prefix = f"world_card:{novel_id}:"
    with store.transaction() as db:
        db.execute("DELETE FROM derived_artifact WHERE instr(id, ?) = 1", (prefix,))
        for key, card in cards.items():
            store.record_artifact(prefix + key, KB_TIER, [], "", json.dumps(card, ensure_ascii=False))


def load_cards(store: Store, novel_id: str) -> list[dict]:
    rows = store.conn.execute(
        "SELECT payload_json FROM derived_artifact WHERE instr(id, ?) = 1", (f"world_card:{novel_id}:",))
    return [json.loads(row["payload_json"]) for row in rows]


#: Card aspect -> the appearance attribute the renderer reads (`bible/references.py`).
_LOOK_KEYS = {"age": "age", "build": "height_build", "hair": "hair_color", "eyes": "eye_color", "skin": "skin_tone",
              "face": "distinguishing_features", "mark": "distinguishing_features", "clothing": "typical_attire"}


def _standing(facts: list[dict]) -> str:
    """The best-attested values of one look, at most three. A second colour is a conflict, so it stays on the card only."""
    picked: list[str] = []
    for fact in sorted(facts, key=lambda f: -len(f["evidence"])):  # stable: ties keep the order the novel tells them in
        words, colours = set(_plain(fact["value"]).split()), set(_COLOUR.findall(fact["value"].lower()))
        seen = set(_plain(" ".join(picked)).split())
        if not picked or (not words <= seen and colours <= set(_COLOUR.findall(" ".join(picked).lower()))):
            picked.append(fact["value"])
    return ", ".join(picked[:3])


def _narration(store: Store, novel_id: str, chapters: list[float] | None = None) -> Iterator[tuple]:
    """(chapter, block, blocks in it, people it names, words outside dialogue) per paragraph."""
    named: dict[tuple[float, int], set[str]] = defaultdict(set)
    for row in store.conn.execute(
        "SELECT m.chapter, m.block_index, m.target_id FROM mention m JOIN self_entity e ON e.id=m.target_id"
        " WHERE m.novel_id=? AND e.kind='SELF' AND m.block_index IS NOT NULL", (novel_id,)):
        named[row["chapter"], row["block_index"]].add(row["target_id"])
    for number in sorted({c for c, _ in named} if chapters is None else chapters):
        chapter = store.get_chapter(novel_id, number)
        for block in chapter.blocks if chapter else ():
            told = re.sub(r'[“"][^”"]*[”"]', " ", block.text)
            yield number, block, len(chapter.blocks), named.get((number, block.index), ()), told


def _count(told: str) -> tuple[int, int]:
    return len(_MALE_PRONOUNS.findall(told)), len(_FEMALE_PRONOUNS.findall(told))


def _sex(he: int, she: int) -> str:
    """The side the pronouns clearly take, or nothing."""
    if he + she < _PRONOUN_MIN or max(he, she) < 0.8 * (he + she):
        return ""
    return "male" if he > she else "female"


def _pronouns(store: Store, novel_id: str) -> dict[str, list[tuple[float, int, int]]]:
    """Per person: (position, he-words, she-words) of the narration in paragraphs that name nobody else.

    Counting whole neighbourhoods left the lead of a 199-chapter novel "unknown", because the people around him bring
    their own pronouns. With one name in the paragraph and the dialogue removed it is 3,648 to 198.
    """
    found: dict[str, list[tuple[float, int, int]]] = defaultdict(list)
    for number, block, size, people, told in _narration(store, novel_id):
        if len(people) == 1:
            found[next(iter(people))].append((number + block.index / size, *_count(told)))
    return found


def write_looks(store: Store, novel_id: str, cards: Iterable[dict]) -> int:
    """Put each person's card looks on the body that had them, where the renderer already reads appearance.

    A lasting look holds for the whole body, from before the chapter that states it: a reader who meets someone in
    chapter 1 sees the face described in chapter 55. A passing state (wounds, a torn shirt) holds from the block that
    says so to the end of that chapter. Looks an earlier pass read from the text are replaced; ones with another
    provenance are kept.
    """
    written = 0
    pronouns = _pronouns(store, novel_id)
    for card in cards:
        bodies = bodies_of(store, card["entity_id"]) if card["entity_id"] else []
        if not bodies:
            continue
        # A person existed before the first chapter that names them; without this a scene that shows them earlier
        # finds no body and draws a stranger.
        store.conn.execute(
            "UPDATE self_persona_binding SET story_from_lb=1, story_from_ub=1, learned_chapter=1, learned_offset=0"
            " WHERE self_id=? AND persona_id=? AND story_from_lb>1", (card["entity_id"], bodies[0][0]))
        for number, (persona, interval) in enumerate(bodies):
            start = interval.from_lb if number else 1.0
            keys = sorted({*_LOOK_KEYS.values(), "hair_style", "current_condition"})
            store.conn.execute(
                f"DELETE FROM attribute WHERE target_kind='PERSONA' AND target_id=?"
                f" AND provenance_tag IN ('text', 'world_card') AND key IN ({','.join('?' * len(keys))})", (persona, *keys))

            def add(key, value, begin, end, evidence, persona=persona, start=start):
                store.add_attribute(novel_id, Attribute(
                    target_kind=TargetKind.PERSONA, target_id=persona, key=key, value=value,
                    interval=FuzzyInterval.point_known(begin, end), evidence=evidence, observer_id=OBSERVER_READER,
                    learned_at_pos=DiscoursePosition(chapter=int(start), offset=0), provenance_tag="world_card"))

            # Counted per body, not per person: a new body can have another gender. A mixed count keeps what was there.
            told = [(he, she) for at, he, she in pronouns[card["entity_id"]] if start <= at < interval.to_ub]
            he, she = (sum(column) for column in zip(*told, strict=True)) if told else (0, 0)
            if sex := _sex(he, she):
                store.conn.execute("DELETE FROM attribute WHERE target_kind='PERSONA' AND target_id=? AND key='gender'"
                                   " AND provenance_tag IN ('text', 'world_card')", (persona,))
                add("gender", sex, start, interval.to_ub,
                    f"{he} he-words and {she} she-words in paragraphs naming only this person")
                written += 1

            standing: dict[str, list[dict]] = defaultdict(list)
            passing: dict[tuple[str, float], list[tuple[float, str, str]]] = defaultdict(list)
            for fact in card["facts"]:
                if fact["aspect"] not in _LOOK_KEYS:
                    continue
                here = []
                for e in fact["evidence"]:
                    at = e["chapter"] + e["block"] / len(store.get_chapter(novel_id, e["chapter"]).blocks)
                    if start <= at < interval.to_ub:
                        here.append((at, e))
                if not here:
                    continue
                key = _LOOK_KEYS[fact["aspect"]]
                if fact["lasting"]:
                    if key == "hair_color" and not _COLOUR.search(fact["value"]):
                        key = "hair_style"
                    standing[key].append({"value": fact["value"], "evidence": [e for _, e in here]})
                elif fact["aspect"] != "face":  # a passing face is an expression, which each panel sets itself
                    key = key if key == "typical_attire" else "current_condition"
                    passing[key, here[0][1]["chapter"]].append((here[0][0], fact["value"], here[0][1]["quote"]))
            for key, facts in standing.items():
                add(key, _standing(facts), start, interval.to_ub,
                    "; ".join(f"ch{e['chapter']:g} b{e['block']}: {e['quote']}" for f in facts for e in f["evidence"][:1]))
                written += 1
            for (key, chapter), states in passing.items():
                states.sort()
                for i, (at, _, quote) in enumerate(states):
                    values = list(dict.fromkeys(v for _, v, _ in states[max(0, i - 2):i + 1]))
                    add(key, ", ".join(values), at, min(chapter + 1, interval.to_ub), quote)
                    written += 1
    return written
