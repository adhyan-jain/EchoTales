"""Genre-neutral visual style anchor and scene-local context builders.

Replaces the previous static lead stub so per-novel rendering style comes from
either an explicit owner-set `style_override` (e.g. `StoryBibleSnapshot.style_override`)
or extracted world-context facts, and never hardcodes genre/novel vocabulary or
drags global outdoor clauses into indoor scenes (Spec 12).
"""

from __future__ import annotations

import re
from typing import Any

# Genre-neutral v3 rendering lead ported from scripts/ceiling/world_style.py
# (no scripts/ import; no novel- or genre-specific nouns).
V3_DETAIL_TAIL = (
    "painterly webtoon artwork, uniform crisp sepia-black ink lineart, "
    "deep chiaroscuro two-tone shadows, rich atmospheric lighting, "
    "clean edge-to-edge full-bleed illustration."
)
# The fallback is the v3 rendering medium, not a generic comic line: the 2026-12-18 RI ch1 chapter used
# "painterly comic artwork, crisp ink linework, balanced lighting" and came out as a flat western comic, far
# below the 2026-12-02 v3 sentinels the owner set as the bar. The tail names technique only, no genre noun.
NEUTRAL_STYLE_ANCHOR = V3_DETAIL_TAIL
# Kept as an alias for any caller referencing the legacy constant name.
STYLE_LEAD = NEUTRAL_STYLE_ANCHOR

# Ported locally from scripts/diagnostic/genre_profile.py because packages/pipeline
# must never import from scripts/.
TECH_LEVELS: tuple[str, ...] = (
    "pre_industrial",
    "early_industrial_steam",
    "late_industrial_electric",
    "modern_digital",
    "futuristic",
)

_TECH_LABELS: dict[str, str] = {
    "pre_industrial": "pre-industrial",
    "early_industrial_steam": "early-steam industrial",
    "late_industrial_electric": "late-industrial electric",
    "modern_digital": "modern digital",
    "futuristic": "futuristic",
}

# Ordered anachronism terms introduced at each tier; every tier strictly above the
# novel's induced tech_level becomes negative.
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

_MAX_ANCHOR_TOKENS = 14

_INDOOR_MARKERS = re.compile(
    r"\b(?:room|hall|chamber|corridor|hallway|office|apartment|cabin|cave|cellar|"
    r"bedroom|kitchen|tavern|interior|indoors|indoor|basement|attic|library|"
    r"classroom|dungeon|vault|study|dining|parlor|parlour|lobby|ward|prison|"
    r"cell|alcove|tunnel|bunker|inn|loft|closet|pantry|crypt|temple|shrine|church|"
    r"chapel|hut|tent|house|shop|warehouse)\b",
    re.IGNORECASE,
)

_OUTDOOR_MARKERS = re.compile(
    r"\b(?:street|road|cliff|cliffside|forest|woods|courtyard|sky|river|field|"
    r"mountain|mountains|plaza|alley|bridge|meadow|beach|ocean|sea|lake|valley|"
    r"desert|rooftop|roof|garden|park|square|harbor|harbour|port|trail|path|"
    r"hill|peak|wilderness|outdoors|outdoor|exterior|clearing|shore|dock|pier|yard)\b",
    re.IGNORECASE,
)


def _count_scope_markers(text: str) -> tuple[int, int]:
    if not text:
        return 0, 0
    return len(_INDOOR_MARKERS.findall(text)), len(_OUTDOOR_MARKERS.findall(text))


def classify_setting_scope(place: str, visual: str = "") -> str:
    """Classify a scene as 'indoor', 'outdoor', or 'unknown' from generic lexical cues.

    Checks `place` first so an indoor scene whose visual mentions looking out at
    the sky or a distant mountain is not misclassified as outdoor (Spec 12).
    """
    indoor, outdoor = _count_scope_markers(place or "")
    if indoor > outdoor:
        return "indoor"
    if outdoor > indoor:
        return "outdoor"
    indoor, outdoor = _count_scope_markers(visual or "")
    if indoor > outdoor:
        return "indoor"
    if outdoor > indoor:
        return "outdoor"
    return "unknown"


def filter_outdoor_descriptors(text: str) -> str:
    """Drop outdoor-only comma/semicolon clauses so global settings cannot drag indoor scenes outdoors."""
    if not text:
        return ""
    kept = [
        clause.strip()
        for clause in re.split(r"[,;]", text)
        if clause.strip() and not _OUTDOOR_MARKERS.search(clause)
    ]
    return ", ".join(kept)


