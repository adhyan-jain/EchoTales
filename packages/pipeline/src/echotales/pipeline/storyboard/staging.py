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
    inserts: list[StagedInsert] = Field(default_factory=list)


_SYSTEM = (
    "You direct actors for a comic. For each panel listed under STAGE, read its passage and answer:\n"
    "feeling: one or two plain words for what the speaker feels in THIS line (nostalgic, hopeful, envious, wary, "
    "proud, furious...). Neighbouring lines rarely feel the same.\n"
    f"visual: one sentence of at most {MAX_VISUAL_WORDS} words saying what we SEE: posture, hands, gaze, and who they "
    "turn to. Only things a camera can show. No spoken words, no thoughts, no metaphors, no camera terms. Use only the "
    "people in the panel's cast. Do not add weapons, wounds or objects the passage does not mention.\n"
    "Then choose at most ONE insert for the whole group: a small physical thing named in a passage (a hand, an eye, a "
    "flame, a stain) whose close-up makes the reader lean in at a turning point. quote: the exact words of the passage "
    f"that name it. visual: at most {MAX_INSERT_WORDS} words describing only that thing. Leave inserts empty if no "
    "passage names one. Never choose a figure of speech. Answer with JSON only."
)

#: Things that change the story if the picture adds them. Gesture is free; these need the passage's own word.
_PLOT_OBJECTS = re.compile(
    r"\b(blood\w*|bleed\w*|wound\w*|scar\w*|corpse\w*|dead|swords?|blades?|knife|knives|dagger\w*|spears?|guns?|"
    r"arrows?|weapons?|tears?|crying|weep\w*|crown\w*|mask\w*|scrolls?|letters?|child(?:ren)?|baby)\b", re.I)
_CLICHE = re.compile(r"\bdramatic silhouette against\b", re.I)
_SIMILE = re.compile(r"\b(?:like|as if|as though)\b", re.I)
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
    if _has_name(insert.visual, known_names):
        return "names_a_person"
    return _invention(insert.visual, passage, set())


def _prompt(batch: list[Panel], wanted: set[str], passages: dict[str, str], place: str) -> str:
    rows = []
    for panel in batch:
        cast = ", ".join(member.name for member in panel.cast) or "(nobody)"
        rows.append(f"panel_id: {panel.panel_id}{'  <- STAGE' if panel.panel_id in wanted else ''}\n"
                    f"cast: {cast}\npicture now: {panel.visual or '(none)'}\npassage: {passages[panel.panel_id]}")
    return (f"Place: {place or '(unknown)'}\n\n" + "\n\n".join(rows) + "\n\nAnswer: "
            '{"panels":[{"panel_id":"...","feeling":"...","visual":"..."}],'
            '"inserts":[{"panel_id":"...","quote":"...","visual":"..."}]}')


def stage_board(board: Storyboard, llm, *, source_blocks: dict[int, str], known_names: set[str]
                ) -> tuple[Storyboard, list[dict]]:
    """A new board with acted pictures and up to one insert per run of panels, plus a receipt for every decision."""
    new = board.model_copy(deep=True)
    places = {segment.segment_id: segment.place for segment in new.segments}
    passages = {p.panel_id: " ".join(source_blocks.get(block, "") for block in p.source_blocks) for p in new.panels}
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
        try:
            answers = llm.complete(Task.STAGING, _prompt(batch, wanted, passages, place), StagingAnswers,
                                   system=_SYSTEM, novel_id=board.novel_id, chapter=board.chapter).value
        except LLMError as exc:
            receipts.append({"panel_ids": [p.panel_id for p in batch], "action": "kept",
                             "reason": f"llm_error:{type(exc).__name__}"})
            continue
        by_id = {item.panel_id: item for item in answers.panels}
        for panel in batch:
            if panel.panel_id not in wanted:
                continue
            item = by_id.get(panel.panel_id)
            receipt = {"panel_id": panel.panel_id, "before": panel.visual, "feeling_before": panel.emotion}
            reason = "no_answer" if item is None else staging_failure(
                item.visual, panel, passages[panel.panel_id], known_names, place)
            if not reason:
                panel.visual = item.visual.strip()
            # A usable feeling survives a rejected picture: it is what stops five lines sharing one face.
            if item is not None and family(item.feeling) is not None:
                panel.emotion = item.feeling.strip()
            receipts.append({**receipt, "action": "kept" if reason else "staged", "reason": reason,
                             "proposed": item.visual if item else "", "visual": panel.visual, "feeling": panel.emotion})
        used = False
        for insert in answers.inserts:
            host = next((p for p in batch if p.panel_id == insert.panel_id), None)
            reason = ("unknown_panel" if host is None else "one_per_run" if used else "withheld" if host.withheld else
                      insert_failure(insert, passages[insert.panel_id], known_names))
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
