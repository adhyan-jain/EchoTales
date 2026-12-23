"""Local staging pass: give each empty picture something to act, and let small things carry the peaks.

Why: RI ch1's board had 13 dialogue panels whose picture was only "clan elders speaks" or the name of the place, five
lines in a row tagged "tense" although they were nostalgic, hopeful and envious, and no insert at all. The renderer drew
what it was given: the same row of people with the same face (owner, 2026-12-22). A published manhua of the same chapter
gives each line its own gesture and cuts to a hand, an eye or a drop of blood at the turns.

The model proposes; this module decides. A staging may invent gesture and gaze, which no prose spells out, but not a
person, a number, an injury or a weapon. An insert must quote the line it is cut from. Whatever fails is dropped and the
panel stays as the director left it, with the reason in the receipts.
"""

from __future__ import annotations

import re

from echotales.pipeline.knowledge.glossary import format_rank_context
from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.llm.tasks import Task
from echotales.pipeline.render.expressions import family
from echotales.pipeline.storyboard.captions import _fact_failure, _has_name
from echotales.pipeline.storyboard.schema import Panel, Purpose, Shape, Shot, Storyboard
from pydantic import BaseModel, Field

BATCH_PANELS = 6
MAX_VISUAL_WORDS = 35
MAX_INSERT_WORDS = 22


class StagedPanel(BaseModel):
    panel_id: str
    feeling: str = ""
    visual: str = ""


class StagedInsert(BaseModel):
    panel_id: str
    quote: str
    visual: str


class StagingAnswers(BaseModel):
    panels: list[StagedPanel] = Field(default_factory=list)


class InsertAnswers(BaseModel):
    inserts: list[StagedInsert] = Field(default_factory=list)


_SYSTEM = (
    "You direct actors for a comic. For each panel listed under STAGE, read its passage and answer:\n"
    "feeling: one or two plain words for what the speaker feels in THIS line, and why it differs from the line before: "
    "nostalgic, hopeful, envious, worried, doubtful, disappointed, relieved, proud, pleading, furious... "
    "Never answer tense, serious or thoughtful: those say nothing an actor can play.\n"
    f"visual: one sentence of at most {MAX_VISUAL_WORDS} words saying what we SEE: posture, hands, gaze, and who they "
    "turn to. Only things a camera can show. No spoken words, no thoughts, no metaphors, no camera terms. Use only the "
    "people in the panel's cast. When a group speaks, show the ONE of them who speaks and how the others react. Do not "
    "add weapons, wounds or objects the passage does not mention. Answer with JSON only."
)
#: Asked on its own: sharing one call with the acting, gemma2:9b offered 2 inserts for RI ch1's 13 runs of panels.
_INSERT_SYSTEM = (
    "You choose close-ups for a comic. From the passages, pick the ONE small physical thing whose close-up would make a "
    "reader lean in: a hand, an eye, a flame, a stain, something held or worn. It must be named in a passage as really "
    "there, not in a comparison, a memory or a figure of speech.\n"
    "quote: the exact words of the passage that name it.\n"
    f"visual: at most {MAX_INSERT_WORDS} words describing only that thing: name it first, then its "
    "colour, light and movement. No names, no comparisons.\nLeave inserts empty when no passage names one. Answer with JSON only."
)

#: Things that change the story if the picture adds them. Gesture is free; these need the passage's own word.
_PLOT_OBJECTS = re.compile(
    r"\b(blood\w*|bleed\w*|wound\w*|scar\w*|corpse\w*|dead|swords?|blades?|knife|knives|dagger\w*|spears?|guns?|"
    r"arrows?|weapons?|tears?|crying|weep\w*|crown\w*|mask\w*|scrolls?|letters?|child(?:ren)?|baby)\b", re.I)
_CLICHE = re.compile(r"[^;]*\bdramatic silhouette against\b[^;]*(?:;\s*)?", re.I)
_SIMILE = re.compile(r"\b(?:like|as if|as though)\b", re.I)
#: Words that make the image model draw somebody. RI ch1's stained rock came back as a man with red legs.
_SOMEBODY = re.compile(r"\b(?:person(?!['’]s)|people|m[ae]n|wom[ae]n|boys?|girls?|figures?|he|she|his|her|him|they|their|feet|foot|"
                       r"legs?|someone|somebody)\b", re.I)