def _trim_to_token_cap(text: str, max_tokens: int = _MAX_ANCHOR_TOKENS) -> str:
    clauses = [part.strip() for part in text.split(",") if part.strip()]
    kept: list[str] = []
    seen: set[str] = set()
    used = 0
    for clause in clauses:
        key = clause.casefold()
        if key in seen:
            continue
        words = clause.split()
        if used + len(words) <= max_tokens:
            kept.append(clause)
            seen.add(key)
            used += len(words)
        elif not kept:
            return " ".join(words[:max_tokens])
    return ", ".join(kept)


def _field(ws: Any, name: str, default: Any = None) -> Any:
    if isinstance(ws, dict):
        return ws.get(name, default)
    return getattr(ws, name, default)


def _claim_values(ws: Any, field_name: str, limit: int | None = None) -> list[str]:
    items = _field(ws, field_name) or []
    if isinstance(items, (str, dict)):
        items = [items]
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            val = item.strip()
        elif isinstance(item, dict):
            val = str(item.get("value", "")).strip()
        else:
            val = str(getattr(item, "value", "")).strip()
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


def _visual_phrase(source: Any, field: str) -> str:
    if not source:
        return ""
    pal = _field(source, field)
    if isinstance(pal, dict):
        val = pal.get("value", "")
    elif isinstance(pal, str):
        val = pal
    elif pal is not None:
        val = getattr(pal, "value", "")
    else:
        val = ""
    return _trim_phrase(str(val or ""), max_words=10, max_chars=72)


def _has_world_setting_facts(facts: dict) -> bool:
    if any(facts.get(k) for k in ("tech_level", "real_world_analogue", "visual_style")):
        return True
    return any(isinstance(facts.get(k), (list, tuple, dict)) and facts.get(k) for k in ("architecture", "dress"))


def build_era_material_phrase(ws: Any) -> str:
    """Return a concise era plus architecture/dress material phrase (no book-wide lights or locations)."""
    tech_raw = _field(ws, "tech_level")
    tech = str(tech_raw).strip() if tech_raw else ""
    tech_label = _TECH_LABELS.get(tech, tech.replace("_", " ")) if tech else ""

    analogue_raw = _field(ws, "real_world_analogue")
    if analogue_raw is None:
        analogue_raw = _field(ws, "era")
    if isinstance(analogue_raw, dict):
        analogue = str(analogue_raw.get("value", "")).strip()
    elif isinstance(analogue_raw, str):
        analogue = analogue_raw.strip()
    elif analogue_raw is not None:
        analogue = str(getattr(analogue_raw, "value", "")).strip()
    else:
        analogue = ""
    if analogue.lower() in ("", "none", "n/a", "unknown"):
        analogue = "" if (not tech or tech == "pre_industrial") else tech_label
    else:
        analogue = _trim_phrase(analogue, max_words=7, max_chars=52)

    era = analogue
    # Do not print "pre-industrial" into the positive prompt (v3 Rule C).
    if tech and tech != "pre_industrial" and tech_label and tech_label.lower() not in era.lower():
        era = f"{era} ({tech_label})" if era else tech_label

    materials: list[str] = []
    for grp in ("architecture", "architecture_hint", "dress", "wardrobe"):
        for val in _claim_values(ws, grp, limit=1):
            trimmed = _trim_phrase(val, max_words=4, max_chars=32)
            if trimmed and trimmed not in materials:
                materials.append(trimmed)
        if len(materials) >= 2:
            break

    parts = [p for p in (era, ", ".join(materials)) if p]
    return ", ".join(parts)


def build_world_style_lead(
    ws: Any,
    *,
    style_anchor: str = "",
    visual_style: Any = None,
) -> str:
    """Build a style lead keeping the anchor first, then palette and a short era/material phrase."""
    raw_medium = _field(ws, "medium")
    medium = raw_medium.strip() if isinstance(raw_medium, str) else ""
    anchor = (style_anchor or "").strip() or medium or V3_DETAIL_TAIL
    palette = _visual_phrase(visual_style, "palette") or _visual_phrase(ws, "palette")
    mood = _visual_phrase(visual_style, "lighting_mood")
    era_mat = build_era_material_phrase(ws)
    parts = [anchor]
    if palette:
        parts.append(f"{palette.rstrip('.')}.")
    if mood:
        parts.append(f"{mood.rstrip('.')}.")
    if era_mat:
        parts.append(f"{era_mat.rstrip('.')}.")
    return " ".join(parts)


