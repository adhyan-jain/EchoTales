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
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, field_validator

MAX_QUOTE = 40
SCHEMA_VERSION = "k1.0"

_STYLE_LEAD_FORBIDDEN_RE = re.compile(
    r"\b(?:"
    r"blood|bloody|bloodstained|bleeding|wound|wounded|wounds|torn|tattered|ripped|shredded|"
    r"dying|dead|death|corpse|injured|injury|scar|scarred|bruise|bruised|"
    r"robes?|cloth|armou?r|"
    r"dusk|sunset|sunrise|dawn|night|midnight|rain|rainy|moon|moonlight|lamps?|prologue|after|afterglow"
    r")\b",
    re.I,
)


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


TECH_LEVELS = (
    "pre_industrial",
    "early_industrial_steam",
    "late_industrial_electric",
    "modern_digital",
    "futuristic",
)
TechLevel = Literal[
    "pre_industrial",
    "early_industrial_steam",
    "late_industrial_electric",
    "modern_digital",
    "futuristic",
]
WORLD_SETTING_LIST_FIELDS = (
    "light_sources",
    "everyday_objects",
    "dress",
    "architecture",
    "transport",
)


class WorldSetting(BaseModel):
    tech_level: TechLevel = "pre_industrial"
    supernatural_or_magic: bool
    real_world_analogue: Claim
    tech_artifacts: list[Claim] = Field(default_factory=list)
    light_sources: list[Claim] = Field(default_factory=list)
    everyday_objects: list[Claim] = Field(default_factory=list)
    dress: list[Claim] = Field(default_factory=list)
    architecture: list[Claim] = Field(default_factory=list)
    transport: list[Claim] = Field(default_factory=list)
    absent_things: list[str] = Field(default_factory=list)


# Genre-neutral artifact -> tech_level table (generic technology nouns only, ordered high->low for specificity).
ARTIFACT_TIER_RULES: tuple[tuple[TechLevel, tuple[str, ...]], ...] = (
    (
        "futuristic",
        (
            "spaceship", "starship", "hyperdrive", "warp drive", "laser gun", "laser rifle",
            "plasma", "hologram", "android", "cyborg", "cybernetic", "hovercar", "mecha", "force field",
        ),
    ),
    (
        "modern_digital",
        (
            "smartphone", "cellphone", "mobile phone", "computer", "laptop", "tablet",
            "internet", "website", "email", "wifi", "subway", "metro", "television",
            "airplane", "jet", "plastic", "fluorescent", "digital", "monitor", "elevator", "skyscraper",
        ),
    ),
    (
        "late_industrial_electric",
        (
            "electric light", "electric lamp", "incandescent", "light bulb", "lightbulb",
            "electric", "electricity", "telephone", "telegraph", "telegram", "radio",
            "automobile", "motorcar", "gramophone", "phonograph", "typewriter", "camera", "photograph",
            "hydraulic",
        ),
    ),
    (
        "early_industrial_steam",
        (
            "steam engine", "steamship", "steamboat", "locomotive", "railway", "railroad",
            "train", "factory", "smokestack", "gas lamp", "gas lantern", "gas streetlamp", "coal gas",
            "gas-flare", "gas flare", "kerosene lamp", "pocket watch", "pocket-watch", "pocket timepiece",
            "revolver", "pistol", "handgun", "shotgun", "rifle", "fountain pen",
            "printing press", "newspaper", "mechanical pipe", "trackless carriage", "steam", "boiler", "clockwork",
        ),
    ),
    (
        "pre_industrial",
        (
            "oil lamp", "candle", "torch", "hearth", "fireplace", "sword", "spear",
            "bow", "arrow", "dagger", "shield", "armor", "horse", "carriage",
            "wagon", "cart", "wooden boat", "quill", "parchment", "scroll",
        ),
    ),
)

_ARTIFACT_PATTERNS: tuple[tuple[TechLevel, re.Pattern[str]], ...] = tuple(
    (
        tier,
        re.compile(r"\b(?:" + "|".join(re.escape(term) for term in terms) + r")s?\b", re.I),
    )
    for tier, terms in ARTIFACT_TIER_RULES
)


