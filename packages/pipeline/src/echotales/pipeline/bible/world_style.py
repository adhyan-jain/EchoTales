"""Genre-neutral visual style anchor and scene-local context builders.

Replaces the previous static lead stub so per-novel rendering style comes from
either an explicit owner-set `style_override` (e.g. `StoryBibleSnapshot.style_override`)
or extracted world-context facts, and never hardcodes genre/novel vocabulary or
drags global outdoor clauses into indoor scenes (Spec 12).
"""

from __future__ import annotations

import re

NEUTRAL_STYLE_ANCHOR = "painterly comic artwork, crisp ink linework, balanced lighting"
# Kept as an alias for any caller referencing the legacy constant name.
STYLE_LEAD = NEUTRAL_STYLE_ANCHOR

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


def derive_novel_style_anchor(
    facts: dict | None = None,
    *,
    style_override: str | None = None,
) -> str:
    """Build a compact (<= 14 token) rendering anchor with zero hardcoded genre terms.

    Priority (Spec 12 owner note):
    1. Explicit per-novel `style_override` (owner taste choice; also accepted as
       `facts["style_override"]`).
    2. Extracted rendering/world-context keys (`medium`, `era`, `palette`,
       `architecture_hint` / `architecture`, `wardrobe` / `colors_attire`).
    3. Neutral fallback `NEUTRAL_STYLE_ANCHOR` only when both are absent.
    """
    override = style_override
    if not override and isinstance(facts, dict):
        raw_override = facts.get("style_override")
        if isinstance(raw_override, str) and raw_override.strip():
            override = raw_override
    if isinstance(override, str) and override.strip():
        return _trim_to_token_cap(override.strip())

    if not isinstance(facts, dict) or not facts:
        return NEUTRAL_STYLE_ANCHOR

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
        if not (item_blocks & target_blocks):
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


def scene_style(
    segment,
    panel,
    *,
    extracted_facts: dict | None = None,
    style_override: str | None = None,
) -> dict:
    """Assemble scene-local style metadata grounded in the panel and segment scope."""
    place = segment.place if segment else ""
    visual = panel.visual if panel else ""
    scope = classify_setting_scope(place, visual)
    anchor = derive_novel_style_anchor(extracted_facts, style_override=style_override)

    setting_clause = ""
    if isinstance(extracted_facts, dict):
        raw_setting = extracted_facts.get("setting")
        if isinstance(raw_setting, str):
            setting_clause = raw_setting.strip()
    if scope == "indoor" and setting_clause:
        setting_clause = filter_outdoor_descriptors(setting_clause)

    target_blocks = set(panel.source_blocks) if (panel and panel.source_blocks) else (
        set(range(segment.block_from, segment.block_to + 1)) if segment else set()
    )
    wardrobe_clause, local_props = _scene_local_facts(extracted_facts, target_blocks)

    return {
        "lead": anchor,
        "place": place,
        "setting": setting_clause,
        "wardrobe": wardrobe_clause,
        "mood": panel.emotion if panel else "",
        "props": local_props,
        "scope": scope,
    }