_WORD = re.compile(r"[a-z]{4,}", re.I)
_STOP = frozenset(["with", "from", "into", "that", "this", "these", "those", "their", "there", "over", "under", "upon", "while", "still", "only", "close", "closeup", "small", "slowly", "softly", "single", "against", "through", "very", "were", "have", "been", "being", "them", "they"])


def needs_staging(panel: Panel, place: str = "") -> bool:
    """Whether the picture says nothing beyond who is there and where."""
    if panel.withheld or panel.shape == Shape.TEXT_ONLY or not panel.cast:
        return False
    text = panel.visual.strip().rstrip(".").casefold()
    if _CLICHE.search(text):
        return True
    for member in panel.cast:
        text = text.replace(member.name.casefold(), " ")
    text = re.sub(r"\b(?:speaks?|speaking|talks?|says?|and|inside|in|at|the)\b", " ", text)
    if place:
        text = text.replace(re.sub(r"\b(?:and|the)\b", " ", place.casefold()), " ")
        for word in _WORD.findall(place.casefold()):
            text = text.replace(word, " ")
    return not _WORD.search(text)


def _out_of_frame(visual: str, names: set[str], instead: str) -> str:
    """The person a line is about is often not in its picture: "points at Fang Yuan" beside a cast of accusers. Drawing
    the name would add him to the crowd that is accusing him, and dropping the gesture left "besieging crowd speaks"."""
    words = {word for name in names for word in name.split() if word[:1].isupper()}
    if not words:
        return visual
    named = "(?:" + "|".join(sorted(map(re.escape, words), key=len, reverse=True)) + ")"
    return re.sub(rf"\b{named}(?:\s+{named})*\b", instead, visual)


def _nameless(visual: str, names: set[str]) -> str:
    """"Fang Yuan's palm" is a palm. A name that owns nothing here is the subject itself, so it stays and is refused."""
    visual = re.sub(r"(?<=\w)['’]s\b", "’s", visual)
    owned = _out_of_frame(re.sub(r"(\w+)’s\b", r"\1 ’s", visual), names, "\0")
    owned = owned.replace("\0 ’s", "a person’s").replace(" ’s", "’s")
    # A count nobody wrote ("5 slender fingers") is dropped with its number; the fingers are still true.
    return visual if "\0" in owned else re.sub(r"\b(?:five|ten|\d+)\s+(?=(?:\w+\s+)?fingers\b)", "", owned, flags=re.I)


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.casefold()).strip()


def staging_failure(visual: str, panel: Panel, passage: str, known_names: set[str], place: str = "") -> str:
    """'' when the staging may be drawn; otherwise the reason it may not."""
    words = len(visual.split())
    if not words or needs_staging(panel.model_copy(update={"visual": visual}), place):
        return "empty_staging"
    if words > MAX_VISUAL_WORDS:
        return f"too_long:{words}_words"
    if re.search(r"[\"“”]", visual):
        return "quotes_dialogue"
    cast = {member.name for member in panel.cast}
    # The passage may talk about someone who is not there: naming them in the visual would draw them.
    stripped = visual
    for name in cast:
        stripped = re.sub(re.escape(name), " ", stripped, flags=re.I)
    cast_words = {word.casefold() for name in cast for word in name.split()}
    others = {name for name in known_names if name not in cast
              and not {word.casefold() for word in name.split()} & cast_words}
    if _has_name(stripped, others):
        return "absent_person"
    return _invention(visual, passage, cast)


def _invention(visual: str, passage: str, names: set[str]) -> str:
    # The caption check reads "One elder turns" as a name and a number. A sentence's first capital proves nothing, and
    # "one of them" is an article here; an unknown name slipping through at a sentence start means nothing to the renderer.
    plain = re.sub(r"(?:^|(?<=[.!?;]\s))[A-Z]", lambda m: m.group().lower(), visual.strip())
    return _fact_failure(re.sub(r"\bone\b", "a", plain), passage, names) or _object_failure(visual, passage)


