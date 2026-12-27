"""Read one chapter as scenes: where, who is there, who is only talked about, and who says each line.

The director plans from these. Without them a measured chapter gave a siege's lines to someone who is not there, joined a
council hall and a bedroom into one scene, and offered every person of the novel as cast. Asking for the scene list
of a whole chapter in one call skipped the short last scene or cut on every change of topic (three prompts tried), so
the model first says who is watched and where for every block, and the scenes come from that.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections.abc import Iterable
from enum import Enum
from pathlib import Path
from typing import Literal

from echotales.core.store import Store
from echotales.pipeline.knowledge.world_cards import (
    _GROUPS,
    _TITLES,
    SAMPLING,
    Names,
    _plain,
    _title,
    load_cards,
    windows,
)
from echotales.pipeline.llm.base import LLMError, LLMProvider, LLMRequest, SchemaT
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.storyboard.inputs import ChapterInput, load_chapter
from pydantic import BaseModel, Field, create_model

#: Every block needs an answer, so repeats are the point here; the repeat penalty of the fact reader would forbid them.
_OPTIONS = {**SAMPLING, "repeat_penalty": 1.0}
#: Characters per tracking call: about 30 blocks, whose answers fit the reply limit.
_TRACK_CHARS = 6000
#: A shorter stretch without dialogue is the way into the next scene, not a scene.
_MIN_BLOCKS = 3
_ELSE = "someone else"
_VISIBLE = {"building or room part", "furniture or object", "light", "ground, plants or water"}
#: Words of a place that need no support in the text.
_SMALL = {"the", "a", "an", "of", "in", "on", "at", "to", "and", "s", "his", "her", "their", "inside", "outside", "near", "by", "not", "said"}
#: A crowd wording that adds nobody when the scene already has a group.
_ANYONE = re.compile(r"(?:crowd|group|crowd of people|group of people|people|everyone|others|the others|someone|somebody|(?:some |all |one )?of them|them|they)")
#: A place made only of these is one piece of a building: "entrance" and "stairs" gave the artist nothing to draw.
_PARTS = frozenset("entrance entryway exit door doors doorway gate gates gateway window windows stairs stair staircase "  # noqa: SIM905
                   "stairway steps hallway corridor passage floor wall walls corner threshold balcony roof ceiling".split())
#: Weather and the whole world are not a spot: "sky and earth" came back as a scene's place.
_VOID = frozenset("sky skies heaven heavens earth world air distance horizon darkness rain wind clouds nowhere everywhere mind".split())  # noqa: SIM905
#: A place that ends in one of these names who is there, not where: "merchant caravan".
_WHO = frozenset("people crowd group army party procession caravan troop troops team".split())  # noqa: SIM905
_SELF_NAMING = re.compile(r"\b(?:I am|I'm|I’m|my name|I,|call me)\b|\bI,", re.IGNORECASE)
#: A titled group inside a longer wording: "clan elders", "elders".
_MANY = re.compile(rf"(?:\b(?:{_GROUPS})\s+)?\b(?:{_TITLES})s\b")

SYSTEM = "You read a novel for a film crew that has to stage it. You follow the text and never guess."

TRACK = """{before}Text blocks from one chapter, each with its number:

{text}

For every block, say what the camera shows while that block is read.
watching: the person or group the camera is on, by name if the text gives one here or later in this text.
spot: the exact room or spot where they physically are, a few words. Keep the same words as long as they stay there.
A block that explains, remembers, compares or talks about other people, places or times does not move the camera: \
repeat the answer of the block before. When the text moves on to someone else somewhere else, the camera moves with it, \
even if the text names them only later."""

MOVE = """{text}

Look at the step from block {a} to block {b}. Where physically are the people the story shows in the blocks before, \
and where in the blocks from {b} on? Explaining, remembering or describing without anyone moving is the same spot."""

SCENE = """One scene of a novel, each block with its number:
 \
It starts with {watching} at: {spot}.{before}

{text}