def infer_tech_level_from_artifacts(ws: WorldSetting) -> TechLevel:
    """Map evidenced technology artifacts to a tech_level using evidence-weighted dominant tier."""
    scores: dict[TechLevel, int] = {t: 0 for t in TECH_LEVELS}
    distinct: dict[TechLevel, int] = {t: 0 for t in TECH_LEVELS}
    # Prefer tech_artifacts; include light_sources, transport, everyday_objects as supporting evidence.
    weighted_sources: list[tuple[int, Claim]] = [
        *((2, c) for c in ws.tech_artifacts),
        *((1, c) for c in (*ws.light_sources, *ws.transport, *ws.everyday_objects)),
    ]
    for src_mult, claim in weighted_sources:
        text = claim.value.strip()
        if not text:
            continue
        weight = max(1, len([q for q in claim.evidence if q.strip()])) * src_mult
        matched_tier: TechLevel | None = None
        for tier, pat in _ARTIFACT_PATTERNS:
            if pat.search(text):
                matched_tier = tier
                break
        if matched_tier is not None:
            scores[matched_tier] += weight
            distinct[matched_tier] += 1

    # Post-pre_industrial tiers compete by evidence weight; timeless pre-industrial items
    # (candles, horses) coexist in later eras. A single rare higher-tier mention (distinct <= 1
    # when pre_industrial is strongly evidenced) cannot override pre_industrial.
    higher_tiers = [t for t in TECH_LEVELS if t != "pre_industrial" and scores[t] > 0]
    if not higher_tiers:
        return "pre_industrial"
    best_higher = max(higher_tiers, key=lambda t: (scores[t], distinct[t], -TECH_LEVELS.index(t)))
    if distinct[best_higher] == 1 and scores["pre_industrial"] >= scores[best_higher]:
        return "pre_industrial"
    return best_higher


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
    world_setting: WorldSetting | None = None
    notes: str = ""


def _claims(p: GenreProfile) -> list[tuple[str, Claim]]:
    out: list[tuple[str, Claim]] = [(f"genres[{i}]", g) for i, g in enumerate(p.genres)]
    for grp in ("visual_style", "shot_grammar", "lettering_sfx", "voice_music"):
        for name, c in getattr(p, grp).__dict__.items():
            out.append((f"{grp}.{name}", c))
    return out


def _check_quotes(errs: list[str], hay: str | None, path: str, quotes: list[str]) -> None:
    good = [q for q in quotes if q.strip()]
    if not good:
        errs.append(f"{path}: no evidence quote")
    for q in good:
        if hay is not None and _norm(q) not in hay:
            errs.append(f"{path}: quote not found in excerpts: {q!r}")


def _check_genres(errs: list[str], hay: str | None, genres: list[GenreWeight]) -> None:
    for i, g in enumerate(genres):
        if not g.value.strip():
            errs.append(f"genres[{i}]: empty value")
        _check_quotes(errs, hay, f"genres[{i}]", g.evidence)
    if not genres:
        errs.append("genres: empty")
    elif abs(sum(g.weight for g in genres) - 1.0) > 0.05:
        errs.append(f"genres: weights sum to {sum(g.weight for g in genres):.2f}, expected 1.0")


def _check_leaks(errs: list[str], hay: str | None, leaks: list[LeakTerm]) -> None:
    for i, lt in enumerate(leaks):
        if not lt.term.strip() or not lt.reason.strip():
            errs.append(f"leak_list[{i}]: term/reason empty")
        _check_quotes(errs, hay, f"leak_list[{i}]({lt.term})", lt.contrast_evidence)
    # Why: a leak term copied verbatim from the excerpts would be in-world, so listing it would ban the novel's own
    # vocabulary (the failure a hand-written per-novel list produces).
    if hay is not None:
        for i, lt in enumerate(leaks):
            if lt.term.strip() and re.search(rf"\b{re.escape(_norm(lt.term))}\b", hay):
                errs.append(
                    f"leak_list[{i}]: term {lt.term!r} occurs in the source text, so it is in-world"
                )


