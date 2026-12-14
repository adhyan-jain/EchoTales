"""Prompt assembly for the storyboard director.

The rule text is the 11-rule grammar of docs/results/MANHWA_DIRECTING_PATTERNS.md section 3, restated as instructions a
small model can follow. Each rule is one imperative with the failure it prevents, because the same small models ignored
a long abstract style brief in the render director (HANDOFF 4.51/4.52) but kept short, concrete prohibitions.
"""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path

from echotales.pipeline.storyboard.cards import Card, Part, assemble
from echotales.pipeline.storyboard.inputs import ChapterInput, Line, RosterEntry
from echotales.pipeline.storyboard.plan_schema import LWindow

PROMPT_VERSION = "sb-8"
BEHAVIOR_VERSION = "source-fidelity-5"

SYSTEM = """You are the storyboard artist adapting a web-novel chapter into a manhwa (vertical-scroll comic). Plan the
panels for the passage by drama, not by paragraph. You know the whole novel (the cards and the MATTERS LATER list), so
direct with it: add tension and curiosity, but never a plot fact the text does not state.
Answer with one JSON object: panels, cut_lines. Refer to source text only by its exact line tag (s12), never retype it.
For example, if the passage says [b4] s12 SPEECH (Alice): Hello, use letters: [{"ref":"s12","kind":"speech"}], blocks: [4], evidence: "s12". The ref is the s-number, not the quoted words, block ID or a database ID. Each source-grounded panel must give its numeric blocks; preserve every speech line.

RULES
1. OPENING. Choose the opening from this passage's dramatic purpose. Establishing views, action, dialogue,
   reactions, and source-supported cold opens are all valid. Use cold_open only when withholding orientation
   serves the scene. Do not invent sound effects, inserts or extra panels merely to manufacture a hook.
   The shot must show the information named in shot_reason: establishing a place requires visible spatial context.
2. FIXED. The scene's layer, place, time and PRESENT list are given; do not change them. A panel may use another layer
   only for a dream, memory, lore or imagined picture inside the scene.
3. CUTS. A passage that opens with a cut preserves strict chronological order and starts with a time_place_card, a transition or an establishing panel. If the cut is a MATCH (a simultaneous visual echo like two characters gazing at the same lights), set cut_signal "match" and match_cut_anchor. Each new location gets one establishing shot before close-ups.
4. PRESENCE. Only PRESENT people go in cast. A person only talked about is never in the room: if the CARDS say they
   matter later, show them once as a referenced_inset (layer imagined, shape inset, shot medium_close, no letters, look
   from their card, invented true). Never duplicate the same character twice in one panel.
5. WITHHELD. If the text hides who someone is until a later line (see NEXT), draw only the clue: extreme_close, cast from speaker/subject if visible else empty, withheld true. The reveal is the next panel that names them.
6. DENSITY & COVERAGE. Every SETUP STORY FACT listed for this passage MUST be conveyed (dialogue, caption, or visual). Keep needed exposition as source-linked narration when the picture alone cannot convey it. Turn drawable actions and acting into visual directions when no information is lost; never apply a caption quota. Add REACTION panels showing listeners/bystanders reacting on tense/climax lines.
7. CROWDS. A crowd that speaks uses distinct individual slots (`minor_cast` if supplied): one crowd_individual panel per speaking face, never one generic clone.
8. LETTERING. letters = line tags with kind: speech (keep bubbles <= 25 words!), shout, whisper, dread, thought, memory, narration (only needed_exposition), poem, screen. Put sound words in sfx (max 3 words) and clean card text in card (no trailing comma).
9. ACTING & FRAMING. Choose expression, camera_axis (front/three_quarter/profile/back), camera_pitch
   (eye/low/high) and shot size to communicate the beat. Explain why the framing fits in shot_reason.
   Repeated framing and quiet expressions are valid for deliberate tension, continuity or subtle emotional change;
   vary shots when the narrative effect changes, rather than to satisfy a quota. Never use over-the-shoulder
   framing when cast has fewer than two distinct people.
10. SHAPES & HERO BEATS. wide for places/crowds, tall for heroes/falls/major action, diagonal for clashes, inset for asides, bleed for climax surge, text_only for cards. Mark decisive transformations/climax/iconic close-ups `is_hero_beat: true`.
11. FORESHADOW & CANON. Never physically draw a `visible=false` / `canon_uncertain` ledger prop (when canon is uncertain, do not draw it). Use `beat="foreshadow"`/`"curiosity"` only on attested clues.
12. EVIDENCE. Every invented panel is invented true and its reason starts with text:, dossier: or brief: followed by the tag or item it comes from. Invented panels carry no speech.
13. LEDGER & LOOKS. Strictly match scene LEDGER clothing colour, age_band, posture, and environment elements (tablets, incense, rain, windows) as well as CARDS looks.
Visually distinguish hypothetical, imagined or diagrammatic illustrations from factual events. Mark flashbacks and memories with their correct layer; do not depict a hypothetical outcome as a historical fact.
Visuals are plain concrete words: no style jargon, nothing the text does not state."""