place: the room, building or outdoor spot, in the words of the text, never a part of one such as a window or a door. \
If it has no name, use the plainest words the text has for where they are; if the text says nothing about where, \
answer "not said".
indoors: true if the people are inside a building.
time_of_day: as the text says, or "not said".
memory: true only if this whole scene is something a person remembers or dreams.
present: every person or group physically there. Use the name; without a name use the title and its group, as the text \
calls them. Include people who speak or act without being named, such as attackers, onlookers or a crowd, and give a \
group that only arrives partway through its own entry. Leave out anyone who is only seen, or is watching, from somewhere else.
talked_about: people only mentioned, remembered or discussed.
things: buildings, furniture, objects and lights that can be seen at this place, each with its block and the exact \
words. No clothes, no people, no sayings."""

SPEAK = """One scene of a novel, each block with its number. It happens at: {place}. People there: {people}.

{text}

Each quoted line to decide is marked with a tag such as <Q3>. For every tag say who says or thinks it.
Choose only from the people there. Someone a line talks about, or calls by name, is not its speaker. \
Two people in conversation usually take turns. When one member of a group speaks, choose the group. A line may come \
before its speaker is named: someone who just walks in or calls out is often described only after their words."""

NEAR = """A few blocks of a novel, each with its number. It happens at: {place}. People there: {people}.

{text}

Each quoted line to decide is marked with a tag such as <Q3>. For every tag first decide whom the words are said to \
(addressed_to), then who says them (speaker). A form of address such as "big sister" or "master" names the listener, \
not the speaker. Choose the speaker only from the people there. Someone who just walks in or calls out is often \
described only after their words."""


THERE = """One scene of a novel, each block with its number:

{text}

The people below are talked about in this scene. For each, find out whether they are also physically there in at least \
one of these blocks, walking, looking or speaking there, or are only talked about or remembered.
block: the number of the FIRST block where they are at this place themselves.
doing: what that block says this person does.
physically_there: true only if in that block they are at this place themselves."""


WHERE = """A novel, each block with its number:

{text}

Where are the people physically in blocks {a} to {b}? A first answer was "{answer}", which cannot be drawn: it names \
no building or outdoor spot, or only a part of one.
place: the room, building or outdoor spot in the words of the text, with what it belongs to if it is a part, such as \
"the gate of the mill". If the text says nothing about it, answer "not said"."""


VOICE = """A few blocks of a novel, each with its number:

{text}