def _object_failure(visual: str, passage: str) -> str:
    said = passage.casefold()
    for match in _PLOT_OBJECTS.finditer(visual):
        if match.group().casefold().rstrip("s") not in said:
            return f"invented_object:{match.group().casefold()}"
    return ""


def insert_failure(insert: StagedInsert, passage: str, known_names: set[str]) -> str:
    quote = _norm(insert.quote)
    if len(quote.split()) < 2 or quote not in _norm(passage):
        return "quote_not_in_passage"
    # "Eyes like deep pools of water" must not become a picture of a pool.
    if _SIMILE.search(insert.quote):
        return "figure_of_speech"
    if not insert.visual.strip() or len(insert.visual.split()) > MAX_INSERT_WORDS:
        return "bad_length"
    if not (set(_WORD.findall(insert.visual.casefold())) - _STOP) & (set(_WORD.findall(quote)) - _STOP):
        return "not_the_quoted_thing"
    if re.search(r"[!?]", insert.visual):
        return "a_spoken_line"
    if _has_name(insert.visual, known_names):
        return "names_a_person"
    return _invention(insert.visual, passage, set())


def _insert_prompt(batch: list[Panel], passages: dict[str, str], place: str) -> str:
    rows = [f"panel_id: {panel.panel_id}\npassage: {passages[panel.panel_id]}" for panel in batch if not panel.withheld]
    return (f"Place: {place or '(unknown)'}\n\n" + "\n\n".join(rows)
            + '\n\nAnswer: {"inserts":[{"panel_id":"...","quote":"...","visual":"..."}]}')


def _prompt(
    batch: list[Panel], wanted: set[str], passages: dict[str, str], place: str,
    *, glossary: dict | None = None, chapter: float | None = None,
) -> str:
    rows = []
    for panel in batch:
        cast = ", ".join(member.name for member in panel.cast) or "(nobody)"
        rank_line = ""
        if glossary and chapter is not None:
            block = max(panel.source_blocks) if panel.source_blocks else None
            # Scoped per panel so an earlier panel in the same batch never sees a later rung.
            if ranks := format_rank_context(glossary, chapter=chapter, block=block):
                rank_line = f"\nranks: {ranks}"
        rows.append(f"panel_id: {panel.panel_id}{'  <- STAGE' if panel.panel_id in wanted else ''}\n"
                    f"cast: {cast}{rank_line}\npicture now: {panel.visual or '(none)'}\npassage: {passages[panel.panel_id]}")
    return (f"Place: {place or '(unknown)'}\n\n" + "\n\n".join(rows) + "\n\nAnswer: "
            '{"panels":[{"panel_id":"...","feeling":"...","visual":"..."}]}')


