"""Deterministic style lead and tech-level negative prompt built from an induced WorldSetting (no novel nouns)."""

from __future__ import annotations

from typing import Any

from scripts.diagnostic.genre_profile import TECH_LEVELS

V3_DETAIL_TAIL = (
    "painterly webtoon artwork, uniform crisp sepia-black ink lineart, "
    "deep chiaroscuro two-tone shadows, rich atmospheric lighting, "
    "clean edge-to-edge full-bleed illustration."
)

_TECH_LABELS: dict[str, str] = {
    "pre_industrial": "pre-industrial",
    "early_industrial_steam": "early-steam industrial",
    "late_industrial_electric": "late-industrial electric",
    "modern_digital": "modern digital",
    "futuristic": "futuristic",
}

# Ordered anachronism terms introduced at each tier; every tier strictly above the novel's
# induced tech_level becomes negative.
_TECH_TIER_NEGATIVES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pre_industrial", ()),
    (
        "early_industrial_steam",
        ("steam engine", "locomotive", "factory smokestack", "pocket watch", "revolver"),
    ),
    (
        "late_industrial_electric",
        (
            "electric light",
            "incandescent bulb",
            "electric streetlight",
            "automobile",
            "car",
            "telephone",
            "telegraph",
            "radio",
            "camera",
        ),
    ),
    (
        "modern_digital",
        (
            "smartphone",
            "cellphone",
            "computer",
            "laptop",
            "television",
            "neon sign",
            "fluorescent tube",
            "digital screen",
            "skyscraper",
            "airplane",
            "plastic",
        ),
    ),
    (
        "futuristic",
        (
            "hologram",
            "laser weapon",
            "spaceship",
            "cybernetic implant",
            "mecha",
            "hovercar",
            "plasma",
        ),
    ),
)

_CLOCKWORK_NEGATIVES: tuple[str, ...] = (
    "clockwork gears",
    "exposed clockwork",
    "brass contraption",
    "brass goggles",
    "clockwork mechanism",
)
_CLOCKWORK_TEXT_TOKENS: tuple[str, ...] = ("gear", "clockwork", "goggle", "contraption")


def _field(ws: Any, name: str, default: Any = None) -> Any:
    if isinstance(ws, dict):
        return ws.get(name, default)
    return getattr(ws, name, default)


def _claim_values(ws: Any, field_name: str, limit: int | None = None) -> list[str]:
    items = _field(ws, field_name) or []
    out: list[str] = []
    for item in items:
        val = item.get("value", "") if isinstance(item, dict) else getattr(item, "value", "")
        val = str(val).strip()
        if val:
            out.append(val)
            if limit is not None and len(out) >= limit:
                break
    return out


def _trim_phrase(text: str, max_words: int = 8, max_chars: int = 56) -> str:
    s = text.split(";")[0].strip().rstrip(",.")
    words = s.split()
    if len(words) > max_words:
        s = " ".join(words[:max_words])
    if len(s) > max_chars:
        s = s[:max_chars].rsplit(" ", 1)[0].strip()
    return s


def _palette_phrase(visual_style: Any) -> str:
    if not visual_style:
        return ""
    pal = _field(visual_style, "palette")
    val = pal.get("value", "") if isinstance(pal, dict) else (getattr(pal, "value", "") if pal is not None else "")
    if not val and isinstance(pal, str):
        val = pal
    return _trim_phrase(str(val or ""), max_words=10, max_chars=72)


def build_era_material_phrase(ws: Any) -> str:
    """Return a concise era + architecture/dress material phrase (no book-wide lights or locations)."""
    tech = str(_field(ws, "tech_level", "pre_industrial") or "pre_industrial")
    tech_label = _TECH_LABELS.get(tech, tech.replace("_", " "))

    analogue_raw = _field(ws, "real_world_analogue")
    analogue = (
        analogue_raw.get("value", "") if isinstance(analogue_raw, dict) else getattr(analogue_raw, "value", "")
    )
    analogue = str(analogue or "").strip()
    if analogue.lower() in ("", "none", "n/a", "unknown"):
        analogue = "" if tech == "pre_industrial" else tech_label
    else:
        analogue = _trim_phrase(analogue, max_words=7, max_chars=52)

    era = analogue
    # Do not print the tech label into the prompt for pre_industrial (Rule C).
    if tech != "pre_industrial" and tech_label and tech_label.lower() not in era.lower():
        era = f"{era} ({tech_label})" if era else tech_label

    materials: list[str] = []
    for grp in ("architecture", "dress"):
        for val in _claim_values(ws, grp, limit=1):
            trimmed = _trim_phrase(val, max_words=4, max_chars=32)
            if trimmed and trimmed not in materials:
                materials.append(trimmed)

    parts = [p for p in (era, ", ".join(materials)) if p]
    return ", ".join(parts)


def build_world_style_lead(
    ws: Any,
    *,
    style_anchor: str = "",
    visual_style: Any = None,
) -> str:
    """Build a style lead keeping STYLE_ANCHOR first, visual_style palette, and a short era/material phrase."""
    anchor = (style_anchor or "").strip() or V3_DETAIL_TAIL
    palette = _palette_phrase(visual_style)
    era_mat = build_era_material_phrase(ws)
    parts = [anchor]
    if palette:
        parts.append(f"{palette}.")
    if era_mat:
        parts.append(f"{era_mat}.")
    return " ".join(parts)


def build_tech_negative_terms(ws: Any) -> list[str]:
    """Return ordered negative terms for everything above `ws.tech_level`, plus clockwork props unless in-text."""
    tech = str(_field(ws, "tech_level", "pre_industrial") or "pre_industrial")
    level_idx = TECH_LEVELS.index(tech) if tech in TECH_LEVELS else 0

    terms: list[str] = []
    seen: set[str] = set()

    def _add(t: str) -> None:
        key = t.strip().lower()
        if key and key not in seen:
            seen.add(key)
            terms.append(t.strip())

    for idx, (_tier, tier_terms) in enumerate(_TECH_TIER_NEGATIVES):
        if idx > level_idx:
            for t in tier_terms:
                _add(t)

    # Exclude fake clockwork/brass contraption props unless the novel's own induced nouns mention them.
    noun_tokens = " ".join(
        v.lower()
        for grp in ("everyday_objects", "architecture", "transport", "dress")
        for v in _claim_values(ws, grp)
    )
    if not any(tok in noun_tokens for tok in _CLOCKWORK_TEXT_TOKENS):
        for t in _CLOCKWORK_NEGATIVES:
            _add(t)

    for item in _field(ws, "absent_things") or []:
        if isinstance(item, str) and item.strip():
            _add(item)

    return terms


def build_tech_negative_prompt(ws: Any) -> str:
    """Comma-separated negative prompt built from `build_tech_negative_terms`."""
    return ", ".join(build_tech_negative_terms(ws))