Who are the people saying the lines marked with a tag such as <Q3>?
block: the number of the block that shows them.
who: how that block calls them, copied from it."""


class Shot(BaseModel):
    watching: str = Field(max_length=60)
    spot: str = Field(max_length=60)


class Move(BaseModel):
    before_spot: str = Field(max_length=60)
    after_spot: str = Field(max_length=60)
    change: Literal["same spot", "walked to another spot", "other people somewhere else", "time jump"]


class Thing(BaseModel):
    block: int
    words: str = Field(min_length=3, max_length=90)
    # Asked for each entry because "no clothes, no people, no sayings" was ignored: a hall got a person, a wound and a
    # supernatural power as furniture.
    kind: Literal["building or room part", "furniture or object", "light", "ground, plants or water",
                  "person or group", "body or clothes", "sound, weather or idea"]


class Present(BaseModel):
    who: str = Field(max_length=60)
    # Asked for each entry because "no things" was ignored: points of light in the distance were listed as people present.
    kind: Literal["person", "group of people", "animal", "thing"]


class SceneRead(BaseModel):
    place: str = Field(max_length=80)
    indoors: bool
    time_of_day: str = Field(max_length=30)
    memory: bool
    present: list[Present] = Field(max_length=8)
    talked_about: list[str] = Field(max_length=8)
    things: list[Thing] = Field(max_length=6)


class There(BaseModel):
    # The evidence is written first: this model decides better with the block already named.
    block: int
    doing: str = Field(max_length=90)
    physically_there: bool


class Where(BaseModel):
    place: str = Field(max_length=80)


class Voice(BaseModel):
    block: int
    who: str = Field(max_length=60)


def _ask(client: LLMProvider, prompt: str, schema: type[SchemaT], max_tokens: int, **extra: object) -> SchemaT:
    return client.complete(LLMRequest(stage="chapter_read", system=SYSTEM, prompt=prompt, max_tokens=max_tokens,
                                      extra={"options": _OPTIONS, **extra}), schema).value


def _text(blocks: dict[int, str]) -> str:
    return "\n".join(f"[{i}] {t}" for i, t in sorted(blocks.items()))


def track(client: LLMProvider, blocks: dict[int, str], last: Shot | None = None) -> dict[int, Shot]:
    """Who is watched and where, for every block. `last` is where the chapter before stopped."""
    out: dict[int, Shot] = {}
    for part in windows(blocks, _TRACK_CHARS):
        schema = create_model("Track", **{f"b{i}": (Shot, ...) for i in part})
        reply = _ask(client, TRACK.format(before=_before(last), text=_text(part)), schema, 3500)
        out |= {i: getattr(reply, f"b{i}") for i in part}
        last = out[max(part)]
    return out


def _before(last: Shot | None) -> str:
    return f"Just before this, the story was with {last.watching} at: {last.spot}.\n\n" if last else ""


def cuts(shots: dict[int, Shot]) -> list[int]:
    """Blocks where a scene may start: the spot changes, or everyone watched there leaves for good."""
    order, out = sorted(shots), set()
    start = 0
    for i in range(1, len(order) + 1):
        if i < len(order) and shots[order[i]].spot == shots[order[start]].spot:
            continue
        watched = [shots[b].watching for b in order[start:i]]
        # Measured: two people in two different rooms, each at a window, got the same spot.
        out |= {order[start + k] for k in range(1, len(watched)) if not set(watched[:k]) & set(watched[k:])}
        if i < len(order):
            out.add(order[i])
        start = i
    return sorted(out)


def scene_spans(client: LLMProvider, blocks: dict[int, str], shots: dict[int, Shot], spoken: set[int]) -> tuple[list[list[int]], list[str]]:
    """Block lists of the scenes and the kind of move that opened each.

    Each possible cut is checked against the text around it, short lead-ins are joined on.
    """
    order = sorted(blocks)
    spans: list[list[int]] = [[]]
    moves = [""]
    possible = set(cuts(shots))
    for i, block in enumerate(order):
        if block in possible:
            near = {b: blocks[b] for b in order[max(0, i - 4):i + 5]}
            move = _ask(client, MOVE.format(text=_text(near), a=order[i - 1], b=block), Move, 150)
            if move.change != "same spot" and (len(spans[-1]) >= _MIN_BLOCKS or spoken & set(spans[-1])):
                spans.append([])
                moves.append(move.change)
        spans[-1].append(block)
    return spans, moves


class People:
    """Turns the reader's wording into cast: a known person, the holder of a title, or an unnamed role."""

    def __init__(self, store: Store, inp: ChapterInput) -> None:
        self.names = Names(store, inp.novel_id)
        self.chapter = inp.chapter
        self.roster = {r.entity_id: r.name for r in inp.roster}
        self.roles: dict[frozenset[str], str] = {}
        self.titles: dict[frozenset[str], str] = {}
        self.holders: dict[frozenset[str], set[str]] = {}
        for card in load_cards(store, inp.novel_id):
            for fact in card["facts"] if card["entity_id"] else ():
                if fact["aspect"] == "office":
                    self.holders.setdefault(_title(fact["value"]), set()).add(card["entity_id"])

    def person(self, wording: str) -> str | None:
        """Roster name of a known person, or None."""
        found = self.names.resolve(wording, self.chapter)
        words = _title(wording)
        if not found:
            # "Salt Mara" is Mara: the family name comes and goes. Two people sharing the words stay unresolved.
            near = {i for i, name in self.roster.items() if len(name.split()) > 1 and _title(name) < words}
            found = next(iter(near)) if len(near) == 1 else None
        if not found and len(holders := self.holders.get(words, set())) == 1:
            found = next(iter(holders))
            self.titles[words] = found
        if not found and words:
            # Once "the head of the Salt clan" is known, "the clan head" in the same chapter is the same person.
            known = {who for title, who in self.titles.items() if words < title}
            found = next(iter(known)) if len(known) == 1 and len(words) > 1 else None
        return self.roster.get(found) if found else None

    def role(self, wording: str) -> str:
        """One name per unnamed role: "crowd of elders", "clan elders" and "elders and guests" are one group."""
        plain = re.sub(r"^(?:the|a|an) ", "", _plain(wording))
        # A group is its title when it has one; the words around the title change from line to line.
        name = found[0] if (found := _MANY.search(plain)) else plain
        words = _title(name)
        # One "guard" and the "guards" were listed as two. Only the same wording in another number is joined, so that
        # one titled elder does not swallow "the elders".
        singular = {w.removesuffix("s") for w in words}
        for known, earlier in self.roles.items():
            if words <= known or known <= words or singular == {w.removesuffix("s") for w in known}:
                return earlier
        self.roles[words] = name
        return name


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _in_text(wording: str, text: str) -> bool:
    """A group the model made up has no words on the page: a bare mountain at night got people on it."""
    plain = re.sub(r"^(?:the|a|an) ", "", _plain(wording))
    words = [plain, *([found[0].split()[-1]] if (found := _MANY.search(plain)) else [])]
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