PRODUCTION_SYSTEM = SYSTEM.replace(
    "You know the whole novel (the cards and the MATTERS LATER list), so\n"
    "direct with it: add tension and curiosity, but never a plot fact the text does not state.",
    "You know only the supplied passage and explicitly cited prior-source excerpts. "
    "Treat reported claims, character beliefs, memories, dreams and hypotheticals according to their wording; "
    "do not promote them to established events or reveal future information.",
)
if PRODUCTION_SYSTEM == SYSTEM:
    raise RuntimeError("production-safe disclosure instruction was not installed")


@lru_cache(maxsize=1)
def load_fewshots(path: str | None = None) -> list[dict]:
    p = Path(path) if path else _default_fewshot_path()
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _default_fewshot_path() -> Path:
    from echotales.pipeline.paths import GOLD_DIR

    return GOLD_DIR / "adaptation" / "storyboard_fewshot.jsonl"


def fewshot_digest() -> str:
    import hashlib

    return hashlib.sha1(json.dumps(load_fewshots(), sort_keys=True).encode()).hexdigest()[:10]


def render_lines(lines: list[Line]) -> str:
    out: list[str] = []
    for ln in lines:
        text = ln.text
        if ln.kind == "narration":
            out.append(f"[b{ln.block}] {ln.id} NARRATION: {text}")
        else:
            who = ln.speaker_name or "unknown speaker"
            out.append(f"[b{ln.block}] {ln.id} {ln.kind.upper()} ({who}): {text}")
    return "\n".join(out)


def _people(present: list[tuple[str, str]], referenced: list[str], fixed: bool) -> str:
    lines: list[str] = []
    head = "PRESENT in this scene (fixed)" if fixed else "PEOPLE named in this passage (decide who is physically there)"
    lines.append(head + ":")
    for name, look in present:
        lines.append(f"  - {name}" + (f": {look}" if look else ""))
    if not present:
        lines.append("  - (nobody listed; crowd and unnamed people may still appear)")
    if fixed or referenced:
        lines.append("ONLY TALKED ABOUT / not present: " + (", ".join(referenced) if referenced else "(none)"))
    return "\n".join(lines)


SCENE_SYSTEM = """You split one novel chapter into scenes. A scene is one place at one time with one set of people.
Answer with JSON: scenes, a list of {from_block, place, story_time, layer, cut_signal}, in order, the first at the first block.
Start a NEW scene only when something changes: a new place is named or reached, time jumps (hours later, that night, years
ago), the story moves to different people somewhere else (often with no marker: "at the same moment", a new character
introduced in a new setting), or a memory or dream begins. A chapter is usually 2 to 6 scenes. Do not start a scene at
every paragraph, and do not start one where the same people continue in the same place.
place is the specific spot where the action is (the temple hall, a third-floor window), not just the town or mountain.
story_time says when (that night, 500 years earlier); give each scene its own value, same as before only if nothing changed.
layer is present, past (flashback shown straight), memory, lore (narrated history), imagined or dream.
cut_signal is how the cut INTO the scene is best shown: card (a place or time caption), match (a graphic match between two
similar images) or establishing (a wide view of the new place); leave it empty for the first scene."""

PRESENCE_SYSTEM = """You read one scene of a novel and say who is physically IN the scene and who is only talked about.
Answer with JSON: present, referenced.
present: every person (or group such as "elders", "besiegers", "servants") whose body is in the place of the scene.
referenced: people who are only named, discussed, remembered, thought about or planned for, and are not in the room.
A person who is spoken about by those present is referenced, not present, even if they are the topic of the whole scene.
Scenery, weather, objects and places are not people: if nobody is in the scene yet, answer with empty lists.
A person whose name appears only inside other people's speech or thoughts, or who is described by report, is referenced.
The person whose own thoughts or memories the scene shows is present.
Use names as the text gives them. Name a group of people in lower case ("elders"). Do not invent people the text does not mention."""


def build_scene_prompt(inp: ChapterInput) -> str:
    rows = []
    for b in inp.block_ids:
        t = inp.blocks[b].strip().replace("\n", " ")
        rows.append(f"[b{b}] {t[:110]}{' ...' if len(t) > 110 else ''}")
    return "CHAPTER BLOCKS (each line is the start of one block):\n" + "\n".join(rows) + "\nOUTPUT:"


