"""Small, source-scoped directing cues; these are suggestions, not story facts."""
from __future__ import annotations

import re

from echotales.pipeline.storyboard.inputs import Line
from echotales.pipeline.storyboard.schema import LetterKind, Shot, Storyboard
from echotales.pipeline.storyboard.story_grounding import _deterministic_classify_narration

# Each principle connects an evidenced treatment to a composition preference.
PRINCIPLES = {
    "actable": (Shot.CLOSE, "A closer view can make the change in expression legible."),
    "drawable": (Shot.MEDIUM, "A medium view leaves room for the physical action."),
    "abstract_mechanics": (Shot.INSERT, "An insert can focus attention on a stated mechanism."),
    "strategy": (Shot.WIDE, "A wider view can clarify relationships in a plan."),
    "parallel_cut": (Shot.WIDE, "A wider view can orient the audience after a parallel cut."),
}
_PATTERNS = {
    "abstract_mechanics": r"\b(?:mechanism|rule|system|process|formula|energy|ability)\b",
    "reported": r"\b(?:reportedly|rumou?r|according to|allegedly|it is said)\b",
    "hypothetical": r"\b(?:might|may|perhaps|suppose|if|could)\b",
    "strategy": r"\b(?:strategy|plan|tactic|ambush|coordinate)\b",
    "history": r"\b(?:history|historical|years ago|centuries ago|formerly|ancestors)\b",
    "parallel_cut": r"\b(?:meanwhile|elsewhere|simultaneously)\b",
}


def direct_context(board: Storyboard, index: int, observations: list[dict]) -> dict:
    """Use this beat and the previous beat, exposing only future boundary metadata."""
    panel = board.panels[index]
    previous = board.panels[index - 1] if index else None
    following = board.panels[index + 1] if index + 1 < len(board.panels) else None
    lines = [Line(id=str(i), block=panel.source_blocks[0] if panel.source_blocks else -1,
                  kind="narration", text=letter.text)
             for i, letter in enumerate(panel.letters) if letter.kind == LetterKind.NARRATION]
    tags = _deterministic_classify_narration(lines)
    labels = {tag.classification for tag in tags.values()}
    text = " ".join([panel.visual, *(letter.text for letter in panel.letters)])
    labels.update(name for name, pattern in _PATTERNS.items() if re.search(pattern, text, re.I))
    if (panel.cut_signal and previous and previous.segment_id != panel.segment_id
            and panel.cut_signal.lower() in {"parallel", "crosscut"}):
        labels.add("parallel_cut")
    acting_transition = bool(previous and previous.segment_id == panel.segment_id and
                             previous.emotion and panel.emotion and previous.emotion != panel.emotion)
    if acting_transition:
        labels.add("actable")
    hold = any(item.get("repeat_shot") is True or item.get("visual_hold") is True for item in observations)
    return {"labels": sorted(labels), "narration": [{"letter_index": int(key), "classification": value.classification}
                                                        for key, value in tags.items()],
            "acting_transition": acting_transition, "visual_hold": hold,
            "previous_same_scene": bool(previous and previous.segment_id == panel.segment_id),
            "next_same_scene": bool(following and following.segment_id == panel.segment_id)}


def shot_preference(context: dict, shot: Shot) -> tuple[float, list[str]]:
    reasons = [reason for label, (preferred, reason) in PRINCIPLES.items()
               if label in context["labels"] and shot == preferred]
    return 0.8 * len(reasons), reasons