def _grounded_place(place: str, page: str, before: str) -> str:
    """The place only if the scene's text has its words or it is carried over; a prompt's own wording came back as one."""
    words = [w for w in re.findall(r"\w+", _plain(place)) if w not in _SMALL]
    if words and (_plain(place) == _plain(before) or all(re.search(rf"\b{re.escape(w.removesuffix('s'))}", page) for w in words)):
        return place
    return ""


def _content(place: str) -> list[str]:
    return [w for w in re.findall(r"\w+", _plain(place)) if w not in _SMALL]


def _bare(place: str) -> bool:
    words = _content(place)
    return bool(words) and all(w in _PARTS for w in words)


def _spot(place: str) -> str:
    """The place, or nothing where the words are no spot at all."""
    words = _content(place)
    return "" if words and (words[-1] in _WHO or all(w in _VOID for w in words)) else place


def _ask_where(client: LLMProvider, inp: ChapterInput, span: list[int], answer: str, previous: str) -> str:
    """A refused place asked once more with the chapter so far: the building is often named before the scene starts."""
    so_far = {b: t for b, t in inp.blocks.items() if b <= span[-1]}
    near = list(windows(so_far, _TRACK_CHARS))
    wide = {**(near[-2] if len(near) > 1 else {}), **near[-1]}
    try:
        reply = _ask(client, WHERE.format(text=_text(wide), a=span[0], b=span[-1], answer=answer or "not said"), Where, 150)
    except LLMError:  # the first answer stands
        return ""
    return _spot(_grounded_place(reply.place, _plain(" ".join(wide.values())), previous))


def _speech_tag(after: str, present: list[str], known: set[str], people: People) -> str | None:
    """Who the narration right after a closing quote starts with: the text's own word on who spoke."""
    start = re.match(r'[^.!?,;:“”"]*', after.lstrip())[0]
    words = re.sub(r"^the\s+", "", start, flags=re.IGNORECASE).split()
    for n in range(1, min(len(words), 8) + 1):
        # "Mara's mother said" is not Mara speaking.
        if re.search(r"['’]s$|s['’]$", words[n - 1]):
            return None
        wording = " ".join(words[:n])
        said, who = _title(wording), people.person(wording)
        # A longer wording that only holds a name somewhere inside ("At the thought of Odo Salt") does not start with it.
        if who in present and (not _title(who) < said or _title(words[0]) <= _title(who)):
            return who
        for group in present:
            if group not in known and (said == _title(group) or (_MANY.fullmatch(_plain(wording)) and said <= _title(group))):
                return group
    return None