def build_presence_prompt(inp: ChapterInput, sc) -> str:  # type: ignore[no-untyped-def]
    rows = []
    for b in inp.block_ids:
        if sc.block_from <= b <= sc.block_to:
            t = inp.blocks[b].strip().replace("\n", " ")
            rows.append(t[:220] + (" ..." if len(t) > 220 else ""))
    return (
        f"SCENE: {sc.place or 'place not stated'}; {sc.story_time or 'time not stated'}.\n"
        "SCENE TEXT:\n" + "\n".join(rows) + "\nOUTPUT:"
    )


def render_example(ex: dict) -> str:
    inp = [
        "PASSAGE STARTS THE CHAPTER." if ex.get("chapter_start") else "PASSAGE CONTINUES THE CHAPTER.",
        _people([(n, lk) for n, lk in ex["present"]], ex["referenced"], fixed=True),
        "TEXT:",
        render_lines([Line(x["id"], x["block"], x["kind"], x["text"], None, x.get("speaker", "")) for x in ex["lines"]]),
    ]
    return "INPUT:\n" + "\n".join(inp) + "\nOUTPUT:\n" + json.dumps({k: v for k, v in ex["output"].items() if k != "scenes"}, ensure_ascii=False, separators=(",", ":"))


def build_prompt(
    inp: ChapterInput,
    lines: list[Line],
    roster_in_play: list[RosterEntry],
    present_names: list[str],
    referenced_names: list[str],
    *,
    chapter_start: bool,
    fixed_presence: bool,
    carry: str,
    scene_line: str = "",
    n_examples: int | None = None,
    cards: list[Card] | None = None,
    brief_block: str = "",
    context_memory: str = "",
    lookahead: str = "",
    facts_block: str = "",
    narration_directives: str = "",
    ledger_block: str = "",
    budget_tokens: int | None = None,
) -> str:
    """The window prompt as budgeted parts. With `cards` the people section is the card list (v2); without, the v1 lines.

    Priority when the budget is short (cards.assemble): few-shots go first, then lookahead and the future brief, then the
    poorer fields of low-ranked cards, then whole low-ranked cards. Rules, fixed scene line and the text never drop."""
    if n_examples is None:
        n_examples = int(os.environ.get("ECHOTALES_STORYBOARD_SHOTS", "3"))
    parts: list[Part] = []
    shots = load_fewshots()[:n_examples]
    if shots:
        ex = ["EXAMPLES (invented or public-domain text; the pattern matters, not the story):"]
        for i, e in enumerate(shots, 1):
            ex.append(f"--- example {i}\n{render_example(e)}")
        ex.append("--- now the real passage")
        parts.append(Part("\n".join(ex), priority=0, name="examples"))
    head = ["INPUT:", "PASSAGE STARTS THE CHAPTER." if chapter_start else "PASSAGE CONTINUES THE CHAPTER."]
    if scene_line:
        head.append(scene_line)
    if carry:
        head.append(f"BEFORE THIS PASSAGE: {carry}")
    parts.append(Part("\n".join(head), mandatory=True, name="head"))
    if cards is not None:
        parts.append(Part("CARDS (who is in the room, and each person's look at this point in the story):", mandatory=True, name="cards-head"))
        for c in cards:
            parts.append(Part(c.variants(), priority=10 + c.rank, name=f"card:{c.name}"))
        if not cards:
            parts.append(Part("  - (nobody listed; crowd and unnamed people may still appear)", mandatory=True, name="cards-none"))
    else:
        by_name = {r.name: r for r in roster_in_play}
        people = [(n, by_name[n].look if n in by_name else "") for n in present_names] if fixed_presence else [(r.name, r.look) for r in roster_in_play]
        parts.append(Part(_people(people, referenced_names, fixed=fixed_presence), mandatory=True, name="people"))
    if context_memory:
        parts.append(Part(context_memory, mandatory=True, name="context-memory"))
    if brief_block:
        parts.append(Part(brief_block, priority=5, name="brief"))
    if ledger_block:
        parts.append(Part(ledger_block, priority=9, name="ledger"))
    if facts_block:
        parts.append(Part(facts_block, priority=8, name="story-facts"))
    if narration_directives:
        parts.append(Part(narration_directives, priority=7, name="narration-cls"))
    parts.append(Part("TEXT:\n" + render_lines(lines), mandatory=True, name="text"))
    if lookahead:
        parts.append(Part("NEXT (not part of this passage; do not draw it, use it to know what is coming):\n" + lookahead, mandatory=True, name="lookahead"))
    parts.append(Part("OUTPUT:", mandatory=True, name="output"))
    asm = assemble(parts, budget_tokens if budget_tokens is not None else 10**9)
    last_assembly.update(dropped=asm.dropped, shrunk=asm.shrunk, tokens=asm.tokens)
    return asm.text


#: What the last `build_prompt` call had to drop or shrink; read by the director to report budget pressure per run.
last_assembly: dict = {"dropped": [], "shrunk": [], "tokens": 0}


def schema_name() -> str:
    return LWindow.__name__