def stage_board(board: Storyboard, llm, *, source_blocks: dict[int, str], known_names: set[str],
                glossary: dict | None = None,
                ) -> tuple[Storyboard, list[dict]]:
    """A new board with acted pictures and up to one insert per run of panels, plus a receipt for every decision."""
    new = board.model_copy(deep=True)
    places = {segment.segment_id: segment.place for segment in new.segments}
    passages = {p.panel_id: " ".join(source_blocks.get(block, "") for block in p.source_blocks) for p in new.panels}
    for panel in new.panels:
        # "stands in dramatic silhouette against X; he slowly clenched his palms": the second half is the picture.
        acted = _CLICHE.sub("", panel.visual).strip()
        # RI ch1 p071 ended "then slowly clenched them, em": the board's length cut left part of a word.
        acted = re.sub(r",\s*[a-z]{1,2}$", "", acted)
        if acted and not panel.withheld:
            panel.visual = acted
    batches: list[list[Panel]] = []
    for panel in new.panels:
        if batches and batches[-1][0].segment_id == panel.segment_id and len(batches[-1]) < BATCH_PANELS:
            batches[-1].append(panel)
        else:
            batches.append([panel])
    receipts: list[dict] = []
    inserts: dict[str, Panel] = {}
    for batch in batches:
        place = places.get(batch[0].segment_id, "")
        wanted = {p.panel_id for p in batch if needs_staging(p, place)}

        def ask(prompt, schema, system, batch=batch):
            try:
                return llm.complete(Task.STAGING, prompt, schema, system=system, novel_id=board.novel_id,
                                    chapter=board.chapter).value
            except LLMError as exc:
                receipts.append({"panel_ids": [p.panel_id for p in batch], "action": "kept",
                                 "reason": f"llm_error:{type(exc).__name__}"})
                return schema()

        answers = ask(
            _prompt(batch, wanted, passages, place, glossary=glossary, chapter=board.chapter),
            StagingAnswers, _SYSTEM,
        ) if wanted else StagingAnswers()
        close_ups = ask(_insert_prompt(batch, passages, place), InsertAnswers, _INSERT_SYSTEM)
        by_id = {item.panel_id: item for item in answers.panels}
        for panel in batch:
            if panel.panel_id not in wanted:
                continue
            item = by_id.get(panel.panel_id)
            receipt = {"panel_id": panel.panel_id, "before": panel.visual, "feeling_before": panel.emotion,
                       "feeling_proposed": item.feeling if item else ""}
            present = {word for member in panel.cast for word in member.name.split()}
            absent = {name for name in known_names if not present & set(name.split())}
            visual = _out_of_frame(item.visual, absent, "someone out of frame").strip() if item else ""
            reason = "no_answer" if item is None else staging_failure(
                visual, panel, passages[panel.panel_id], known_names, place)
            if not reason:
                panel.visual = visual
            # A usable feeling survives a rejected picture: it is what stops five lines sharing one face.
            if item is not None and family(item.feeling) is not None:
                panel.emotion = item.feeling.strip()
            receipts.append({**receipt, "action": "kept" if reason else "staged", "reason": reason,
                             "proposed": item.visual if item else "", "visual": panel.visual, "feeling": panel.emotion})
        used = False
        for insert in close_ups.inserts:
            host = next((p for p in batch if p.panel_id == insert.panel_id), None)
            reason = ("unknown_panel" if host is None else "one_per_run" if used else "withheld" if host.withheld else
                      # Narration with no picture tells what always happens, or years of it: not something in this room.
                      "told_not_shown" if host.shape == Shape.TEXT_ONLY else
                      "")
            if not reason:
                # The book's own words are the safest picture when the model's embroider them ("almost bloody").
                for visual in (insert.visual, insert.quote.strip(" .,")):
                    insert = insert.model_copy(update={"visual": _nameless(visual, known_names)})
                    failure = insert_failure(insert, passages[insert.panel_id], known_names)
                    reason = reason or failure
                    if not failure:
                        reason = ""
                        break
                own_words = _nameless(insert.quote.strip(" .,"), known_names)
                # The model's words can lose what the book said of the thing; the book's own put it back.
                if not reason and insert.visual != own_words and not _SOMEBODY.search(own_words) and not insert_failure(
                        insert.model_copy(update={"visual": own_words}), passages[insert.panel_id], known_names):
                    insert = insert.model_copy(update={"visual": f"{insert.visual.strip(' .')}. {own_words}"})
            if not reason:
                used = True
                inserts[host.panel_id] = Panel(
                    panel_id=f"{host.panel_id}i", segment_id=host.segment_id, layer=host.layer, purpose=Purpose.INSERT,
                    shot=Shot.INSERT, visual=insert.visual.strip(), source_blocks=list(host.source_blocks),
                    emotion=host.emotion, beat="curiosity")
            receipts.append({"panel_id": insert.panel_id, "action": "dropped_insert" if reason else "insert",
                             "reason": reason, "quote": insert.quote, "visual": insert.visual})
    ordered: list[Panel] = []
    for panel in new.panels:
        insert = inserts.get(panel.panel_id)
        opens_scene = not ordered or ordered[-1].segment_id != panel.segment_id
        # The detail comes first and the panel that explains it second, except where a scene must first say where it is.
        ordered.extend([panel] if insert is None else [panel, insert] if opens_scene else [insert, panel])
    new.panels = ordered
    return new, receipts