def _quote_offsets(blocks: dict[int, str], lines: dict) -> dict[str, int]:
    ends: dict[int, int] = {}
    offsets = {}
    for tag, line in lines.items():
        at = blocks[line.block].find(line.text, ends.get(line.block, 0))
        if at >= 0:
            offsets[tag] = at
            ends[line.block] = at + len(line.text)
    return offsets


def _tagged(blocks: dict[int, str], lines: dict, offsets: dict[str, int]) -> str:
    out = dict(blocks)
    for tag, at in reversed(offsets.items()):
        if tag not in lines:
            continue
        block = lines[tag].block
        out[block] = f"{out[block][:at]}<{tag}> {out[block][at:]}"
    return _text(out)


def _there_after_all(client: LLMProvider, blocks: dict[int, str], names: list[str]) -> dict[str, int]:
    """Which of the watched people the scene also lists as talked about are really in it, and from which block on.

    Neither list can be trusted alone: the camera "watches" a person who is only discussed, and somebody who walks in
    halfway was talked about before arriving, so was left out and his lines went to the group discussing him.
    """
    if not names:
        return {}
    schema = create_model("There", **{f"n{i}": (There, Field(description=n)) for i, n in enumerate(names)})
    asked = "\n".join(f"n{i}: {n}" for i, n in enumerate(names))
    reply = _ask(client, f"{THERE.format(text=_text(blocks))}\n\n{asked}", schema, 100 + 100 * len(names))
    answers = [getattr(reply, f"n{i}") for i in range(len(names))]
    return {n: a.block for n, a in zip(names, answers, strict=True) if a.physically_there and a.block in blocks}


def _second_opinion(client: LLMProvider, blocks: dict[int, str], lines: dict, offsets: dict[str, int],
                    choices: dict[str, type[Enum]], first: dict[str, str], place: str, people_there: str) -> dict[str, str]:
    """Each line asked again with only the text near it; where the two answers differ, once more with thinking.

    The thinking call only chooses between the two. A third name from it, seen for an elder's reply, is ignored and the
    second answer stands, or the first where the second named nobody.

    A newcomer's greeting went to the person greeted: asked over a whole scene, the model took the form of
    address for the speaker, and the words that introduce the newcomer come only after the line.
    """
    order = sorted(blocks)

    def prompt(tags: list[str]) -> str:
        start, end = order.index(lines[tags[0]].block), order.index(lines[tags[-1]].block)
        near = {b: blocks[b] for b in order[max(0, start - 4):end + 4]}
        return NEAR.format(place=place, people=people_there, text=_tagged(near, {t: lines[t] for t in tags}, offsets))

    def heard(tag: str) -> type[BaseModel]:
        # The listener is written first, so it is settled before a speaker is picked.
        return create_model(f"Heard{tag}", addressed_to=(str, Field(max_length=60)), speaker=(choices[tag], ...))

    batches: list[list[str]] = []
    for tag in choices:
        if batches and order.index(lines[tag].block) - order.index(lines[batches[-1][0]].block) <= 3:
            batches[-1].append(tag)
        else:
            batches.append([tag])
    out: dict[str, str] = {}
    for batch in batches:
        reply = _ask(client, prompt(batch), create_model("Second", **{t: (heard(t), ...) for t in batch}),
                     100 + 100 * len(batch))
        for tag in batch:
            out[tag] = getattr(reply, tag).speaker.value
            if out[tag] != first[tag]:
                third = None
                with contextlib.suppress(LLMError):  # without it, the second answer stands
                    third = _ask(client, prompt([tag]), heard(tag), 4000, think=True).speaker.value
                if third in (first[tag], out[tag]):
                    out[tag] = third
                elif third is not None and out[tag] == _ELSE:
                    out[tag] = first[tag]
    return out