def build_tech_negative_terms(ws: Any) -> list[str]:
    """Return anachronism negatives above `ws.tech_level`, plus clockwork props unless in-text.

    Returns [] when no known tech_level and no absent_things are supplied so an unknown
    setting never receives pre-industrial exclusions by default.
    """
    if not ws:
        return []
    tech_raw = _field(ws, "tech_level")
    tech = str(tech_raw).strip() if tech_raw else ""

    terms: list[str] = []
    seen: set[str] = set()

    def _add(term: str) -> None:
        key = term.strip().lower()
        if key and key not in seen:
            seen.add(key)
            terms.append(term.strip())

    if tech in TECH_LEVELS:
        level_idx = TECH_LEVELS.index(tech)
        for idx, (_tier, tier_terms) in enumerate(_TECH_TIER_NEGATIVES):
            if idx > level_idx:
                for term in tier_terms:
                    _add(term)

        # Exclude brass/clockwork contraption props unless the novel's own nouns mention them.
        noun_tokens = " ".join(
            val.lower()
            for grp in ("everyday_objects", "architecture", "transport", "dress")
            for val in _claim_values(ws, grp)
        )
        if not any(tok in noun_tokens for tok in _CLOCKWORK_TEXT_TOKENS):
            for term in _CLOCKWORK_NEGATIVES:
                _add(term)

    for item in _field(ws, "absent_things") or []:
        if isinstance(item, str) and item.strip():
            _add(item)

    return terms


def build_tech_negative_prompt(ws: Any) -> str:
    """Comma-separated negative prompt built from `build_tech_negative_terms`."""
    return ", ".join(build_tech_negative_terms(ws))


def derive_novel_style_anchor(
    facts: dict | None = None,
    *,
    style_override: str | None = None,
) -> str:
    """Build a rendering anchor with zero hardcoded genre terms.

    Priority (Spec 12 owner note + Finish 15 v3 fallback):
    1. Explicit per-novel `style_override` (also accepted as `facts["style_override"]`),
       used as the complete lead.
    2. When world-setting facts (`tech_level`, `real_world_analogue`, `visual_style`,
       or structured `architecture`/`dress`) are present, build the v3-style world lead
       from the novel's own era, tech level, architecture, palette, and medium.
    3. Compact flat rendering/world-context keys (`medium`, `era`, `palette`,
       `architecture_hint` / `architecture`, `wardrobe` / `colors_attire`), capped to 14 tokens.
    4. Neutral fallback `NEUTRAL_STYLE_ANCHOR` only when all of the above are absent.
    """
    override = style_override
    if not override and isinstance(facts, dict):
        raw_override = facts.get("style_override")
        if isinstance(raw_override, str) and raw_override.strip():
            override = raw_override
    if isinstance(override, str) and override.strip():
        return override.strip()

    if not isinstance(facts, dict) or not facts:
        return NEUTRAL_STYLE_ANCHOR

    if _has_world_setting_facts(facts):
        return build_world_style_lead(facts, visual_style=facts.get("visual_style"))

    ordered_keys = (
        ("medium",),
        ("era",),
        ("palette",),
        ("architecture_hint", "architecture"),
        ("wardrobe", "colors_attire"),
    )
    parts: list[str] = []
    for aliases in ordered_keys:
        for key in aliases:
            value = facts.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
                break
    if not parts:
        return NEUTRAL_STYLE_ANCHOR
    if not (isinstance(facts.get("medium"), str) and facts["medium"].strip()):
        # Without a medium the era words alone let the renderer fall back to its own default look.
        return f"{V3_DETAIL_TAIL} {_trim_to_token_cap(', '.join(parts))}"
    return _trim_to_token_cap(", ".join(parts))


def _scene_local_facts(
    extracted_facts: dict | None,
    target_blocks: set[int],
) -> tuple[str, list[str]]:
    """Extract wardrobe and props strictly from entries matching this scene's block span.

    Global unscoped props are never injected into a panel because earlier runs
    showed global genre props leaking into unrelated dialogue scenes (Spec 12).
    """
    if not isinstance(extracted_facts, dict) or not target_blocks:
        return "", []
    entries = extracted_facts.get("local_facts")
    if not isinstance(entries, list):
        return "", []
    wardrobes: list[str] = []
    props: list[str] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        if "block" in item and isinstance(item["block"], int):
            item_blocks = {item["block"]}
        elif isinstance(item.get("blocks"), (list, tuple, set)):
            item_blocks = {b for b in item["blocks"] if isinstance(b, int)}
        elif isinstance(item.get("block_from"), int) and isinstance(item.get("block_to"), int):
            item_blocks = set(range(item["block_from"], item["block_to"] + 1))
        else:
            continue
        if not item_blocks or not item_blocks <= target_blocks:
            continue
        wardrobe = item.get("wardrobe")
        if isinstance(wardrobe, str) and wardrobe.strip() and wardrobe.strip() not in wardrobes:
            wardrobes.append(wardrobe.strip())
        item_props = item.get("props")
        if isinstance(item_props, (list, tuple)):
            for prop in item_props:
                if isinstance(prop, str) and prop.strip() and prop.strip() not in props:
                    props.append(prop.strip())
        elif isinstance(item_props, str) and item_props.strip() and item_props.strip() not in props:
            props.append(item_props.strip())
    return ", ".join(wardrobes), props


