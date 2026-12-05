"""Breakdown `tone` -> the voice stage: an EARS emotion and intensity per line, Turbo style tags, an exaggeration cap.

Why: `Utterance.tone` (free text, 102 distinct values in the gold breakdowns) was read by nothing in the voice path, and
J A3 counted 39 of 237 audio labels as tone ignored. The reader's per-line emotion (`reader/delivery_pass.py`) stays the
first source; this fills the lines it left neutral. The lexicon is root words, not a classifier: it maps 102 of 102
distinct gold tones, but it was written looking at those same 102, so that is coverage and not held-out accuracy
(data/diagnostic/G_audio_results.md, G4). An unknown tone is neutral, never guessed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from echotales.core.models import Span
from echotales.pipeline.reader.quotes import quote_starts

_TONE_ROOTS: list[tuple[str, int, tuple[str, ...]]] = [
    ("anger", 3, ("furious", "enraged", "livid", "hostile", "threatening", "condemning", "unforgiving", "accusatory")),
    ("anger", 2, ("indignant", "angry", "exasperated", "icy", "scornful", "disdainful", "scoffing", "stern", "strict")),
    ("anger", 1, ("firm", "commanding", "pressuring", "dismissive", "cold", "warning", "emphatic")),
    ("distress", 3, ("desperate", "horrified", "alarmed", "stammering", "panicked", "terrified")),
    ("fear", 2, ("fearful", "dread", "afraid", "frightened", "ominous")),
    ("fear", 1, ("worried", "troubled", "concerned", "timid", "anxious", "nervous")),
    ("amazement", 3, ("shocked", "stunned", "awestruck", "amazed", "incredulous", "disbelief")),
    ("amazement", 2, ("surprised", "awed", "enlightened", "impressed", "admiring", "thrilled")),
    ("sadness", 2, ("grieving", "mournful", "sorrowful", "sad", "wistful", "nostalgic", "reminiscent")),
    ("amusement", 2, ("amused", "playful", "teasing", "joyous", "excited", "enthusiastic", "mock")),
    ("contentment", 1, ("hopeful", "upbeat", "eager", "encouraging", "approving", "earnest", "agreeable", "relaxed")),
    ("whisper", 1, ("hushed", "whispering", "furtive")),
    ("interest", 1, ("curious", "inquisitive", "probing", "skeptical", "doubtful", "suspicious", "confused", "speculative")),
    ("serenity", 1, ("calm", "serene", "composed", "reflective", "solemn", "grave", "measured", "regal", "cool")),
]
_NEUTRAL_ROOTS = (
    "respectful", "deferential", "polite", "formal", "authoritative", "businesslike", "direct", "terse", "attentive",
    "instructive", "explanatory", "analytical", "matter", "editorial", "decisive", "determined", "enigmatic", "persuasive",
    "calculating", "feigned",
)


def tone_to_emotion(tone: str | None) -> tuple[str, int, str | None]:
    """(EARS emotion, intensity 1-3, matched root). Unknown or empty tones are ('neutral', 1, None), never guessed."""
    if not tone:
        return "neutral", 1, None
    words = re.findall(r"[a-z]+", tone.lower())
    for emotion, level, roots in _TONE_ROOTS:
        for w in words:
            if w in roots:
                return emotion, level, w
    for w in words:
        if w in _NEUTRAL_ROOTS:
            return "neutral", 1, w
    return "neutral", 1, None


#: Chatterbox Turbo ignores exaggeration and cfg_weight; its emotion levers are these style tokens (and the reference
#: clip). Only tokens in the weights' `added_tokens.json` are listed (`engine.TURBO_TAGS` checks again at synthesis).
_STYLE_TAG: dict[str, str] = {
    "anger": "[angry]", "fear": "[fear]", "distress": "[fear]", "amazement": "[surprised]", "amusement": "[happy]",
    "contentment": "[happy]", "whisper": "[whispering]", "sadness": "[crying]", "disgust": "[sarcastic]",
}

#: Non-verbal tags by the tone word that asks for them. [sob] and [scream] are not Turbo tokens and were read aloud 2 of
#: 2 (G audit), so they are not here. Only [laugh] has audible evidence (n=3); the rest are kept because none was spoken.
_NONVERBAL: dict[str, str] = {
    "laughing": "[laugh]", "laughs": "[laugh]", "laughter": "[laugh]", "chuckling": "[chuckle]", "chuckles": "[chuckle]",
    "sighing": "[sigh]", "sighs": "[sigh]", "gasping": "[gasp]", "gasps": "[gasp]",
}


def turbo_style_tag(emotion: str, intensity: int) -> str:
    """Empty when the emotion has no token or the intensity is too low to justify one (a weak tone must not overact)."""
    if emotion == "sadness" and intensity < 3:
        return ""
    return _STYLE_TAG.get(emotion, "") if intensity >= 2 or emotion == "whisper" else ""


def nonverbal_tag(tone: str | None) -> str:
    return next((_NONVERBAL[w] for w in re.findall(r"[a-z]+", (tone or "").lower()) if w in _NONVERBAL), "")


#: Highest `exaggeration` handed to the original model. The tone-driven dials reached 1.0 and 11 of 30 lines clipped
#: against 3 of 30 with flat dials (G2). 0.85 is a first value, not a measured optimum: the sweep was not run.
MAX_EXAGGERATION = 0.85


def cap_exaggeration(value: float) -> float:
    return min(value, MAX_EXAGGERATION)


def line_tones(directory: Path | str, novel_id: str, chapter: float) -> dict[str, str]:
    """`{block.q: tone}` for one chapter from every scene breakdown JSON in `directory` that names this novel and
    chapter. A missing directory or an unreadable file contributes nothing: tone is an enrichment, not a gate."""
    out: dict[str, str] = {}
    root = Path(directory)
    if not root.is_dir():
        return out
    for path in sorted(root.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("novel_id") != novel_id or float(data.get("chapter", -1)) != float(chapter):
            continue
        for u in data.get("utterances") or []:
            if u.get("line_id") and u.get("tone"):
                out[str(u["line_id"])] = str(u["tone"])
    return out


def span_tones(directory: Path | str, novel_id: str, chapter: float, blocks: dict[int, str], spans: list[Span]) -> dict[str, str]:
    """`{span id: tone}`, joining the breakdown's `block.q` ids to spans the way the reader passes do (quote start
    offset inside the block)."""
    tones = line_tones(directory, novel_id, chapter)
    if not tones:
        return {}
    out: dict[str, str] = {}
    for tag, text in tones.items():
        block_s, _, q_s = tag.partition(".")
        if not (block_s.isdigit() and q_s.isdigit()):
            continue
        starts = quote_starts(blocks.get(int(block_s), ""))
        q = int(q_s)
        if q >= len(starts):
            continue
        span = next((s for s in spans if s.block_index == int(block_s) and s.start <= starts[q] < s.end), None)
        if span is not None:
            out[span.id] = text
    return out


def span_emotions_from_tones(
    directory: Path | str, novel_id: str, chapter: float, blocks: dict[int, str], spans: list[Span]
) -> dict[str, tuple[str, int]]:
    """Non-neutral `(emotion, intensity)` per span, from the breakdown tones."""
    out: dict[str, tuple[str, int]] = {}
    for span_id, text in span_tones(directory, novel_id, chapter, blocks, spans).items():
        emotion, level, _ = tone_to_emotion(text)
        if emotion != "neutral":
            out[span_id] = (emotion, level)
    return out