def _voice(client: LLMProvider, blocks: dict[int, str], lines: dict, offsets: dict[str, int]) -> str:
    """Who says lines that belong to none of the people listed, in words that stand in the narration at the block named.

    Asked for directly: a free "others" field named a relative of a servant for the gossip of strangers passing by, and the
    scene's own list gave only "crowd of people" where the text had a titled group.
    """
    order = sorted(blocks)
    start, end = (order.index(ln.block) for ln in (min(lines.values(), key=lambda x: x.block),
                                                   max(lines.values(), key=lambda x: x.block)))
    near = {b: blocks[b] for b in order[max(0, start - 4):end + 5]}
    prompt = VOICE.format(text=_tagged(near, lines, offsets))
    for think in (False, True):
        with contextlib.suppress(LLMError):
            reply = _ask(client, prompt, Voice, 4000 if think else 150, **({"think": True} if think else {}))
            words = re.sub(r"^(?:the|a|an) ", "", _plain(reply.who))
            # One block either side: the right words came back numbered one block late.
            # Narration only: the word a speaker shouted AT the other side came back as the name of the speakers.
            said_there = re.sub(r'“[^”]*”?|"[^"]*"?', " ", "\n".join(near.get(reply.block + k, "") for k in (-1, 0, 1)))
            if words and not _ANYONE.fullmatch(words) and reply.block in near and _in_text(words, _plain(said_there)):
                return reply.who
    return ""


