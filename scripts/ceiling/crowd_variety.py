"""Deterministic per-member crowd descriptor generator (Re-plan item 2)."""

from __future__ import annotations

import hashlib
import os
import random
import re
from collections.abc import Mapping, Sequence
from typing import Any

_ELDER_NOUNS = frozenset({"elder", "elders", "senior", "seniors", "patriarch", "patriarchs", "matriarch", "matriarchs"})
_WARRIOR_NOUNS = frozenset({"warrior", "warriors", "guard", "guards", "soldier", "soldiers", "fighter", "fighters"})
_YOUTH_NOUNS = frozenset({"child", "children", "kid", "kids", "youth", "youths", "boy", "boys", "girl", "girls"})

_AGE_POOLS: dict[str, tuple[str, ...]] = {
    "old": ("elderly", "aged", "old", "senior"),
    "warrior": ("seasoned adult", "middle-aged", "prime adult", "veteran"),
    "youth": ("young", "adolescent", "teenage", "youthful"),
    "general": ("young adult", "middle-aged", "seasoned", "older adult"),
}

_HAIR_POOLS: dict[str, tuple[str, ...]] = {
    "old": (
        "thinning grey hair",
        "long white hair",
        "balding silver hair",
        "short iron-grey hair",
        "white topknot",
        "receding grey hair",
        "cropped white hair",
    ),
    "general": (
        "short dark hair",
        "tied-back brown hair",
        "cropped black hair",
        "shoulder-length dark hair",
        "wavy chestnut hair",
        "shaved head",
        "swept-back dark hair",
    ),
    "youth": (
        "messy dark hair",
        "short brown hair",
        "cropped black hair",
        "tied-back dark hair",
        "windswept chestnut hair",
    ),
}

_BEARD_POOLS: dict[str, tuple[str, ...]] = {
    "old": (
        "long white beard",
        "trimmed grey goatee",
        "clean-shaven",
        "full grey beard",
        "wispy silver moustache",
        "short white beard",
    ),
    "general": (
        "clean-shaven",
        "short stubble",
        "trimmed dark beard",
        "neat goatee",
        "bushy moustache",
        "square jaw, clean-shaven",
    ),
    "youth": ("clean-shaven",),
}

_BUILDS: tuple[str, ...] = (
    "gaunt",
    "broad-shouldered",
    "stooped",
    "wiry",
    "stout",
    "tall lean",
    "compact",
)

_EXPRESSIONS: tuple[str, ...] = (
    "stern",
    "solemn",
    "skeptical",
    "grim",
    "watchful",
    "composed",
    "frowning",
)

_ATTIRE_FACT_RE = re.compile(
    r"\b(?:in|wearing|clad\s+in|dressed\s+in)\s+"
    r"([a-z]+(?:\s+[a-z]+){0,3}\s+"
    r"(?:garments?|robes?|clothes?|clothing|armor|armour|uniforms?|cloaks?|tunics?|aprons?|attire))\b",
    re.I,
)


def crowd_variety_enabled() -> bool:
    """Return True when ECHOTALES_CROWD_VARIETY or ECHOTALES_REPLAN is enabled (off by default)."""
    return any(
        os.environ.get(k, "0").strip().lower() in ("1", "true", "on", "yes")
        for k in ("ECHOTALES_REPLAN", "ECHOTALES_CROWD_VARIETY")
    )


def _stable_rng(seed: int, group_noun: str) -> random.Random:
    digest = hashlib.sha256(f"{seed}:{group_noun.strip().lower()}".encode()).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def _singular_noun(group_noun: str) -> str:
    low = group_noun.strip().lower()
    if low.endswith("men"):
        return low[:-3] + "man"
    if low.endswith("s") and len(low) > 1:
        return low[:-1]
    return low


def _role_bucket(group_noun: str) -> str:
    low = group_noun.strip().lower()
    if low in _ELDER_NOUNS:
        return "old"
    if low in _WARRIOR_NOUNS:
        return "warrior"
    if low in _YOUTH_NOUNS:
        return "youth"
    return "general"


_STOP_TOKENS = frozenset({
    "the", "and", "for", "with", "not", "from", "into", "that", "this",
    "their", "they", "them", "his", "her", "its", "are", "was", "were",
})


