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
            elif "hair" in parsed:
                excluded_hairs.add(parsed["hair"].lower())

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


def render_crowd_clause(members: Sequence[Mapping[str, Any]]) -> str:
    """Render crowd member descriptors into a concise prompt clause."""
    if not members:
        return ""
    clauses = [f"{m.get('index', i + 1)}. {m['descriptor']}" for i, m in enumerate(members) if m.get("descriptor")]
    return "; ".join(clauses)