def validate_profile(
    p: GenreProfile, excerpts: Sequence[str] | None = None, *, check_style_lead: bool = True
) -> list[str]:
    """Return rule violations (empty = accepted). With `excerpts`, every quote must occur verbatim in them."""
    errs: list[str] = []
    hay = _norm("\n".join(excerpts)) if excerpts is not None else None
    for path, c in _claims(p):
        if path.startswith("genres["):
            continue  # genres are checked once, with their weights, below
        if not c.value.strip():
            errs.append(f"{path}: empty value")
        _check_quotes(errs, hay, path, c.evidence)
    if check_style_lead:
        for field_name in ("line_weight", "shading", "palette", "lighting_mood"):
            val = getattr(p.visual_style, field_name).value
            if m := _STYLE_LEAD_FORBIDDEN_RE.search(val):
                errs.append(
                    f"visual_style.{field_name}: style_lead must describe rendering technique only, found {m.group(0)!r}"
                )
    _check_genres(errs, hay, p.genres)
    _check_leaks(errs, hay, p.leak_list)
    if p.world_setting is not None:
        errs.extend(validate_part("world_setting", p.world_setting, excerpts))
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


# ---- K1 split (D71) ----------------------------------------------------------------------------------------------
# Why: the single-call schema (13 claims plus leak list) overran a 4096 window and a local 8-9B planner produced 0/4
# valid profiles (K1_local_analysis.json: 11 model_type and 2-3 list_type schema errors each). Six small calls at ctx
# 8192, each with its own validator and retry, localise a failure to one part instead of discarding the whole profile.
# No hosted model is involved: the caller injects a local `llm_call`.

PARTS = ("world", "visual_style", "shot_grammar", "lettering_sfx", "voice_music", "leak_list")
ALL_PARTS = (*PARTS, "world_setting")


class WorldPart(BaseModel):
    genres: list[GenreWeight]
    world_bible_link: str = ""


class LeakPart(BaseModel):
    leak_list: list[LeakTerm]


PART_MODELS: dict[str, type[BaseModel]] = {
    "world": WorldPart,
    "visual_style": VisualStyle,
    "shot_grammar": ShotGrammar,
    "lettering_sfx": Lettering,
    "voice_music": VoiceMusic,
    "leak_list": LeakPart,
    "world_setting": WorldSetting,
}

_CLAIM = "{value, evidence}"
PART_SPEC = {
    "world": (
        'genres: a list of {value, weight, evidence} (the genre blend, weights sum to 1), world_bible_link: ""',
        "Name the genres as you read them from the excerpts.",
    ),
    "visual_style": (
        f"line_weight, shading, palette, lighting_mood, format_convention, each {_CLAIM}",
        "format_convention: paged manga, vertical webtoon, or other.",
    ),
    "shot_grammar": (
        f"typical_shots, pacing, each {_CLAIM}",
        "Which camera framings and what rhythm of beats the scenes call for.",
    ),
    "lettering_sfx": (
        f"balloon_style, sfx_style, each {_CLAIM}",
        "How speech, thought and sound effects would be lettered for this text.",
    ),
    "voice_music": (
        f"voice_direction, music_direction, each {_CLAIM}",
        "How the narration and speech should sound, and what score fits.",
    ),
    "leak_list": (
        "leak_list: a list of {term, reason, contrast_evidence}",
        "Terms that would be anachronistic or out of genre for THIS world. A term must NOT occur in the excerpts; "
        "contrast_evidence quotes the line that fixes the setting.",
    ),
    "world_setting": (
        "supernatural_or_magic (bool), "
        f"real_world_analogue ({_CLAIM}), "
        f"tech_artifacts, light_sources, everyday_objects, dress, architecture, transport (each a list of 1-5 {_CLAIM}), "
        "absent_things (list of strings)",
        "Infer the world's material culture and concrete technology artifacts from the excerpts. "
        "real_world_analogue gives the closest historical place and era with evidence. "
        "tech_artifacts lists 1-5 concrete technology, weapon, lighting, communication, or vehicle artifacts explicitly present in the excerpts "
        "(e.g. sword, oil lamp, gas lamp, steam engine, revolver, telegraph, electric light, smartphone, subway). "
        "For light_sources, everyday_objects, dress, architecture, and transport, extract 1-5 short noun phrases each with evidence (do not leave them empty). "
        "absent_things lists things this world clearly does not have.",
    ),
}