def _cue_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for w in re.findall(r"[a-z]{3,}", text.lower()):
        if w in _STOP_TOKENS:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
            w = w[:-1]
        tokens.add(w)
    return tokens


def filter_named_cues(group_cues: Sequence[str], named_cues: Sequence[str]) -> list[str]:
    """Drop group/extracted cues that duplicate or substantially match any named character's cues."""
    named_clean = [str(c).strip() for c in named_cues if str(c).strip()]
    named_pairs = [(c.lower(), _cue_tokens(c)) for c in named_clean]
    kept: list[str] = []
    seen: set[str] = set()
    for raw in group_cues:
        cue = str(raw).strip()
        if not cue:
            continue
        low = cue.lower()
        if low in seen:
            continue
        tok = _cue_tokens(low)
        matched = False
        for n_low, n_tok in named_pairs:
            if low == n_low or (len(low) >= 4 and (low in n_low or n_low in low)):
                matched = True
                break
            if len(tok) >= 2 and n_tok:
                overlap = len(tok & n_tok)
                if overlap >= 2 and (tok <= n_tok or overlap / len(tok) >= 0.6):
                    matched = True
                    break
        if not matched:
            seen.add(low)
            kept.append(cue)
    return kept


def _extract_group_facts(text: str, group_facts: Sequence[str] | str | None) -> list[str]:
    facts: list[str] = []
    if isinstance(group_facts, str) and group_facts.strip():
        facts.append(group_facts.strip())
    elif group_facts:
        for item in group_facts:
            if item and str(item).strip():
                facts.append(str(item).strip())

    if text:
        for m in _ATTIRE_FACT_RE.finditer(text):
            phrase = m.group(1).strip()
            if phrase and phrase.lower() not in {f.lower() for f in facts}:
                facts.append(phrase)
    return facts


def _parse_locked_entry(val: Mapping[str, Any] | str) -> dict[str, str]:
    if isinstance(val, Mapping):
        return {str(k).lower(): str(v).strip() for k, v in val.items() if v is not None and str(v).strip()}
    return {"raw": str(val).strip()}


