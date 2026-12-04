"""K1: evidence-backed genre profile induced from a novel's own text (diagnostic only; no GPU, no ollama here).

Why: the pipeline's genre handling was hand-written per novel (WorldBible constants in world_director.py), which
cannot generalise to a text the author has never seen. A profile is induced by an injected LLM callable and every
field must carry short verbatim quotes from the excerpts, so a field with no evidence is rejected rather than
filled with a plausible default. No genre vocabulary lives in this module: genre labels are free text taken from
the model's reading of the excerpts (tests assert the source holds no genre word lists).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence

from pydantic import BaseModel, Field, ValidationError, field_validator

MAX_QUOTE = 40
SCHEMA_VERSION = "k1.0"


def _norm(s: str) -> str:
    return (
        re.sub(r"\s+", " ", s.replace("’", "'").replace("“", '"').replace("”", '"')).strip().lower()
    )


class Claim(BaseModel):
    """A free-text value plus the verbatim quotes that justify it."""

    value: str
    evidence: list[str] = Field(default_factory=list)

    @field_validator("evidence")
    @classmethod
    def _short(cls, v: list[str]) -> list[str]:
        for q in v:
            if len(q) > MAX_QUOTE:
                raise ValueError(f"evidence quote over {MAX_QUOTE} chars: {q!r}")
        return v


class GenreWeight(Claim):
    weight: float = Field(ge=0.0, le=1.0)


class LeakTerm(BaseModel):
    """A term that would be out of place in this world. `contrast_evidence` is the in-text quote that sets the world."""

    term: str
    reason: str
    contrast_evidence: list[str] = Field(default_factory=list)

    @field_validator("contrast_evidence")
    @classmethod
    def _short(cls, v: list[str]) -> list[str]:
        for q in v:
            if len(q) > MAX_QUOTE:
                raise ValueError(f"evidence quote over {MAX_QUOTE} chars: {q!r}")
        return v


class VisualStyle(BaseModel):
    line_weight: Claim
    shading: Claim
    palette: Claim
    lighting_mood: Claim
    format_convention: Claim  # manga (paged, right-to-left, screentone) vs manhwa/webtoon (vertical strip) vs other


class ShotGrammar(BaseModel):
    typical_shots: Claim
    pacing: Claim


class Lettering(BaseModel):
    balloon_style: Claim
    sfx_style: Claim


class VoiceMusic(BaseModel):
    voice_direction: Claim
    music_direction: Claim


class GenreProfile(BaseModel):
    schema_version: str = SCHEMA_VERSION
    novel_id: str
    induced_by: str = ""
    genres: list[GenreWeight]
    world_bible_link: str = (
        ""  # a world_id or path; the profile does not duplicate WorldBible fields
    )
    visual_style: VisualStyle
    shot_grammar: ShotGrammar
    lettering_sfx: Lettering
    voice_music: VoiceMusic
    leak_list: list[LeakTerm]
    notes: str = ""


def _claims(p: GenreProfile) -> list[tuple[str, Claim]]:
    out: list[tuple[str, Claim]] = [(f"genres[{i}]", g) for i, g in enumerate(p.genres)]
    for grp in ("visual_style", "shot_grammar", "lettering_sfx", "voice_music"):
        for name, c in getattr(p, grp).__dict__.items():
            out.append((f"{grp}.{name}", c))
    return out


def validate_profile(p: GenreProfile, excerpts: Sequence[str] | None = None) -> list[str]:
    """Return rule violations (empty = accepted). With `excerpts`, every quote must occur verbatim in them."""
    errs: list[str] = []
    hay = _norm("\n".join(excerpts)) if excerpts is not None else None

    def check_quotes(path: str, quotes: list[str]) -> None:
        good = [q for q in quotes if q.strip()]
        if not good:
            errs.append(f"{path}: no evidence quote")
        for q in good:
            if hay is not None and _norm(q) not in hay:
                errs.append(f"{path}: quote not found in excerpts: {q!r}")

    for path, c in _claims(p):
        if not c.value.strip():
            errs.append(f"{path}: empty value")
        check_quotes(path, c.evidence)
    if not p.genres:
        errs.append("genres: empty")
    elif abs(sum(g.weight for g in p.genres) - 1.0) > 0.05:
        errs.append(f"genres: weights sum to {sum(g.weight for g in p.genres):.2f}, expected 1.0")
    for i, lt in enumerate(p.leak_list):
        if not lt.term.strip() or not lt.reason.strip():
            errs.append(f"leak_list[{i}]: term/reason empty")
        check_quotes(f"leak_list[{i}]({lt.term})", lt.contrast_evidence)
    # Why: a leak term copied verbatim from the excerpts would be in-world, so listing it would ban the novel's own
    # vocabulary (the failure a hand-written per-novel list produces).
    if hay is not None:
        for i, lt in enumerate(p.leak_list):
            if re.search(rf"\b{re.escape(_norm(lt.term))}\b", hay):
                errs.append(
                    f"leak_list[{i}]: term {lt.term!r} occurs in the source text, so it is in-world"
                )
    return errs


class ProfileRejected(ValueError):
    pass


PROMPT = """You induce a GenreProfile for an adaptation pipeline from the excerpts below. Use ONLY the excerpts.
Return one JSON object with keys: novel_id, genres[{{value, weight, evidence}}] (blend, weights sum to 1),
world_bible_link, visual_style{{line_weight, shading, palette, lighting_mood, format_convention}},
shot_grammar{{typical_shots, pacing}}, lettering_sfx{{balloon_style, sfx_style}},
voice_music{{voice_direction, music_direction}}, leak_list[{{term, reason, contrast_evidence}}], notes.
Every {{value, evidence}} claim needs 1-3 evidence quotes copied VERBATIM from the excerpts, each at most {mq}
characters. Leak terms are things that would be anachronistic or out of genre for THIS world and must NOT occur
in the excerpts; contrast_evidence is the quote that fixes the setting. Do not invent a field you cannot quote.
{feedback}
EXCERPTS:
{excerpts}
"""


def _extract_json(raw: str) -> dict:
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        raise ProfileRejected("no JSON object in model output")
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError as e:
        raise ProfileRejected(f"bad JSON: {e}") from e


def induce(
    text_excerpts: Sequence[str],
    llm_call: Callable[[str], str],
    novel_id: str = "unknown",
    induced_by: str = "",
    max_attempts: int = 2,
) -> GenreProfile:
    """Ask `llm_call(prompt) -> str` for a profile; reject and re-ask with the violations until valid."""
    feedback = ""
    last: list[str] = []
    for _ in range(max_attempts):
        prompt = PROMPT.format(mq=MAX_QUOTE, feedback=feedback, excerpts="\n".join(text_excerpts))
        try:
            data = _extract_json(llm_call(prompt))
            data.setdefault("novel_id", novel_id)
            data["induced_by"] = induced_by
            prof = GenreProfile.model_validate(data)
            last = validate_profile(prof, text_excerpts)
            if not last:
                return prof
        except (ProfileRejected, ValidationError) as e:
            last = [str(e)[:300]]
        feedback = "A previous answer was rejected for: " + "; ".join(last[:8]) + "\n"
    raise ProfileRejected("; ".join(last))