PART_PROMPT = """PART: {name}
You fill one part of a GenreProfile for an adaptation pipeline. Use ONLY the excerpts below.
Return one JSON object with exactly these keys: {keys}
{hint}
Every {{value, evidence}} claim needs 1-3 evidence quotes copied VERBATIM from the excerpts. Each quote is 3 to 8 words
(under {mq} characters): copy a short phrase, never a whole sentence. Each value is a single string, never a list.
Do not invent a field you cannot quote.
{feedback}
EXCERPTS:
{excerpts}
"""

CANDIDATE_PART_PROMPT = """PART: {name}
You fill one part of a GenreProfile for an adaptation pipeline. Use ONLY the excerpts below.
Return one JSON object with exactly these keys: {keys}
{hint}
For every evidence (or contrast_evidence) list, cite 1-3 candidate IDs from CANDIDATES below (for example ["Q1", "Q4"])
instead of typing quotes yourself. Each value is a single string, never a list. Do not invent a field you cannot support.
{feedback}
CANDIDATES:
{candidates}

EXCERPTS:
{excerpts}
"""

_CAND_ID_RE = re.compile(r"^\s*\[?\s*[Qq]?(\d+)\s*\]?(?:\s*[:\-].*)?$")


def extract_candidates(
    text_excerpts: Sequence[str],
    max_candidates: int = 60,
    min_words: int = 3,
    max_words: int = 8,
) -> list[str]:
    """Extract verbatim 3-8 word candidate quotes (<= MAX_QUOTE chars) by sentence/clause splitting."""
    all_cands: list[str] = []
    seen: set[str] = set()

    def _add(phrase: str) -> None:
        key = _norm(phrase)
        if key and key not in seen:
            seen.add(key)
            all_cands.append(phrase)

    for block in text_excerpts:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", block):
            sent = sent.strip()
            if not sent:
                continue
            for clause in re.split(r"[;:,—–]+|--", sent):
                words = list(re.finditer(r"\S+", clause))
                if len(words) < min_words:
                    continue
                i = 0
                while i + min_words <= len(words):
                    best_end = None
                    for end in range(min(i + max_words, len(words)), i + min_words - 1, -1):
                        cand = clause[words[i].start() : words[end - 1].end()]
                        if len(cand) <= MAX_QUOTE:
                            best_end = end
                            _add(cand)
                            break
                    i = best_end if best_end is not None else i + 1

    if max_candidates > 0 and len(all_cands) > max_candidates:
        return [all_cands[int(i * len(all_cands) / max_candidates)] for i in range(max_candidates)]
    return all_cands


def format_candidates(candidates: Sequence[str]) -> str:
    return "\n".join(f"Q{i + 1}: {q}" for i, q in enumerate(candidates))


def resolve_candidate_ids(node, candidates: Sequence[str]) -> tuple[object, list[str]]:
    """Replace candidate IDs in `evidence` / `contrast_evidence` lists with exact candidate text."""
    errs: list[str] = []

    def _resolve_item(item) -> str | None:
        if isinstance(item, int) and not isinstance(item, bool):
            idx = item
        elif isinstance(item, str):
            m = _CAND_ID_RE.match(item)
            if not m:
                errs.append(f"invalid candidate id {item!r}")
                return None
            idx = int(m.group(1))
        else:
            errs.append(f"invalid candidate id {item!r}")
            return None
        if 1 <= idx <= len(candidates):
            return candidates[idx - 1]
        errs.append(f"unknown candidate id {item!r} (valid: Q1..Q{len(candidates)})")
        return None

    def _walk(val):
        if isinstance(val, list):
            return [_walk(x) for x in val]
        if not isinstance(val, dict):
            return val
        out = {}
        for k, v in val.items():
            if k in ("evidence", "contrast_evidence") and isinstance(v, list):
                resolved = []
                for item in v:
                    q = _resolve_item(item)
                    if q is not None:
                        resolved.append(q)
                out[k] = resolved
            else:
                out[k] = _walk(v)
        return out

    return _walk(node), errs


def part_prompt(
    name: str,
    excerpts: str,
    feedback: str,
    candidates: Sequence[str] | None = None,
) -> str:
    keys, hint = PART_SPEC[name]
    if candidates is not None:
        return CANDIDATE_PART_PROMPT.format(
            name=name,
            keys=keys,
            hint=hint,
            feedback=feedback,
            candidates=format_candidates(candidates),
            excerpts=excerpts,
        )
    return PART_PROMPT.format(name=name, keys=keys, hint=hint, mq=MAX_QUOTE, feedback=feedback, excerpts=excerpts)


