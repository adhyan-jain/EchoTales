"""The `director` version: the local model makes the storytelling choices, one small question at a time.

Code checks each answer and turns the choices into a plan file. The first valid run is kept."""

from __future__ import annotations

import argparse
import json
import re
from typing import Literal

import passages
from pydantic import BaseModel, create_model

MODEL = "qwen3:8b"
PATTERNS = ("face", "eyes", "mouth", "hand_or_object", "feet", "from_behind", "silhouette", "small_figure_in_wide_place",
            "over_shoulder", "two_people_waist", "reaction_of_someone_else", "aftermath", "looking_down_from_above",
            "looking_up", "words_on_black", "words_on_white")
SIZES = ("small", "normal", "huge")
PAUSES = ("none", "short", "normal", "long", "huge")
KINDS = ("narration", "speech", "thought", "shout", "sfx", "title")
PLACES = ("top", "bottom", "left", "right", "center")
_SHAPE = {"eyes": "strip", "mouth": "strip", "from_behind": "tall", "silhouette": "tall", "looking_up": "tall",
          **dict.fromkeys(("face", "hand_or_object", "feet", "two_people_waist", "over_shoulder",
                           "reaction_of_someone_else"), "square")}
SYSTEM = ("You turn a passage of a novel into a comic of eight pictures. Your aim is that the reader wants to read on. "
          "Answer only the question asked.")


class Moment(BaseModel):
    blocks: list[int]
    what: str


class Moments(BaseModel):
    moments: list[Moment]


class Wonder(BaseModel):
    question: str


class Letter(BaseModel):
    kind: Literal[KINDS]
    text: str
    at: Literal[PLACES]


def _words(text: str) -> list[str]:
    return re.findall(r"[\w’']+", text.lower().replace("’", "'"))


def _asked(ask, prompt: str, schema, seed: int, check, faults: list, label: str) -> dict:
    """Up to three tries with a new seed; the last answer stands, with what is wrong with it written down."""
    for attempt in range(3):
        answer = ask(SYSTEM, prompt, schema, seed + attempt)
        if not (wrong := check(answer)):
            return answer
    faults.append(f"{label}: {wrong}")
    return answer


def _letter_fault(letters: list[dict], known: set[str]) -> str:
    if len(letters) > 3 or sum(len(x["text"].split()) for x in letters) > 60:
        return "more than 3 letters or 60 words"
    for letter in letters:
        long = [w for w in _words(letter["text"]) if len(w) > 3]
        if long and sum(w in known for w in long) < 0.7 * len(long):
            return f"words not from the passage: {letter['text']}"
    return ""


def _trim_letters(letters: list[dict]) -> list[dict]:
    out, left = [], 60
    for letter in letters[:3]:
        if words := letter["text"].split()[:left]:
            out.append({**letter, "text": " ".join(words)})
            left -= len(words)
    return out


def pages_of(pictures: list[dict], huge: set[int]) -> list[dict]:
    """Two pages of four: a huge picture has its own tall row, the others share a row in pairs."""
    pages = []
    for start in (0, 4):
        rows, k, four = [], 0, pictures[start:start + 4]
        while k < len(four):
            pair = four[k:k + 2]
            if len(pair) == 2 and not {p["n"] for p in pair} & huge:
                rows.append({"height": 1.0, "cells": [{"n": p["n"], "width": 0.7 if p["small"] else 1.0} for p in pair]})
                k += 2
            else:
                rows.append({"height": 1.6 if four[k]["n"] in huge else 1.0, "cells": [{"n": four[k]["n"], "width": 1.0}]})
                k += 1
        pages.append({"gutter": "white", "rows": rows})
    return pages