def read_scene(client: LLMProvider, inp: ChapterInput, span: list[int], people: People, start: Shot,
               watched: Iterable[str] = (), before: str = "",
               previous: str = "") -> dict:
    """One scene in the form `story_contract` reads, plus the speaker of each quoted line."""
    blocks = {b: inp.blocks[b] for b in span}
    # A walk inside one room came back under another name ("the hallway", then somebody's own room).
    carried = before and f"\nThe scene before this one was at: {before}. If these people are still there, use the same words for place."
    scene = _ask(client, SCENE.format(watching=start.watching, spot=start.spot, before=carried, text=_text(blocks)), SceneRead, 700)
    page = _plain(" ".join(blocks.values()))
    place = _spot(_grounded_place(scene.place, page, previous or before))
    if not place or _bare(place):
        again = _ask_where(client, inp, span, scene.place, previous or before)
        if again and not (place and _bare(again)):
            place = again
    present = _unique(filter(None, (people.person(p.who) or (people.role(p.who) if _in_text(p.who, page) else None)
                                    # Beasts of a travelling column were staged as people; a named one stays.
                                    for p in scene.present
                                    if p.kind != "thing" and (p.kind != "animal" or people.person(p.who)))))
    known = set(people.roster.values())
    if any(p not in known and not _ANYONE.fullmatch(p) for p in present):
        present = [p for p in present if not _ANYONE.fullmatch(p)]
    talked = _unique(filter(None, map(people.person, scene.talked_about)))
    # Whoever the camera was on is there, even when the scene's own list forgets them: somebody who came in halfway
    # through a scene was left off its list, and their lines went to the group around them.
    seen = [n for n in _unique(filter(None, (people.person(w) for w in watched))) if n not in present]
    # Also asked for whoever the camera only reaches later: a clan head who walked out last was given a line spoken in
    # the corridor before he got there, because only people also talked about had a first block.
    watching = people.person(start.watching)
    late = [n for n in _unique(filter(None, map(people.person, watched))) if n != watching]
    entered = _there_after_all(client, blocks, _unique([*(n for n in seen if n in talked), *late]))
    present += [n for n in seen if n not in talked or n in entered]
    absent = [n for n in talked if n not in present]
    lines = {f"Q{i}": ln for i, ln in enumerate(ln for ln in inp.lines if ln.kind != "narration" and ln.block in blocks)}
    speakers: dict[int, str] = {}
    quote_speakers: dict[str, str] = {}
    if lines:
        def who_could_say(line: str, block: int) -> type[Enum]:
            # A line that greets somebody by name was given to the person greeted, twice in three chapters.
            # Somebody who walks in later was given a line spoken before he arrived.
            could = [p for p in present if block >= entered.get(p, block)
                     and (p not in known or _plain(p) not in _plain(line) or _SELF_NAMING.search(line))]
            return Enum("Who", {f"p{i}": p for i, p in enumerate([*could, _ELSE])})

        # A line went to its listeners although the narration right after it said who spoke.
        offsets = _quote_offsets(blocks, lines)
        said = {tag: who for tag, ln in lines.items() if tag in offsets and ln.text.rstrip().endswith(("”", '"'))
                and (who := _speech_tag(blocks[ln.block][offsets[tag] + len(ln.text):], present, known, people))}
        choices = {tag: Enum("Who", {"p0": said[tag]}) if tag in said else who_could_say(ln.text, ln.block)
                   for tag, ln in lines.items()}
        there = "; ".join([*present, _ELSE])
        prompt = SPEAK.format(place=place or "not said", people=there, text=_tagged(blocks, lines, offsets))
        reply = _ask(client, prompt, create_model("Speakers", **{tag: (who, ...) for tag, who in choices.items()}), 1200)
        answers = {tag: getattr(reply, tag).value for tag in lines}
        answers |= _second_opinion(client, blocks, lines, offsets, {t: c for t, c in choices.items() if t not in said},
                                   answers, place or "not said", there)
        # A voice nobody listed, or a group only called a crowd, is asked for by name; neighbouring lines together.
        batches: list[list[str]] = []
        for tag, line in lines.items():
            if answers[tag] == _ELSE or _ANYONE.fullmatch(answers[tag]):
                if batches and line.block - lines[batches[-1][-1]].block <= 3:
                    batches[-1].append(tag)
                else:
                    batches.append([tag])
        for batch in batches:
            if wording := _voice(client, blocks, {t: lines[t] for t in batch}, offsets):
                who = people.person(wording) or people.role(wording)
                answers |= dict.fromkeys(batch, who)
                if who not in known:
                    present = _unique(who if _ANYONE.fullmatch(p) else p for p in present)
        # Otherwise it belongs to the scene's unnamed people, never to a named person who might not be there.
        groups = {people.role(p.who) for p in scene.present if p.kind == "group of people" and not people.person(p.who)}
        crowd = next((p for p in present if p in groups), None) or next((p for p in present if p not in known), "unseen voice")
        # The shot planner still uses the block's main voice to choose beats.
        by_block: dict[int, dict[str, str]] = {}
        for tag, line in sorted(lines.items(), key=lambda item: item[0] not in said):
            who = crowd if answers[tag] == _ELSE else answers[tag]
            by_block.setdefault(line.block, {})[line.span_id or line.id] = who
        for block, quotes in by_block.items():
            speakers[block] = next(iter(quotes.values()))
            if len(set(quotes.values())) > 1:
                quote_speakers.update(quotes)
        present = _unique([*present, *speakers.values(), *(who for who in answers.values() if who != _ELSE),
                           *quote_speakers.values()])
    things = [t for t in scene.things
              if t.kind in _VISIBLE and t.block in blocks and _plain(t.words) in _plain(blocks[t.block])
              and len(t.words.split()) <= 8]  # whole sentences came back as furniture
    return {
        "start": span[0], "end": span[-1], "set": place, "indoors": scene.indoors, "time_of_day": scene.time_of_day,
        "layer": "past" if scene.memory else "present", "present_names": present, "absent_names": absent,
        "things": [t.model_dump(exclude={"kind"}) for t in things], "speakers": speakers,
        **({"quote_speakers": quote_speakers} if quote_speakers else {}),
    }