def parse_part(name: str, data: dict) -> BaseModel:
    """Validate the shape of one part; a model that wraps the fragment in its own part name is tolerated."""
    if set(data) == {name} and isinstance(data[name], dict):
        data = data[name]
    obj = PART_MODELS[name].model_validate(data)
    if name == "world_setting":
        ws: WorldSetting = obj  # type: ignore[assignment]
        if "tech_level" not in data or ws.tech_artifacts:
            ws.tech_level = infer_tech_level_from_artifacts(ws)
    return obj


def validate_part(name: str, obj: BaseModel, excerpts: Sequence[str] | None = None) -> list[str]:
    """Rule violations for one part (empty = accepted). Same rules as `validate_profile`, restricted to the part."""
    errs: list[str] = []
    hay = _norm("\n".join(excerpts)) if excerpts is not None else None
    if name == "world":
        _check_genres(errs, hay, obj.genres)  # type: ignore[attr-defined]
    elif name == "leak_list":
        if not obj.leak_list:  # type: ignore[attr-defined]
            errs.append("leak_list: empty")
        _check_leaks(errs, hay, obj.leak_list)  # type: ignore[attr-defined]
    elif name == "world_setting":
        ws: WorldSetting = obj  # type: ignore[assignment]
        if not ws.real_world_analogue.value.strip():
            errs.append("world_setting.real_world_analogue: empty value")
        _check_quotes(errs, hay, "world_setting.real_world_analogue", ws.real_world_analogue.evidence)
        for i, c in enumerate(ws.tech_artifacts):
            if not c.value.strip():
                errs.append(f"world_setting.tech_artifacts[{i}]: empty value")
            _check_quotes(errs, hay, f"world_setting.tech_artifacts[{i}]", c.evidence)
        for field_name in WORLD_SETTING_LIST_FIELDS:
            items = getattr(ws, field_name)
            if field_name != "transport" and not items:
                errs.append(f"world_setting.{field_name}: empty")
            for i, c in enumerate(items):
                if not c.value.strip():
                    errs.append(f"world_setting.{field_name}[{i}]: empty value")
                _check_quotes(errs, hay, f"world_setting.{field_name}[{i}]", c.evidence)
        for i, item in enumerate(ws.absent_things):
            if not item.strip():
                errs.append(f"world_setting.absent_things[{i}]: empty value")
    else:
        for field_name, c in obj.__dict__.items():
            if not c.value.strip():
                errs.append(f"{name}.{field_name}: empty value")
            _check_quotes(errs, hay, f"{name}.{field_name}", c.evidence)
    return errs


@dataclass
class PartResult:
    valid: bool = False
    attempts: int = 0
    errors: list[str] = field(default_factory=list)
    data: dict | None = None  # the accepted fragment, or the last parseable one when invalid


@dataclass
class SplitResult:
    parts: dict[str, PartResult]
    profile: GenreProfile | None  # None unless all six parts are valid


