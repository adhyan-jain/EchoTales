"""Cel-shaded manhwa/anime style lock and realism-term scrubbing (Re-plan item 1)."""

from __future__ import annotations

import os
import re

STYLE_LOCK_ANCHOR = (
    "Flat 2D cel-shaded manhwa anime illustration, clean ink lineart, "
    "flat colour fills, sharp shadow edges, full-bleed hand-drawn frame."
)

STYLE_LOCK_NEGATIVE_TERMS: tuple[str, ...] = (
    "photorealistic",
    "hyperrealistic",
    "realistic",
    "photographic",
    "photograph",
    "photo",
    "3d render",
    "3d",
    "cgi",
    "unreal engine",
    "live action",
    "dslr",
    "camera lens",
    "skin pores",
    "raytracing",
)

_REALISM_TERM_RE = re.compile(
    r"\b(?:photorealistic|hyperrealistic|realistic|photographic|photograph|photo|"
    r"3d\s+render|3d|cgi|unreal\s+engine|live[\s-]+action|raytracing|dslr)\b",
    re.I,
)

_STYLE_LEAD_LEAK_RE = re.compile(
    r"\b(?:"
    r"blood|bloody|bloodstained|bleeding|wound|wounded|wounds|torn|tattered|ripped|shredded|"
    r"dying|dead|death|corpse|injured|injury|scar|scarred|bruise|bruised|"
    r"robes?|cloth|armou?r|"
    r"dusk|sunset|sunrise|dawn|night|midnight|rain|rainy|moon|moonlight|lamps?|gaslight|prologue|after|afterglow"
    r")\b",
    re.I,
)


def sanitise_style_lead(text: str) -> str:
    """Drop content/body-state and scene-specific time/light clauses from an induced style_lead."""
    if not text or not text.strip():
        return ""
    had_period = text.strip().endswith(".")
    kept = [
        c.strip()
        for c in re.split(r"[.;,:]+", text)
        if c.strip() and not _STYLE_LEAD_LEAK_RE.search(c)
    ]
    if not kept:
        return ""
    joined = ", ".join(kept)
    return f"{joined}." if had_period and not joined.endswith(".") else joined


_DEDUPE_FILLER = frozenset({"with", "visible", "clean", "and", "the", "frame"})


def dedupe_style_lead(text: str, anchor: str = STYLE_LOCK_ANCHOR) -> str:
    """Drop clauses from a per-novel style_lead already covered by STYLE_LOCK_ANCHOR."""
    if not text or not text.strip():
        return ""
    had_period = text.strip().endswith(".")
    anchor_low = anchor.lower()

    def _covered(fragment: str) -> bool:
        words = [w for w in re.findall(r"[a-z]{4,}", fragment.lower()) if w not in _DEDUPE_FILLER]
        return bool(words) and all(w[:4] in anchor_low for w in words)

    kept: list[str] = []
    for raw_clause in re.split(r"[,;]+", text):
        clause = raw_clause.strip().rstrip(".")
        if not clause:
            continue
        # Strip trailing "with ..." modifier if its technique words are already in the anchor.
        m_with = re.search(r"\s+with\s+(.+)$", clause, re.I)
        if m_with and _covered(m_with.group(1)):
            clause = clause[:m_with.start()].strip()
        if not clause or _covered(clause):
            continue
        kept.append(clause)
    if not kept:
        return ""
    joined = ", ".join(kept)
    return f"{joined}." if had_period and not joined.endswith(".") else joined


def _flag_on(name: str) -> bool:
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "on", "yes")


def replan_enabled() -> bool:
    """Return True when ECHOTALES_REPLAN=1 umbrella flag is enabled."""
    return _flag_on("ECHOTALES_REPLAN")


def style_lock_enabled() -> bool:
    """Return True when ECHOTALES_STYLE_LOCK or ECHOTALES_REPLAN is enabled (off by default)."""
    return replan_enabled() or _flag_on("ECHOTALES_STYLE_LOCK")


def style_lock_negative_prompt() -> str:
    """Return comma-separated negative terms blocking realistic, 3D, and photographic renders."""
    return ", ".join(STYLE_LOCK_NEGATIVE_TERMS)


def scrub_realism_terms(text: str) -> str:
    """Remove realistic, photographic, and 3D terms from a positive prompt fragment."""
    if not text:
        return ""
    cleaned = _REALISM_TERM_RE.sub("", text)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    cleaned = re.sub(r"([,;:])\s*([,.;:])", r"\2", cleaned)
    return cleaned.strip(" ,")


def resolve_style_anchor(world_id: str = "", style_lead: str = "") -> str:
    """Return the novel's own approved style anchor (RI -> WORLD_STYLE_LEAD; others -> sanitised style_lead)."""
    if world_id == "reverend-insanity":
        from scripts.ceiling.world_director import WORLD_STYLE_LEAD

        return WORLD_STYLE_LEAD
    cleaned = sanitise_style_lead(style_lead)
    return scrub_realism_terms(cleaned) if cleaned else ""


def apply_style_lock(prompt: str, anchor: str = "") -> str:
    """Scrub realism terms and prepend `anchor` (if provided) when ECHOTALES_STYLE_LOCK is enabled."""
    if not style_lock_enabled():
        return prompt
    body = scrub_realism_terms(prompt.strip())
    anchor_clean = scrub_realism_terms(anchor.strip())
    if anchor_clean:
        if body.startswith(anchor_clean):
            body = body[len(anchor_clean):].strip(" ,")
        return f"{anchor_clean} {body}".strip() if body else anchor_clean
    return body