def _same_room(a: dict, b: dict) -> bool:
    if a["layer"] != b["layer"]:
        return False
    here, there = set(a["present_names"]), set(b["present_names"])
    # A goodbye at the door of the room, read as a place of its own, is still that room.
    leaving = b["end"] - b["start"] + 1 < _MIN_BLOCKS and a["indoors"] == b["indoors"] and there <= here
    return bool(there) and (leaving or (bool(a["set"]) and _plain(a["set"]) == _plain(b["set"]) and bool(here & there)))


def _joined(a: dict, b: dict) -> dict:
    """Two stretches in one room with the same people are one scene; a change of topic had cut a council in two."""
    present = _unique([*a["present_names"], *b["present_names"]])
    return {**a, "end": b["end"], "present_names": present, "things": [*a["things"], *b["things"]],
            "absent_names": [n for n in _unique([*a["absent_names"], *b["absent_names"]]) if n not in present]}


def _carried(scene: dict, scenes: list[dict], move: str) -> str:
    """The scene's place, filled from the last real one when its own is missing or only a part.

    A part needs a walk or somebody from that scene still there; a missing place needs the person, because after a walk
    alone the place before is the one that was left. A wrong place is worse than none.
    """
    place = scene["set"]
    earlier = next((s for s in reversed(scenes) if s["set"] and not _bare(s["set"])), None)
    if not earlier or move == "time jump" or earlier["layer"] != scene["layer"] or (place and not _bare(place)):
        return place
    stayed = bool(set(earlier["present_names"]) & set(scene["present_names"]))
    if not place:
        return earlier["set"] if stayed and earlier["indoors"] == scene["indoors"] else ""
    if not stayed and move != "walked to another spot":
        return place
    # "the gate of the mill" lends its mill, not its gate.
    part, of, whole = earlier["set"].partition(" of ")
    return f"{place} of {whole if of and _bare(part) else earlier['set']}"


def read_chapter_scenes(client: LLMProvider, store: Store, novel_id: str, chapter: float, *, last: Shot | None = None) -> dict:
    """The planning contract of one chapter. `last` carries the end of the chapter before, which may still be going on."""
    inp = load_chapter(store, novel_id, chapter, contract=False)
    shots = track(client, inp.blocks, last)
    spoken = {ln.block for ln in inp.lines if ln.kind != "narration"}
    people = People(store, inp)
    scenes, speakers, quote_speakers = [], {}, {}
    for span, move in zip(*scene_spans(client, inp.blocks, shots, spoken), strict=True):
        before = scenes[-1]["set"] if move == "walked to another spot" else ""
        # One scene without a place must not stop the next from keeping the name before it.
        known_place = next((s["set"] for s in reversed(scenes) if s["set"]), "")
        scene = read_scene(client, inp, span, people, shots[span[0]], [shots[b].watching for b in span], before,
                           known_place)
        speakers |= {str(b): who for b, who in scene.pop("speakers").items()}
        quote_speakers.update(scene.pop("quote_speakers", {}))
        scene["set"] = _carried(scene, scenes, move)
        if scenes and _same_room(scenes[-1], scene):
            scene = _joined(scenes.pop(), scene)
        scenes.append(scene)
        last = Shot(watching=", ".join(scene["present_names"])[:60] or "nobody", spot=scene["set"][:60])
    known = set(people.roster.values())
    order = inp.block_ids
    return {
        "novel_id": novel_id, "chapter": chapter, "read_by": client.model,
        "source_sha256": hashlib.sha256(json.dumps(sorted(inp.blocks.items()), ensure_ascii=False).encode()).hexdigest(),
        "story_start": order[0], "story_end": order[-1], "story_blocks": order,
        "anonymous_roles": sorted({n for s in scenes for n in s["present_names"]} - known),
        "scenes": scenes, "speakers": speakers, "withheld": [], "ends": last.model_dump(),
        **({"quote_speakers": quote_speakers} if quote_speakers else {}),
    }


def write_contract(contract: dict, root: Path) -> Path:
    path = root / "story_contracts" / contract["novel_id"] / f"ch{contract['chapter']:g}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(contract, ensure_ascii=False, indent=1))
    return path