def describe_crowd_members(
    group_noun: str,
    count: int,
    *,
    seed: int = 0,
    text: str = "",
    group_facts: Sequence[str] | str | None = None,
    locked_looks: Mapping[str, Mapping[str, Any] | str] | None = None,
) -> list[dict[str, Any]]:
    """Return N distinct, deterministic per-member descriptors respecting group facts and locked looks."""
    if count <= 0:
        return []

    rng = _stable_rng(seed, group_noun)
    bucket = _role_bucket(group_noun)
    hair_key = "old" if bucket == "old" else ("youth" if bucket == "youth" else "general")
    beard_key = hair_key

    age_pool = list(_AGE_POOLS[bucket])
    hair_pool = list(_HAIR_POOLS[hair_key])
    beard_pool = list(_BEARD_POOLS[beard_key])
    build_pool = list(_BUILDS)
    expr_pool = list(_EXPRESSIONS)

    facts = _extract_group_facts(text, group_facts)
    singular = _singular_noun(group_noun)
    norm_noun = group_noun.strip().lower()

    slot_locks: dict[int, dict[str, str]] = {}
    excluded_hairs: set[str] = set()
    named_attire_cues: list[str] = []
    if locked_looks:
        for k, v in locked_looks.items():
            parsed = _parse_locked_entry(v)
            kl = k.strip().lower()
            matched_slot: int | None = None
            for prefix in (f"{singular}_", f"{norm_noun}_"):
                if kl.startswith(prefix) and kl[len(prefix) :].isdigit():
                    matched_slot = int(kl[len(prefix) :])
                    break
            if matched_slot is not None:
                slot_locks[matched_slot] = parsed
            else:
                if "hair" in parsed:
                    excluded_hairs.add(parsed["hair"].lower())
                for ck in ("attire", "cues", "raw"):
                    if ck in parsed:
                        named_attire_cues.append(parsed[ck])

    if named_attire_cues and facts:
        facts = filter_named_cues(facts, named_attire_cues)

    filtered_hair = [h for h in hair_pool if h.lower() not in excluded_hairs]
    if filtered_hair:
        hair_pool = filtered_hair

    rng.shuffle(age_pool)
    rng.shuffle(hair_pool)
    rng.shuffle(beard_pool)
    rng.shuffle(build_pool)
    rng.shuffle(expr_pool)

    seen_signatures: set[str] = set()
    members: list[dict[str, Any]] = []

    for idx in range(1, count + 1):
        lock = slot_locks.get(idx, {})
        for attempt in range(max(len(hair_pool) * len(expr_pool), 16)):
            offset = idx - 1 + attempt
            age = lock.get("age") or age_pool[offset % len(age_pool)]
            hair = lock.get("hair") or hair_pool[(offset + (offset // len(hair_pool))) % len(hair_pool)]
            beard = lock.get("beard") or beard_pool[(offset + attempt) % len(beard_pool)]
            build = lock.get("build") or build_pool[(offset * 2 + attempt) % len(build_pool)]
            expression = lock.get("expression") or expr_pool[(offset * 3 + attempt) % len(expr_pool)]

            parts = [age, hair, beard, build, expression]
            if facts:
                parts.extend(facts)
            descriptor = ", ".join(parts)
            if descriptor not in seen_signatures:
                seen_signatures.add(descriptor)
                members.append(
                    {
                        "index": idx,
                        "age": age,
                        "hair": hair,
                        "beard": beard,
                        "build": build,
                        "expression": expression,
                        "group_facts": list(facts),
                        "descriptor": descriptor,
                    }
                )
                break

    return members


_NOT_PAREN_RE = re.compile(r"\s*\(\s*not\b([^)]*)\)", re.I)
_COLOUR_RE = re.compile(
    r"\b(red|crimson|scarlet|orange|yellow|gold|golden|green|emerald|jade|blue|indigo|navy|"
    r"purple|violet|pink|white|black|grey|gray|brown)\b",
    re.I,
)
_NEUTRAL_ATTIRE_COLOURS: tuple[tuple[str, frozenset[str]], ...] = (
    ("browns", frozenset({"brown"})),
    ("greys", frozenset({"grey", "gray"})),
    ("blues", frozenset({"blue", "indigo", "navy"})),
    ("blacks", frozenset({"black"})),
)


def sanitize_positive_cue(cue: str) -> str:
    """Drop '(NOT ...)' negations and list positive neutral colour alternatives when a colour was forbidden."""
    text = str(cue).strip()
    if not text:
        return ""
    forbidden_colours: set[str] = set()
    for match in _NOT_PAREN_RE.finditer(text):
        for col in _COLOUR_RE.findall(match.group(1)):
            forbidden_colours.add(col.lower())
    cleaned = re.sub(r"\s+", " ", _NOT_PAREN_RE.sub("", text)).strip(" ,;")
    if not cleaned or not forbidden_colours:
        return cleaned
    alts = [plural for plural, stems in _NEUTRAL_ATTIRE_COLOURS if not (stems & forbidden_colours)]
    if not alts:
        return cleaned
    colour_list = f"{', '.join(alts[:-1])} and {alts[-1]}" if len(alts) > 1 else alts[0]
    return f"{cleaned} in {colour_list}"


def render_crowd_clause(
    members: Sequence[Mapping[str, Any]],
    *,
    group_cues: Sequence[str] = (),
) -> str:
    """Render crowd member descriptors into a concise prompt clause with group cues once at the end."""
    if not members:
        return ""
    valid = [m for m in members if m.get("descriptor")]
    if not valid:
        return ""
    if len(valid) == 1:
        clauses = [str(valid[0]["descriptor"])]
    else:
        clauses = [f"{m.get('index', i + 1)}. {m['descriptor']}" for i, m in enumerate(valid)]
    if group_cues:
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in group_cues:
            cue = sanitize_positive_cue(str(raw).strip())
            if cue and cue.lower() not in seen:
                seen.add(cue.lower())
                cleaned.append(cue)
        if cleaned:
            clauses.append(", ".join(cleaned))
    return "; ".join(clauses)


def render_background_clause(group_noun: str, attire_cues: Sequence[str] = ()) -> str:
    """Render a single short background crowd clause for wide shots with a named subject."""
    noun = group_noun.strip() or "crowd"
    seen: set[str] = set()
    attire: list[str] = []
    for raw in attire_cues:
        cue = sanitize_positive_cue(str(raw).strip())
        if cue and cue.lower() not in seen:
            seen.add(cue.lower())
            attire.append(cue)
    base = f"background {noun} with varied faces and builds"
    return f"{base}, in {', '.join(attire)}" if attire else base
