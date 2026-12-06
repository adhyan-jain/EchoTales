"""Rule-based per-character body-state ledger (Re-plan item 4)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

_BLOOD_RE = re.compile(
    r"\b(?:blood|bloody|bloodstained|blood-stained|bleeding|bloodied)\b",
    re.I,
)

_WOUND_RE = re.compile(
    r"\b(?:wound(?:s|ed)?|injur(?:y|ies|ed)|gash(?:es)?|slash(?:es|ed)?|"
    r"bruis(?:e|es|ed)|scars?|scarred|lacerat(?:ed|ion|ions))\b",
    re.I,
)

_GARMENT_WORDS = (
    r"(?:clothes?|clothing|robes?|garments?|tunics?|sleeves?|cloaks?|shirts?|coats?|trousers?|attire)"
)
_DAMAGE_WORDS = r"(?:torn|tattered|ripped|shredded|ragged|frayed)"
_TORN_CLOTHES_RE = re.compile(
    rf"\b(?:{_DAMAGE_WORDS}(?:\s+\w+){{0,2}}\s+{_GARMENT_WORDS}|"
    rf"{_GARMENT_WORDS}\s+(?:\w+\s+){{0,2}}{_DAMAGE_WORDS})\b",
    re.I,
)

_AGE_NUM_RE = re.compile(r"\b(\d{1,2})(?:-year-old|\s+years?\s+old)\b", re.I)


def body_state_enabled() -> bool:
    """Return True when ECHOTALES_BODY_STATE or ECHOTALES_REPLAN is enabled (off by default)."""
    return any(
        os.environ.get(k, "0").strip().lower() in ("1", "true", "on", "yes")
        for k in ("ECHOTALES_REPLAN", "ECHOTALES_BODY_STATE")
    )


_NEGATION_PREFIX_RE = re.compile(
    r"\b(?:no|not|without|never|free\s+of)\s+(?:visible\s+|any\s+|apparent\s+)?$",
    re.I,
)


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    for m in pattern.finditer(text):
        prefix = text[max(0, m.start() - 40):m.start()]
        # Restrict negation check to the current clause/parenthetical.
        prefix = re.split(r"[,.;:()\[\]]", prefix)[-1]
        if _NEGATION_PREFIX_RE.search(prefix):
            continue
        return m.group(0).strip()
    return None


def classify_age_band(age: int | str | None, text: str = "") -> tuple[str | None, int | None, str | None]:
    """Classify age into (age_band, numeric_age, citation) from explicit age or text."""
    num: int | None = None
    cite: str | None = None

    if isinstance(age, int) and not isinstance(age, bool):
        num = age
    elif isinstance(age, str) and age.strip():
        s = age.strip().lower()
        if s.isdigit():
            num = int(s)
        elif m := _AGE_NUM_RE.search(s):
            num = int(m.group(1))
        elif s in ("child", "kid", "young child"):
            return "child", None, None
        elif s in ("teen", "teenager", "adolescent", "youth"):
            return "teen", None, None
        elif s in ("elder", "elderly", "old", "aged"):
            return "elder", None, None
        elif s in ("adult",):
            return "adult", None, None

    if num is None and text and (m := _AGE_NUM_RE.search(text)):
        num = int(m.group(1))
        cite = m.group(0).strip()

    if num is None:
        return None, None, None

    if num <= 12:
        return "child", num, cite
    if num <= 17:
        return "teen", num, cite
    if num <= 54:
        return "adult", num, cite
    return "elder", num, cite


def extract_body_state(
    text: str,
    *,
    age: int | str | None = None,
    attire_text: str | None = None,
) -> dict[str, Any]:
    """Extract body-state flags from text with verbatim citations for every active flag."""
    blood_cite = _first_match(_BLOOD_RE, text)
    wounds_cite = _first_match(_WOUND_RE, text)
    torn_cite = _first_match(_TORN_CLOTHES_RE, text)
    age_band, age_value, age_cite = classify_age_band(age, text)
    garment_src = attire_text if attire_text is not None else text
    has_robe = bool(re.search(r"\brobes?\b", garment_src, re.I))

    return {
        "blood": blood_cite is not None,
        "wounds": wounds_cite is not None,
        "torn_clothes": torn_cite is not None,
        "has_robe": has_robe,
        "age_band": age_band,
        "age_value": age_value,
        "citations": {
            "blood": blood_cite,
            "wounds": wounds_cite,
            "torn_clothes": torn_cite,
            "age_band": age_cite,
        },
    }


def render_body_state_terms(state: Mapping[str, Any]) -> dict[str, Any]:
    """Return prompt-safe positive and negative terms for a body-state dict."""
    positive: list[str] = []
    negative: list[str] = []

    has_blood = bool(state.get("blood"))
    has_wounds = bool(state.get("wounds"))
    garment_word = "robe" if state.get("has_robe") else "clothes"

    if has_blood:
        positive.append("bloodstained")
    else:
        if not has_wounds:
            positive.append(f"clean unstained {garment_word}")
        negative.extend(["blood", "bloodstained", "bleeding"])

    if has_wounds:
        positive.append("wounded")
    else:
        if not has_blood:
            positive.append("uninjured unmarked skin")
        negative.extend(["wounds", "scars"])

    if state.get("torn_clothes"):
        positive.append("tattered clothes")
    else:
        positive.append("neat intact garments")
        negative.extend(["torn clothes", "tattered clothes"])

    age_band = state.get("age_band")
    age_value = state.get("age_value")
    if age_band == "child":
        positive.append(
            f"youthful smooth {age_value}-year-old face"
            if age_value is not None
            else "youthful smooth young child face"
        )
        negative.extend(["adult", "beard", "facial hair", "demonic", "fangs", "glowing eyes"])
    elif age_band == "teen":
        positive.append(
            f"youthful smooth {age_value}-year-old face"
            if age_value is not None
            else "youthful smooth teenager face"
        )
        negative.extend(["adult", "beard", "facial hair", "demonic", "fangs", "glowing eyes"])
    elif age_band == "elder":
        positive.append("elderly weathered face")
        negative.extend(["child", "teenager"])

    return {
        "positive": positive,
        "negative": negative,
        "positive_clause": ", ".join(positive),
        "negative_clause": ", ".join(negative),
        "citations": dict(state.get("citations") or {}),
    }


class BodyStateLedger:
    """Per-character body-state ledger keyed by (character, epoch, scene)."""

    def __init__(self) -> None:
        self._entries: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._epoch_ages: dict[tuple[str, str], tuple[str | None, int | None, str | None]] = {}

    def update_from_text(
        self,
        character: str,
        epoch: str,
        scene: str,
        text: str,
        *,
        age: int | str | None = None,
        attire_text: str | None = None,
        is_reincarnation: bool = False,
    ) -> dict[str, Any]:
        """Update and return the state for (character, epoch, scene) from scene text."""
        key = (character, epoch, scene)
        if is_reincarnation:
            self._entries.pop(key, None)
            self._epoch_ages.pop((character, epoch), None)

        parsed = extract_body_state(text, age=age, attire_text=attire_text)
        prev = self._entries.get(key)

        if parsed["age_band"] is not None:
            self._epoch_ages[(character, epoch)] = (
                parsed["age_band"],
                parsed["age_value"],
                parsed["citations"]["age_band"],
            )
        elif (character, epoch) in self._epoch_ages:
            band, val, acite = self._epoch_ages[(character, epoch)]
            parsed["age_band"] = band
            parsed["age_value"] = val
            parsed["citations"]["age_band"] = acite

        if prev is not None:
            for field in ("blood", "wounds", "torn_clothes"):
                if prev[field] and not parsed[field]:
                    parsed[field] = True
                    parsed["citations"][field] = prev["citations"][field]

        self._entries[key] = parsed
        return dict(parsed)

    def get_state(self, character: str, epoch: str, scene: str) -> dict[str, Any]:
        """Return the recorded state for (character, epoch, scene), or a clean default."""
        entry = self._entries.get((character, epoch, scene))
        if entry is not None:
            return dict(entry)
        band, val, acite = self._epoch_ages.get((character, epoch), (None, None, None))
        return {
            "blood": False,
            "wounds": False,
            "torn_clothes": False,
            "age_band": band,
            "age_value": val,
            "citations": {
                "blood": None,
                "wounds": None,
                "torn_clothes": None,
                "age_band": acite,
            },
        }

    def render_prompt_terms(self, character: str, epoch: str, scene: str) -> dict[str, Any]:
        """Render positive and negative prompt terms for (character, epoch, scene)."""
        return render_body_state_terms(self.get_state(character, epoch, scene))
