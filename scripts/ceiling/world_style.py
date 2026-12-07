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


def build_world_style_lead(ws: Any) -> str:
    """Build a deterministic style lead from an induced WorldSetting while keeping v3's detail/quality words."""
    tech = str(_field(ws, "tech_level", "pre_industrial") or "pre_industrial")
    tech_label = _TECH_LABELS.get(tech, tech.replace("_", " "))

    analogue_raw = _field(ws, "real_world_analogue")
    analogue = (
        analogue_raw.get("value", "") if isinstance(analogue_raw, dict) else getattr(analogue_raw, "value", "")
    )
    analogue = str(analogue or "").strip()
    if analogue.lower() in ("", "none", "n/a", "unknown"):
        analogue = tech_label

    lights = _claim_values(ws, "light_sources", limit=3)
    nouns: list[str] = []
    for grp in ("architecture", "dress", "everyday_objects"):
        for val in _claim_values(ws, grp, limit=2):
            if val not in nouns:
                nouns.append(val)
            if len(nouns) >= 4:
                break
        if len(nouns) >= 4:
            break

    parts = [f"{analogue} ({tech_label})"]
    if lights:
        parts.append("lit by " + ", ".join(lights))
    if nouns:
        parts.append("with " + ", ".join(nouns))
    world_prefix = ", ".join(parts)
    return f"{world_prefix} {V3_DETAIL_TAIL}"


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