def run(scene: str, ask, later: dict, blocks: dict[int, str]) -> dict:
    form, faults = passages.SCENES[scene][4], []
    passage = "\n".join(f"[{i}] {text}" for i, text in blocks.items())
    known = set(_words(passage))
    after = "\n".join(f"- {x}" for x in later["later"])
    names = tuple(later["people"])

    def moments_fault(answer):
        got = answer["moments"]
        if not 8 <= len(got) <= 14:
            return f"{len(got)} moments, not 8 to 14"
        if any(not m["blocks"] or set(m["blocks"]) - set(blocks) for m in got):
            return "block ids that are not in the passage"
        return "a moment is over 20 words" if any(len(m["what"].split()) > 20 for m in got) else ""

    got = _asked(ask, f"PASSAGE, each paragraph with its id:\n{passage}\n\nList 8 to 14 moments of the passage in order. "
                      "For each: the paragraph ids it comes from, and what happens in at most 20 words.",
                 Moments, 100, moments_fault, faults, "moments")["moments"]
    moments = [{"blocks": [i for i in m["blocks"] if i in blocks], "what": " ".join(m["what"].split()[:20])} for m in got]
    moments = [m for m in moments if m["blocks"]][:14]
    if not moments:
        raise ValueError(f"{scene}: the model named no usable moment")
    listed = "\n".join(f"{n}. {m['what']}" for n, m in enumerate(moments, 1))
    story = f"MOMENTS:\n{listed}\n\nWHAT HAPPENS LATER IN THE STORY (the reader does not know it yet):\n{after}"

    wonder = _asked(ask, f"{story}\n\nWhich one question should the reader be left asking at the end? At most 20 words.",
                    Wonder, 200, lambda a: "" if 0 < len(a["question"].split()) <= 20 else "not 1 to 20 words",
                    faults, "wonder")["question"]
    wonder = " ".join(wonder.split()[:20])
    numbers = Literal[tuple(range(len(moments) + 1))]
    holdback = _asked(ask, f"{story}\n\nQUESTION FOR THE READER: {wonder}\n\nWhich one moment should be shown later than "
                           "the text tells it? Answer its number, or 0 for none.",
                      create_model("Holdback", moment=(numbers, ...)), 300, lambda a: "", faults, "holdback")["moment"]

    def order_fault(answer):
        got = answer["order"]
        if len(got) != 8 or any(not 1 <= n <= len(moments) for n in got):
            return "not 8 valid moment numbers"
        return "more than one repeat" if len(got) - len(set(got)) > 1 else ""

    held = f"\nShow moment {holdback} later than the text tells it." if holdback else ""
    order = _asked(ask, f"{story}\n\nQUESTION FOR THE READER: {wonder}{held}\n\nGive exactly 8 moment numbers in the order "
                        "you tell them. You may skip moments, change their order, and use one moment twice.",
                   create_model("Order", order=(list[int], ...)), 400, order_fault, faults, "order")["order"]
    if order_fault({"order": order}):
        kept = []
        for n in order:
            if 1 <= n <= len(moments) and len(kept) - len(set(kept)) + (n in kept) <= 1:
                kept.append(n)
        unused = [n for n in range(1, len(moments) + 1) if n not in kept]
        order = (kept + unused)[:8]
    told = [moments[n - 1] for n in order]
    telling = "\n".join(f"{k}. {m['what']}" for k, m in enumerate(told, 1))

    choice = create_model("Choice", pattern=(Literal[PATTERNS], ...), size=(Literal[SIZES], ...),
                          pause_after=(Literal[PAUSES], ...))
    choices, previous = [], "none"
    for k in range(1, len(told) + 1):
        choices.append(_asked(ask, f"THE PICTURES IN TELLING ORDER:\n{telling}\n\nQUESTION FOR THE READER: {wonder}\n"
                                   f"The picture before used the pattern: {previous}.\n\nFor picture {k} choose the "
                                   "pattern, the size, and the pause after it.",
                              choice, 500 + 10 * k, lambda a: "", faults, f"choice {k}"))
        previous = choices[-1]["pattern"]

    person = Literal[names] if names else str
    drawing = create_model("Drawing", draw=(str, ...), people=(list[person], ...), letters=(list[Letter], ...))
    pictures = []
    for k, (moment, made) in enumerate(zip(told, choices, strict=True), 1):
        card = made["pattern"].removeprefix("words_on_") if made["pattern"].startswith("words_on_") else None

        def drawing_fault(answer, card=card):
            if not card and not answer["draw"].strip():
                return "empty drawing sentence"
            if card and not answer["letters"]:
                return "a card with no words"
            if len(answer["draw"].split()) > 45:
                return "drawing sentence over 45 words"
            return _letter_fault(answer["letters"], known)

        source = "\n".join(blocks[i] for i in moment["blocks"])
        answer = _asked(ask, "PEOPLE:\n" + "\n".join(f"- {n}: {later['people'][n]}" for n in names) +
                             f"\n\nTHE PICTURES IN TELLING ORDER:\n{telling}\n\nPICTURE {k}, pattern {made['pattern']}.\n"
                             f"ITS PART OF THE PASSAGE:\n{source}\n\n`draw`: at most 45 words, present tense, one single "
                             "image, only what can be seen. `people`: who is in it. `letters`: 0 to 3 pieces of text on "
                             "the picture, at most 60 words together, worded from the passage; shortening is allowed, new "
                             "events are not." + (" This picture is words only: leave `draw` empty." if card else ""),
                        drawing, 600 + 10 * k, drawing_fault, faults, f"drawing {k}")
        shape = _SHAPE.get(made["pattern"], "wide")
        if form == "vertical" and not card:  # pages use the size in pages_of; here the shape is all it can change
            shape = {"huge": "tall", "small": "strip"}.get(made["size"], shape)
        pictures.append({
            "n": k, "blocks": moment["blocks"], "view": made["pattern"], "card": card,
            "draw": "" if card else " ".join(answer["draw"].split()[:45]),
            "people": [] if card else list(dict.fromkeys(answer["people"])),
            "shape": shape, "size": made["size"], "letters": _trim_letters(answer["letters"]),
            "gap_after": made["pause_after"], "gap_color": "white", "gap_text": "",
        })
    plan = {"scene": scene, "version": "director", "format": form, "people": later["people"], "pictures": pictures,
            "wonder": wonder, "holdback": holdback, "order": order, "moments": moments, "faults": faults}
    if form == "page":
        small = [{"n": p["n"], "small": c["size"] == "small"} for p, c in zip(pictures, choices, strict=True)]
        plan["pages"] = pages_of(small, {p["n"] for p, c in zip(pictures, choices, strict=True) if c["size"] == "huge"})
    return plan


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenes", nargs="*", default=list(passages.SCENES))
    args = parser.parse_args(argv)
    from echotales.pipeline.llm.base import LLMRequest
    from echotales.pipeline.llm.ollama import PatientOllama

    client = PatientOllama(MODEL, num_ctx=4096, timeout=300)

    def ask(system, prompt, schema, seed):
        request = LLMRequest(stage="story_director", system=system, prompt=prompt, temperature=0.4,
                             max_tokens=1200, extra={"options": {"seed": seed}})
        return client.complete(request, schema).value.model_dump()

    try:
        for scene in args.scenes:
            path = passages.HERE / "plans" / f"{scene}.director.json"
            if path.is_file():  # the first valid run is kept
                print(f"{scene}: already directed")
                continue
            later = json.loads((passages.HERE / "plans" / f"{scene}.later.json").read_text())
            plan = run(scene, ask, later, passages.blocks_of(scene))
            path.write_text(json.dumps(plan, ensure_ascii=False, indent=1))
            print(f"{scene}: written, {len(plan['faults'])} faults", flush=True)
    finally:
        client.unload()


if __name__ == "__main__":
    main()