def _normalized_words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(phrase and f" {phrase} " in f" {text} ")


_SCENE_TIME = re.compile(
    r"\b(?:dawn|sunrise|daybreak|midday|noon|afternoon|sunset|dusk|nightfall|midnight|"
    r"(?:early |late )?(?:morning|evening|night)|(?:am|pm) light)\b", re.IGNORECASE,
)


def _global_style_facts(facts: dict, scope: str) -> dict:
    # In the paired ablation, global light-source nouns introduced objects unrelated to the beat.
    # Keep scene nouns out of analogue, palette and mood even if the model repeats them there.
    scene_terms = {
        _normalized_words(value)
        for key in (
            "light_sources", "everyday_objects", "tech_artifacts", "architecture",
            "architecture_hint", "transport", "scene_terms",
        )
        for value in _claim_values(facts, key)
    }

    def compact(value: str) -> str:
        clauses = filter_outdoor_descriptors(value) if scope == "indoor" else value
        return ", ".join(
            clause.strip() for clause in re.split(r"[,;]", clauses) if clause.strip()
            and not _SCENE_TIME.search(clause)
            and not any(_contains_phrase(_normalized_words(clause), term) for term in scene_terms)
        )

    result = {key: value for key, value in facts.items() if key in (
        "medium", "style_override", "tech_level", "real_world_analogue", "era", "palette",
        "dress", "wardrobe", "colors_attire",
    )}
    for key in ("real_world_analogue", "era", "palette"):
        values = _claim_values(facts, key, limit=1)
        if values:
            result[key] = compact(values[0])
    if facts.get("visual_style"):
        result["visual_style"] = {
            key: compact(value) for key in ("palette", "lighting_mood")
            for value in _claim_values(facts["visual_style"], key, limit=1)
        }
    for key in ("dress", "wardrobe", "colors_attire"):
        if key in result:
            result[key] = [part for value in _claim_values(facts, key) if (part := compact(value))]
    return result


def scene_style(
    segment,
    panel,
    *,
    extracted_facts: dict | None = None,
    style_override: str | None = None,
    source_blocks: dict[int, str] | None = None,
) -> dict:
    """Assemble scene-local style metadata grounded in the panel and segment scope."""
    place = segment.place if segment else ""
    visual = panel.visual if panel else ""
    scope = classify_setting_scope(place, visual)
    facts = extracted_facts or {}
    anchor = derive_novel_style_anchor(_global_style_facts(facts, scope), style_override=style_override)
    if not style_override and not facts.get("style_override") and anchor.startswith(f"{V3_DETAIL_TAIL} "):
        # The paired V2 prompt restored colour. Put those cues next to the medium so the
        # neutral chiaroscuro wording does not dominate the opening style instruction.
        medium, _, detail = V3_DETAIL_TAIL.partition(", ")
        anchor = f"{medium}, {anchor[len(V3_DETAIL_TAIL) + 1:]} {detail}"

    setting_clause = ""
    if isinstance(extracted_facts, dict):
        raw_setting = extracted_facts.get("setting")
        if isinstance(raw_setting, str):
            setting_clause = raw_setting.strip()
    if scope == "indoor" and setting_clause:
        setting_clause = filter_outdoor_descriptors(setting_clause)

    # References use the earliest panel block as the disclosure cutoff. A later block in a
    # multi-block panel must not introduce a prop or identify a deliberately withheld person.
    target_blocks = {min(panel.source_blocks)} if panel and panel.source_blocks and not panel.withheld else set()
    local_text = [_normalized_words((source_blocks or {}).get(block, "")) for block in target_blocks]
    light_sources = [
        value for value in _claim_values(facts, "light_sources")
        if any(_contains_phrase(text, _normalized_words(value)) for text in local_text)
    ]
    wardrobe_clause, local_props = _scene_local_facts(facts, target_blocks)

    return {
        "lead": anchor,
        "negative": build_tech_negative_prompt(extracted_facts),
        "place": place,
        "setting": setting_clause,
        "wardrobe": wardrobe_clause,
        "lighting": ", ".join(light_sources),
        "mood": panel.emotion if panel else "",
        "props": local_props,
        "scope": scope,
    }