def repair_fragment(node):
    """Shape repairs that never invent text: an over-long evidence quote is cut to a word-boundary prefix (still verbatim, so the
    in-excerpt check still applies), a string evidence field is wrapped in a list, and a list `value` is joined. Why: ministral-3:8b
    ignored the 40-char quote limit in 24/24 first-run parts (K1_split run 1) and returned string contrast_evidence in 4/7 run-4 leak_list parts."""
    if isinstance(node, list):
        return [repair_fragment(x) for x in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        if k in ("evidence", "contrast_evidence"):
            if isinstance(v, str):
                s = v.strip()
                v = [_cut(s)] if s else []
            elif isinstance(v, list):
                v = [_cut(q) if isinstance(q, str) else q for q in v]
        elif k == "value" and isinstance(v, list):
            v = "; ".join(str(x) for x in v)
        else:
            v = repair_fragment(v)
        out[k] = v
    return out


def _cut(q: str) -> str:
    if len(q) <= MAX_QUOTE:
        return q
    return q[:MAX_QUOTE].rsplit(" ", 1)[0].rstrip(" ,;:.-") or q[:MAX_QUOTE]


SCHEMA_REPAIR_PROMPT = """PART: {name}
REPAIR the invalid JSON below to match the exact required schema.
Required keys and types: {keys}
Error: {error}
{cand_block}
Invalid output:
{bad_output}

Return ONLY one valid JSON object matching the schema. Do not invent quotes."""


def _schema_repair_prompt(
    name: str,
    bad_output: str,
    error: str,
    candidates: Sequence[str] | None = None,
) -> str:
    keys, _ = PART_SPEC[name]
    if candidates is not None:
        cand_block = (
            "Cite 1-3 candidate IDs from CANDIDATES below (for example [\"Q1\"]) in every evidence/contrast_evidence list.\n"
            f"CANDIDATES:\n{format_candidates(candidates)}"
        )
    else:
        cand_block = f"Every evidence quote must be verbatim from the excerpts (under {MAX_QUOTE} characters)."
    clean_err = re.sub(r"\s*For further information visit https?://\S+", "", error)[:300]
    return SCHEMA_REPAIR_PROMPT.format(
        name=name,
        keys=keys,
        error=clean_err,
        cand_block=cand_block,
        bad_output=bad_output[:1800],
    )


def _validate_part_payload(
    name: str,
    data: dict,
    text_excerpts: Sequence[str],
    repair: bool,
    candidates: Sequence[str] | None,
) -> tuple[BaseModel, list[str]]:
    if repair:
        data = repair_fragment(data)
    if candidates is not None:
        data, id_errs = resolve_candidate_ids(data, candidates)
        if id_errs:
            raise ProfileRejected("; ".join(id_errs[:8]))
    obj = parse_part(name, data)
    return obj, validate_part(name, obj, text_excerpts)


def induce_part(
    name: str,
    text_excerpts: Sequence[str],
    llm_call: Callable[[str], str],
    max_attempts: int = 2,
    repair: bool = False,
    use_candidates: bool = False,
) -> PartResult:
    res = PartResult()
    feedback = ""
    body = "\n".join(text_excerpts)
    candidates = extract_candidates(text_excerpts) if use_candidates else None
    for _ in range(max_attempts):
        res.attempts += 1
        raw = llm_call(part_prompt(name, body, feedback, candidates=candidates))
        try:
            obj, errs = _validate_part_payload(
                name, _extract_json(raw), text_excerpts, repair, candidates
            )
            res.data = obj.model_dump()
            res.errors = errs
            if not res.errors:
                res.valid = True
                return res
        except (ProfileRejected, ValidationError) as e:
            if repair and raw.strip():
                repaired_raw = llm_call(_schema_repair_prompt(name, raw, str(e), candidates))
                try:
                    obj, errs = _validate_part_payload(
                        name, _extract_json(repaired_raw), text_excerpts, repair, candidates
                    )
                    res.data = obj.model_dump()
                    res.errors = errs
                    if not res.errors:
                        res.valid = True
                        return res
                except (ProfileRejected, ValidationError) as e2:
                    res.errors = [str(e2)[:300]]
            else:
                res.errors = [str(e)[:300]]
        feedback = "A previous answer was rejected for: " + "; ".join(res.errors[:8]) + "\n"
    return res


def induce_split(
    text_excerpts: Sequence[str],
    llm_call: Callable[[str], str],
    novel_id: str = "unknown",
    induced_by: str = "",
    max_attempts: int = 2,
    repair: bool = False,
    use_candidates: bool = False,
    parts: Sequence[str] = PARTS,
) -> SplitResult:
    """Independent small calls per part; the profile is assembled only when every part passed its own validator."""
    part_results = {
        n: induce_part(n, text_excerpts, llm_call, max_attempts, repair, use_candidates=use_candidates)
        for n in parts
    }
    if not all(r.valid for r in part_results.values()) or not set(PARTS).issubset(parts):
        return SplitResult(part_results, None)
    data: dict = {"novel_id": novel_id, "induced_by": induced_by}
    for n in parts:
        frag = part_results[n].data or {}
        data.update(frag if n in ("world", "leak_list") else {n: frag})
    prof = GenreProfile.model_validate(data)
    # The assembled profile must pass the whole-profile validator too; a disagreement is a bug here, not a model failure.
    errs = validate_profile(prof, text_excerpts)
    if errs:
        raise ProfileRejected("parts valid but assembled profile rejected: " + "; ".join(errs[:5]))
    return SplitResult(part_results, prof)
