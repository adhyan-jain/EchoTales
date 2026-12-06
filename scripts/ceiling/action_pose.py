"""Rule-based generic action/gesture pose vocabulary (Re-plan item 5).

Maps generic hands, gaze, and posture phrases in panel text to explicit positive
pose notes (<= 12 tokens) and negative terms, citing the triggering words for
every active field. Reuses ``staging_spec.extract_staging_spec`` for its
``hands`` field rather than duplicating palm/clasped/clenched rules.

Integration note:
    Plug into ``scripts/ceiling/auto_panel_engine.py:compile_autonomous_prompt``
    right alongside ``staging_clause`` (gated by ``action_pose_enabled()``),
    passing ``action_txt``, ``choreography``, and ``panel.gaze_direction`` to
    ``extract_action_pose``, appending ``positive_clause`` to ``raw``, and
    forwarding ``negative`` terms to the negative prompt / QA forbidden list.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

from scripts.ceiling import staging_spec

_MAX_POSITIVE_TOKENS = 12

_HANDS_POSITIVE_MAP: dict[str, tuple[str, tuple[str, ...]]] = {
    "hands apart, not clasped": ("hands apart, open palms up, separate hands", ("clasped hands", "praying hands")),
    "clenched fists": ("tightly clenched fists", ("open palms", "relaxed hands")),
    "hands clasped": ("hands clasped together", ("hands apart", "open palms")),
}

_PALMS_POSSESSIVE_RE = re.compile(
    r"\b(?:examin(?:e|es|ing)|inspect(?:s|ing)?|check(?:s|ing)?|star(?:e|es|ing)\s+at|look(?:s|ing)?\s+at)"
    r"\s+(?:his|her|their|own|both)\s+palms?\b",
    re.I,
)

_CLENCH_DETERMINER_RE = re.compile(
    r"\bclench(?:ed|es|ing)?\s+(?:his|her|their|a|one|both)\s+fists?\b",
    re.I,
)

_REACHING_RE = re.compile(
    r"\b(?:reach(?:es|ed|ing)?\s+(?:out|for|toward|towards)|"
    r"stretch(?:es|ed|ing)?\s+out\s+(?:his|her|their)?\s*(?:hand|hands|arm|arms)|"
    r"outstretched\s+(?:hand|hands|arm|arms))\b",
    re.I,
)

_HOLDING_RE = re.compile(
    r"\b(?:hold(?:s|ing)?|held|grip(?:s|ping|ped)?|clutch(?:es|ed|ing)?|carry(?:ing)?|carried)"
    r"\s+(?:(?:a|an|the|his|her|their)\s+)?"
    r"(?!(?:on|onto|back|up|out|breath|still|together)\b)"
    r"([a-z][a-z-]*(?:\s+[a-z][a-z-]*){0,2}?)"
    r"(?=\s+(?:in|with|at|to|on|from|as|while|and|or|before|near|by|over|under)\b|[,.!?;:]|$)",
    re.I,
)

_NON_OBJECT_NOUNS = frozenset({
    "side", "wound", "wounds", "injury", "injuries", "chest", "head", "face",
    "stomach", "belly", "arm", "arms", "hand", "hands", "shoulder", "shoulders",
    "leg", "legs", "knee", "knees", "throat", "neck", "heart", "back", "self",
})

_GAZE_WINDOW_RE = re.compile(
    r"\b(?:look(?:s|ed|ing)?|gaz(?:e|es|ed|ing)|star(?:e|es|ed|ing)|peer(?:s|ed|ing)?)"
    r"\s+out\s+(?:of\s+)?(?:a|the)?\s*windows?\b",
    re.I,
)

_GAZE_DOWN_RE = re.compile(
    r"\b(?:look(?:s|ed|ing)?|gaz(?:e|es|ed|ing)|glanc(?:e|es|ed|ing)|star(?:e|es|ed|ing)|peer(?:s|ed|ing)?)"
    r"\s+down(?:\s+at)?\b|\beyes?\s+cast\s+down\b|\bdownward\s+gaze\b",
    re.I,
)

_GAZE_SOMEONE_RE = re.compile(
    r"\b(?:star(?:e|es|ed|ing)|glar(?:e|es|ed|ing)|gaz(?:e|es|ed|ing)|look(?:s|ed|ing)?\s+directly)"
    r"\s+at\s+(?:(?:the|a|an|his|her|their)\s+)?"
    r"(?:him|her|them|someone|stranger|person|figure|man|woman|boy|girl|"
    r"elder|leader|guard|master|rival|enemy|speaker|companion|opponent)\b",
    re.I,
)

_POSTURE_RULES: tuple[tuple[re.Pattern[str], str, tuple[str, ...]], ...] = (
    (
        re.compile(r"\b(?:kowtow(?:s|ed|ing)?|prostrat(?:e|es|ed|ing))\b", re.I),
        "kowtowing, forehead to ground",
        ("standing upright", "sitting"),
    ),
    (
        re.compile(
            r"\b(?:kneel(?:s|ing)?|knelt|on\s+(?:his|her|their)\s+knees?|drop(?:s|ped)?\s+to\s+one\s+knee)\b",
            re.I,
        ),
        "kneeling",
        ("standing upright",),
    ),
    (
        re.compile(
            r"\b(?:sit(?:s|ting)?|sat|seated)\s+(?:at|behind)\s+(?:(?:a|the|his|her|their)\s+)?desk\b",
            re.I,
        ),
        "sitting at desk",
        ("standing", "lying down"),
    ),
    (
        re.compile(
            r"\b(?:lying|lies(?!\s+(?:between|ahead|beyond|behind|before|under|near|in\s+the\s+distance))|lain|"
            r"reclin(?:e|es|ed|ing)|sprawl(?:ed|s|ing)?)"
            r"(?:\s+(?:down|on|in|across|still))?\b",
            re.I,
        ),
        "lying down",
        ("standing", "sitting"),
    ),
    (
        re.compile(r"\b(?:stand(?:s|ing)?|stood(?:\s+up)?|on\s+(?:his|her|their)\s+feet)\b", re.I),
        "standing",
        ("sitting", "kneeling", "lying down"),
    ),
)


def action_pose_enabled() -> bool:
    """Return True when ECHOTALES_ACTION_POSE or ECHOTALES_REPLAN is enabled (off by default)."""
    return any(
        os.environ.get(k, "0").strip().lower() in ("1", "true", "on", "yes")
        for k in ("ECHOTALES_REPLAN", "ECHOTALES_ACTION_POSE")
    )


def _first_match(pattern: re.Pattern[str], text: str) -> str | None:
    m = pattern.search(text)
    return m.group(0).strip() if m else None


def _coerce_panel(panel_or_text: str | Mapping[str, Any]) -> tuple[dict[str, Any], str]:
    if isinstance(panel_or_text, Mapping):
        panel = dict(panel_or_text)
        parts = [
            str(panel.get("action") or panel.get("subject_action_and_emotion") or ""),
            str(panel.get("choreography") or ""),
            str(panel.get("gaze_direction") or ""),
        ]
        text = " ".join(p.strip() for p in parts if p and p.strip())
        return panel, text
    text = str(panel_or_text or "").strip()
    return {"action": text}, text


_EXPLICIT_HAND_POSE_RE = re.compile(
    r"\b(?:one\s+hand\s+(?:outstretched|pointing|raised|extended|held)|"
    r"pointing\s+(?:at|to|toward)|hands?\s+pressed\s+together)\b",
    re.I,
)


def _extract_hands(panel: Mapping[str, Any], text: str) -> tuple[str | None, tuple[str, ...], str | None]:
    action_only = str(panel.get("action") or panel.get("subject_action_and_emotion") or "")
    if _EXPLICIT_HAND_POSE_RE.search(action_only):
        return None, (), None

    st_spec = staging_spec.extract_staging_spec(panel)
    st_hands = st_spec.get("hands")
    if st_hands:
        cite = (st_spec.get("citations") or {}).get("hands")
        mapped = _HANDS_POSITIVE_MAP.get(str(st_hands))
        if mapped:
            return mapped[0], mapped[1], cite
        return str(st_hands), (), cite

    if hit := _first_match(_PALMS_POSSESSIVE_RE, text):
        return "hands apart, open palms up, separate hands", ("clasped hands", "praying hands"), hit

    if hit := _first_match(_CLENCH_DETERMINER_RE, text):
        return "tightly clenched fist", ("open palms", "relaxed hands"), hit

    if hit := _first_match(_REACHING_RE, text):
        return "arm reaching out, uncrossed", ("arms crossed", "hands at sides"), hit

    if m := _HOLDING_RE.search(text):
        obj = m.group(1).strip()
        head_noun = obj.lower().split()[-1] if obj else ""
        if obj and head_noun not in _NON_OBJECT_NOUNS:
            return f"holding {obj}", ("empty hands",), m.group(0).strip()

    return None, (), None


def _extract_gaze(text: str) -> tuple[str | None, tuple[str, ...], str | None]:
    if hit := _first_match(_GAZE_WINDOW_RE, text):
        return "back or three-quarter view", ("facing camera", "frontal view"), hit
    if hit := _first_match(_GAZE_DOWN_RE, text):
        return "looking down, eyes averted", ("looking at camera", "eye contact"), hit
    if hit := _first_match(_GAZE_SOMEONE_RE, text):
        return "eyeline toward subject", ("looking away", "averted gaze"), hit
    return None, (), None


def _extract_posture(text: str) -> tuple[str | None, tuple[str, ...], str | None]:
    for pat, pose, negs in _POSTURE_RULES:
        if hit := _first_match(pat, text):
            return pose, negs, hit
    return None, (), None


def _cap_tokens(clause: str, limit: int = _MAX_POSITIVE_TOKENS) -> str:
    words = clause.split()
    if len(words) <= limit:
        return clause
    return " ".join(words[:limit]).rstrip(",")


def extract_action_pose(panel_or_text: str | Mapping[str, Any]) -> dict[str, Any]:
    """Extract explicit hands, gaze, and posture pose notes with negative terms and citations."""
    panel, text = _coerce_panel(panel_or_text)
    if not text:
        return {
            "hands": None,
            "gaze": None,
            "posture": None,
            "positive": [],
            "negative": [],
            "positive_clause": "",
            "negative_clause": "",
            "citations": {"hands": None, "gaze": None, "posture": None},
        }

    hands_pos, hands_neg, hands_cite = _extract_hands(panel, text)
    gaze_pos, gaze_neg, gaze_cite = _extract_gaze(text)
    posture_pos, posture_neg, posture_cite = _extract_posture(text)

    positive = [p for p in (posture_pos, hands_pos, gaze_pos) if p]
    negative = list(dict.fromkeys([*posture_neg, *hands_neg, *gaze_neg]))

    return {
        "hands": hands_pos,
        "gaze": gaze_pos,
        "posture": posture_pos,
        "positive": positive,
        "negative": negative,
        "positive_clause": _cap_tokens(", ".join(positive)),
        "negative_clause": ", ".join(negative),
        "citations": {
            "hands": hands_cite,
            "gaze": gaze_cite,
            "posture": posture_cite,
        },
    }


def render_action_pose_terms(pose: Mapping[str, Any]) -> dict[str, Any]:
    """Return prompt-safe positive and negative terms for an extracted action-pose dict."""
    positive = [str(p) for p in (pose.get("positive") or []) if p]
    negative = [str(n) for n in (pose.get("negative") or []) if n]
    return {
        "positive": positive,
        "negative": negative,
        "positive_clause": _cap_tokens(", ".join(positive)),
        "negative_clause": ", ".join(negative),
        "citations": dict(pose.get("citations") or {}),
    }
