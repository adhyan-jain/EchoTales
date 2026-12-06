"""Rule-based panel staging spec extractor and prompt clause renderer (Re-plan item 3 / B2)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

_OBJECT_RE = re.compile(
    r"\b(?:(?:memorial|ancestral|stone|wooden|sacred)\s+)*"
    r"(?:tablets?|altars?|shrines?|statues?|idols?|monuments?|relics?|pillars?|graves?|tombs?)\b",
    re.I,
)

_HANDS_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(?:examin(?:e|es|ing)|inspect(?:s|ing)?|check(?:s|ing)?|star(?:e|es|ing)\s+at|look(?:s|ing)?\s+at)"
            r"\s+(?:his|her|their|own|both\s+)?palms?\b",
            re.I,
        ),
        "hands apart, not clasped",
    ),
    (
        re.compile(r"\b(?:hands?\s+apart|open\s+palms?|palms?\s+up(?:ward)?)\b", re.I),
        "hands apart, not clasped",
    ),
    (
        re.compile(r"\b(?:hands?\s+clasped|clasp(?:ed|ing)?\s+hands?|prayer\s+hands?|hands?\s+together\s+in\s+prayer)\b", re.I),
        "hands clasped",
    ),
    (
        re.compile(r"\b(?:clench(?:ed|es|ing)?\s+fists?|fists?\s+clenched)\b", re.I),
        "clenched fists",
    ),
)

_RELATION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "worshipping",
        re.compile(
            r"\b(?:worship(?:ping|s|ed)?|pray(?:ing|s|ed)?|reverence|homage|kowtow(?:ing|s|ed)?|"
            r"kneel(?:ing|s)?\s+(?:before|to|facing|in\s+(?:prayer|reverence)))\b",
            re.I,
        ),
    ),
    (
        "hostile",
        re.compile(
            r"\b(?:hostile|angry|furious|menacing|threatening|jeering|shouting\s+at|accusing|glaring\s+at|"
            r"surround(?:s|ed|ing)?|closing\s+in|encircl(?:e|es|ing)|corner(?:ed|ing)|ambush(?:ed|ing)?|"
            r"attack(?:s|ing)?|confront(?:s|ing)?)\b",
            re.I,
        ),
    ),
    (
        "conversing",
        re.compile(
            r"\b(?:talking|conversing|conversation|speaking\s+(?:to|with)|whispering\s+(?:to|with)|"
            r"discussing|chatting|arguing\s+with|debating)\b",
            re.I,
        ),
    ),
    (
        "allied",
        re.compile(
            r"\b(?:allies|allied|comrades?|companions?|flanking|escort(?:s|ing)?|guard(?:s|ing)?|"
            r"bodyguards?|standing\s+(?:beside|with|behind))\b",
            re.I,
        ),
    ),
)

_FORMATION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ring",
        re.compile(
            r"\b(?:ring|circle|surround(?:s|ed|ing)?|around\s+(?:him|her|them|one\s+person|the\s+\w+)|"
            r"encircl(?:e|es|ing)|closing\s+in)\b",
            re.I,
        ),
    ),
    (
        "rows",
        re.compile(r"\b(?:rows?|kneeling\s+\w+|kneeling|congregation|ranks?)\b", re.I),
    ),
    (
        "line",
        re.compile(r"\b(?:in\s+a\s+line|lined\s+up|line\s+behind|flanking|abreast|side\s+by\s+side)\b", re.I),
    ),
    (
        "pair",
        re.compile(r"\b(?:two\s+people|in\s+a\s+pair|conversing\s+pair|both\s+of\s+them|facing\s+each\s+other)\b", re.I),
    ),
)

_FACING_OBJECT_RE = re.compile(
    r"\b(?:facing|toward|towards|before|gazing\s+at|looking\s+at|staring\s+at|bow(?:ing|s)?\s+(?:to|before)|"
    r"kneel(?:ing|s)?\s+(?:before|to|facing))\b",
    re.I,
)
_FACING_EACH_OTHER_RE = re.compile(r"\b(?:each\s+other|one\s+another|face\s+to\s+face)\b", re.I)
_FACING_FOCAL_RE = re.compile(
    r"\b(?:around\s+(?:him|her|them|one\s+person)|surround(?:s|ed|ing)?|facing\s+(?:him|her|them)|"
    r"toward\s+(?:him|her|the\s+(?:leader|hero|focal|target)))\b",
    re.I,
)


def staging_spec_enabled() -> bool:
    """Return True when ECHOTALES_STAGING_SPEC or ECHOTALES_REPLAN is enabled (off by default)."""
    return any(
        os.environ.get(k, "0").strip().lower() in ("1", "true", "on", "yes")
        for k in ("ECHOTALES_REPLAN", "ECHOTALES_STAGING_SPEC")
    )


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    return m.group(0).strip() if m else None


def _panel_text(panel: Mapping[str, Any]) -> str:
    parts = [
        str(panel.get("action") or panel.get("subject_action_and_emotion") or ""),
        str(panel.get("choreography") or ""),
        str(panel.get("gaze_direction") or ""),
        str(panel.get("setting") or panel.get("setting_anchor") or ""),
    ]
    return " ".join(p.strip() for p in parts if p and p.strip())


_MIRROR_RE = re.compile(r"\b(?:mirror|reflection)\b", re.I)
_SOLO_ACTION_RE = re.compile(
    r"\b(?:a\s+single|one\s+(?:man|woman|boy|girl|cultivator|person|figure|righteous)|"
    r"alone|solitary|by\s+(?:him|her)self)\b",
    re.I,
)
_GROUP_TEXT_RE = re.compile(
    r"\b(?:crowd|elders|warriors|villagers|enemies|accusers|soldiers|guards|people|congregation|"
    r"acolyte[s]?|more\s+than\s+\w+|four|five|ten|several|many|two\s+people|both\s+of\s+them|facing\s+each\s+other)\b",
    re.I,
)
_CROWD_TEXT_RE = re.compile(
    r"\b(?:crowd|elders|warriors|villagers|enemies|accusers|soldiers|guards|congregation|"
    r"more\s+than\s+\w+|four|five|ten|many|several)\b",
    re.I,
)
_CROWD_PARTICIPANT_RE = re.compile(
    r"\b(?:crowd|group|elders|warriors|villagers|enemies|accusers|soldiers|guards|factions)\b",
    re.I,
)
_EXPLICIT_SINGLE_HAND_RE = re.compile(
    r"\b(?:one\s+hand\b|pointing\s+(?:at|to|toward))\b",
    re.I,
)


def _group_capacity(panel: Mapping[str, Any], text: str) -> tuple[bool, bool, bool]:
    """Return (has_pair, has_group_of_2plus_others, has_crowd) for relation/formation gating."""
    action_only = str(panel.get("action") or panel.get("subject_action_and_emotion") or "")
    if _MIRROR_RE.search(text):
        return False, False, False

    participants = panel.get("participants")
    if isinstance(participants, (list, tuple, set)) and len(participants) > 0:
        n_part = len(participants)
        has_crowd_part = any(_CROWD_PARTICIPANT_RE.search(str(p)) for p in participants)
        has_group = n_part >= 3 or has_crowd_part
        has_pair = n_part >= 2 or has_group
        has_crowd = has_crowd_part or n_part >= 4 or bool(_CROWD_TEXT_RE.search(text))
        return has_pair, has_group, has_crowd

    if _SOLO_ACTION_RE.search(action_only):
        return False, False, False

    has_group = bool(_GROUP_TEXT_RE.search(text))
    has_crowd = bool(_CROWD_TEXT_RE.search(text))
    return has_group, has_group, has_crowd


def extract_staging_spec(panel: Mapping[str, Any]) -> dict[str, Any]:
    """Derive a rule-based staging spec from a panel dict, citing triggering words for every field."""
    text = _panel_text(panel)
    participants = panel.get("participants")
    n_participants = len(participants) if isinstance(participants, (list, tuple, set)) else 0
    has_pair, has_group, has_crowd = _group_capacity(panel, text)

    object_of_focus = _first_match(_OBJECT_RE, text)
    object_cite = object_of_focus

    hands: str | None = None
    hands_cite: str | None = None
    action_only = str(panel.get("action") or panel.get("subject_action_and_emotion") or "")
    if not _EXPLICIT_SINGLE_HAND_RE.search(action_only):
        for pat, pose in _HANDS_RULES:
            hit = _first_match(pat, text)
            if hit:
                hands, hands_cite = pose, hit
                break

    relation = "solo"
    relation_cite: str | None = None
    if has_group or has_pair:
        for rel, pat in _RELATION_RULES:
            if rel in ("worshipping", "hostile", "allied") and not has_group:
                continue
            hit = _first_match(pat, text)
            if hit:
                relation, relation_cite = rel, hit
                break
        if relation == "solo" and has_group and object_of_focus:
            kneel_hit = _first_match(re.compile(r"\bkneel(?:ing|s)?\b", re.I), text)
            if kneel_hit:
                relation, relation_cite = "worshipping", kneel_hit

    formation = "single"
    formation_cite: str | None = None
    if has_group or has_pair:
        for form, pat in _FORMATION_RULES:
            if form == "ring" and not has_crowd:
                continue
            if form in ("rows", "line") and not has_group:
                continue
            hit = _first_match(pat, text)
            if hit:
                formation, formation_cite = form, hit
                break
        if formation == "single" and relation == "conversing" and (n_participants == 2 or has_pair):
            formation, formation_cite = "pair", relation_cite

    facing = "toward_camera"
    facing_cite: str | None = None
    if object_of_focus and (hit := _first_match(_FACING_OBJECT_RE, text)):
        facing, facing_cite = "toward_object", hit
    elif object_of_focus and relation == "worshipping":
        facing, facing_cite = "toward_object", relation_cite
    elif (has_pair or has_group) and (hit := _first_match(_FACING_EACH_OTHER_RE, text)):
        facing, facing_cite = "toward_each_other", hit
    elif relation == "conversing" and (has_pair or has_group):
        facing, facing_cite = "toward_each_other", relation_cite
    elif has_group and (hit := _first_match(_FACING_FOCAL_RE, text)):
        facing, facing_cite = "toward_focal", hit
    elif has_group and relation == "hostile":
        facing, facing_cite = "toward_focal", relation_cite

    return {
        "relation": relation,
        "facing": facing,
        "formation": formation,
        "object_of_focus": object_of_focus,
        "hands": hands,
        "citations": {
            "relation": relation_cite,
            "facing": facing_cite,
            "formation": formation_cite,
            "object_of_focus": object_cite,
            "hands": hands_cite,
        },
    }


def render_staging_clause(spec: Mapping[str, Any]) -> str:
    """Render a staging spec into a concise prompt phrase (<= 15 tokens), or '' for bare solo."""
    relation = str(spec.get("relation") or "solo")
    facing = str(spec.get("facing") or "toward_camera")
    formation = str(spec.get("formation") or "single")
    obj = spec.get("object_of_focus")
    hands = spec.get("hands")

    parts: list[str] = []
    if relation != "solo" or formation != "single":
        if relation == "worshipping":
            parts.append(f"worshipping in {formation}" if formation != "single" else "worshipping")
        elif relation == "conversing":
            parts.append("conversing pair" if formation == "pair" else f"conversing {formation}".strip())
        elif relation == "hostile":
            parts.append(f"hostile {formation}" if formation != "single" else "hostile")
        elif relation == "allied":
            parts.append(f"allied {formation}" if formation != "single" else "allied")
        else:
            parts.append(formation)

        if facing == "toward_object" and obj:
            parts.append(f"facing {obj}")
        elif facing == "toward_each_other":
            parts.append("facing each other")
        elif facing == "toward_focal":
            parts.append("facing focal subject")
    elif obj and facing == "toward_object":
        parts.append(f"facing {obj}")

    if hands:
        parts.append(str(hands))

    words = ", ".join(parts).split()
    return " ".join(words[:15])
