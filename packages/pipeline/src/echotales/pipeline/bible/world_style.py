"""Genre-neutral visual style anchor and scene-local context builders.

Replaces the previous static lead stub so per-novel rendering style comes from
either an explicit owner-set `style_override` (e.g. `StoryBibleSnapshot.style_override`)
or extracted world-context facts, and never hardcodes genre/novel vocabulary or
drags global outdoor clauses into indoor scenes (Spec 12).
"""

from __future__ import annotations

import json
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

# An approved palette can compete with local light. The 2026-12-21 GPU
# comparison showed that the lead still needs its full ink linework wording.
_COLOUR = re.compile(
    r"\b(?:amber|azure|beige|black|blue|bronze|brown|burgundy|copper|cream|crimson|cyan|"
    r"gold(?:en)?|gr[ae]y|green|indigo|ivory|jade|lavender|magenta|maroon|ochre|olive|orange|"
    r"pink|purple|red|scarlet|sepia|silver|teal|turquoise|vermili?on|violet|white|yellow)\b", re.I,
)
_GARMENT = re.compile(
    r"\b(?:attire|clothes|clothing|dress(?:es)?|garments?|gowns?|outfits?|robes?|coats?|jackets?|"
    r"tunics?|shirts?|blouses?|suits?|cloaks?|trousers|pants|skirts?|vests?|uniforms?|"
    r"wraps?|mantles?|saris?|kimonos?|overalls|jerseys?|sweaters?|leggings|armou?r)\b", re.I,
)
_ACCESSORY = re.compile(
    r"\b(?:crowns?|tiaras?|diadems?|headpieces?|headwear|hats?|caps?|helmets?|veils?|"
    r"hair ?pins?|hair ?ornaments?|jewel(?:le)?ry|necklaces?|earrings?|bracelets?|rings?|"
    r"pendants?|brooch(?:es)?|sashes?|belts?|scarves|scarfs?|gloves?|boots?|shoes?|sandals?|sneakers?)\b", re.I,
)
_TECHNIQUE = re.compile(
    r"\b(?:ink|line[ -]?(?:art|work|weight)|chiaroscuro|hatching|brushwork|watercolou?r|"
    r"painterly|drawn|illustration|artwork|webtoon|shading|charcoal|paint(?:ed|ing)?|atmospheric lighting)\b", re.I,
)
_ERA = re.compile(r"\b(?:era|period|century|age|medieval|ancient|modern|pre-industrial|historical)\b", re.I)
_PALETTE = re.compile(r"\b(?:palette|colou?rs?|tones?|hues?|undertones?)\b", re.I)
_SKY_SCENERY = re.compile(r"\b(?:clouds?|sky|horizon|sunlight|sunbeams?|sunset|sunrise|rainbows?)\b", re.I)
_CLAUSES = re.compile(r"\s*[,;]\s*|(?<=[.!?])\s+")
_STYLE_CLAUSES = re.compile(r"(\s*[,;]\s*|(?<=[.!?])\s+)")
_WORLD = re.compile(r"\b(?:world|setting)\b", re.I)
_DRESS_JOIN = re.compile(r"(\s+(?:and|with)\s+)", re.I)
_DRESS_PREDICATE = re.compile(r"\b(?:wears?|wearing|wore|dressed|clad|outfitted|is|are|was|were|features?|includes?)\b", re.I)
_COLOUR_GROUP = rf"{_COLOUR.pattern}(?:(?:-|[ \t]+(?:and[ \t]+)?){_COLOUR.pattern})*"
_PALETTE_INK = re.compile(rf"{_COLOUR_GROUP}-and-(?=ink\b)", re.I)
_PALETTE_TAIL = re.compile(rf"\s+and\s+{_COLOUR_GROUP}(?=[.!?]?$)", re.I)
_COLOUR_ADJECTIVE = re.compile(rf"{_COLOUR_GROUP}(?:-|[ \t]+)?", re.I)


def _phrases(text: str) -> list[str]:
    return [part.strip(" .") for part in _CLAUSES.split(text) if part.strip(" .")]


def _dress_parts(text: str) -> tuple[list[str], list[str]]:
    garments, accessories = [], []
    for phrase in _phrases(text):
        # A material conjunction in “silk and linen robes” belongs to one item.
        head, *rest = _DRESS_JOIN.split(phrase)
        items = [head]
        for separator, tail in zip(rest[::2], rest[1::2], strict=True):
            if (_GARMENT.search(items[-1]) or _ACCESSORY.search(items[-1])) and (
                _GARMENT.search(tail) or _ACCESSORY.search(tail)
            ):
                items.append(tail)
            else:
                items[-1] += separator + tail
        for item in items:
            if _ACCESSORY.search(item):
                accessories.append(item)
            elif _GARMENT.search(item):
                garments.append(item)
    return garments, accessories


def _dress_only(clause: str) -> bool:
    # A “with” clause can attach dress to a setting. Fall back unless its head names dress.
    prefix = re.split(r"\s+with\s+", clause, maxsplit=1, flags=re.I)[0]
    return bool((_GARMENT.search(prefix) or _ACCESSORY.search(prefix)) and ":" not in clause and not (
        _TECHNIQUE.search(clause) or _PALETTE.search(clause) or _WORLD.search(clause)
        or _SKY_SCENERY.search(clause) or _OUTDOOR_MARKERS.search(clause) or _DRESS_PREDICATE.search(clause)
    ))


def _grade_approved_clause(clause: str, *, palette: bool = False) -> str:
    if not _COLOUR.search(clause):
        return clause
    if _TECHNIQUE.search(clause):
        # An explicit colour-and-ink palette yields while coloured ink lineart remains.
        return _PALETTE_TAIL.sub("", _PALETTE_INK.sub("", clause))
    if _ERA.search(clause) or _WORLD.search(clause):
        return clause
    stripped = _COLOUR_ADJECTIVE.sub("", clause).rstrip()
    colour_only = not re.sub(r"\band\b|[\s,;.!?-]", "", stripped, flags=re.I)
    if palette or colour_only or _PALETTE.search(clause) or _SKY_SCENERY.search(clause):
        return "" if colour_only else stripped
    return clause


def _split_legacy_style(text: str) -> tuple[dict[str, str], list[str]]:
    # The matched GPU run lost “uniform crisp … ink lineart” to the clothing
    # matcher and reduced the setting sentence to “ancient”. Only lift dress
    # with clear boundaries, and retain the original separators between clauses.
    lead, graded, dress, diagnostics = [], [], [], []
    separator = ""
    clauses = _STYLE_CLAUSES.split(text)
    i = 0
    while i < len(clauses):
        clause = clauses[i]
        next_i = i + 2
        head, colon, tail = clause.partition(":")
        if colon and (_WORLD.search(head) or _ERA.search(head)) and not (_GARMENT.search(head) or _ACCESSORY.search(head)):
            # A colon can introduce a dress list that runs to the end of the sentence.
            items = [tail.strip()]
            while next_i < len(clauses) and not clauses[next_i - 2].endswith((".", "!", "?")):
                if not clauses[next_i - 1].strip():
                    break
                items.append(clauses[next_i])
                next_i += 2
            if all(_dress_only(item) for item in items):
                clause = head
                dress.extend(items)
            else:
                return {"lead": text, "graded_lead": text, "dress": ""}, ["ambiguous legacy style list after colon"]
        elif _dress_only(clause):
            dress.append(clause)
            clause = ""
        else:
            # “Uniform” also modifies linework. Its presence alone is insufficient to infer clothing.
            apparel = re.sub(r"\buniform(?=\s+\w)", "", clause, flags=re.I) if _TECHNIQUE.search(clause) else clause
            if _GARMENT.search(apparel) or _ACCESSORY.search(apparel):
                return {"lead": text, "graded_lead": text, "dress": ""}, ["ambiguous legacy style clause mixes dress with other instructions"]
            if _TECHNIQUE.search(clause) and _SKY_SCENERY.search(clause):
                return {"lead": text, "graded_lead": text, "dress": ""}, ["ambiguous legacy style clause mixes technique and scenery"]
            if clause and not any(pattern.search(clause) for pattern in (
                _TECHNIQUE, _COLOUR, _PALETTE, _ERA, _WORLD, _OUTDOOR_MARKERS, _SCENE_TIME, _LIGHT_SOURCE,
            )):
                diagnostics.append("unclassified legacy style clause")
        following = clauses[next_i - 1] if next_i - 1 < len(clauses) else ""
        if following and not following.strip() and not clause.endswith((".", "!", "?")):
            # A removed dress item can carry the separator before the next sentence.
            punctuation = clauses[next_i - 2][-1:]
            if clause:
                clause += punctuation
            else:
                for parts in (lead, graded):
                    if parts and not parts[-1][1].endswith((".", "!", "?")):
                        prior_separator, prior_clause = parts[-1]
                        parts[-1] = prior_separator, prior_clause + punctuation
        if clause:
            lead.append((separator, clause))
            if graded_clause := _grade_approved_clause(clause):
                graded.append((separator, graded_clause))
        separator = following
        i = next_i

    def join(parts):
        return "".join((sep if index else "") + clause for index, (sep, clause) in enumerate(parts))

    return {"lead": join(lead), "graded_lead": join(graded), "dress": ", ".join(dress)}, list(dict.fromkeys(diagnostics))


def split_approved_style(text: str, *, strict: bool = False) -> tuple[dict[str, str], list[str]]:
    # Keep validating the explicit field format accepted by the style CLI.
    fields = {"medium": "", "palette": "", "dress": "", "era": ""}
    if text.lstrip().startswith("{"):
        try:
            value = json.loads(text)
            if (not isinstance(value, dict) or not value or value.keys() - fields.keys()
                    or any(not isinstance(part, str) for part in value.values())
                    or not any(part.strip() for part in value.values())):
                raise ValueError("Expected style JSON with nonempty medium, palette, dress or era text")
        except ValueError:
            if strict:
                raise
            return fields, ["invalid structured style"]
        return fields | {key: part.strip() for key, part in value.items()}, []

    return _split_legacy_style(text)


_QUOTED = re.compile(r'“[^”]*”|"[^"]*"|‘[^’]*’|(?<!\w)\'[^\'\n]*\'(?!\w)')
_UNASSERTED = re.compile(
    r"\b(?:if|unless|would|could|might|may|perhaps|maybe|imagin\w*|dream\w*|hope[ds]?|"
    r"remember\w*|wish\w*|will|tomorrow|later|until|before|no|not|never|without|"
    r"unlit|extinguish\w*|snuff\w*|went out)\b", re.I,
)
_AMBIENT = {
    "afternoon": r"afternoon",
    "sunset": r"sunset|sun\s+(?:sets?|setting|sank|sinks?|went down)",
    "dusk": r"dusk|twilight",
    "night": r"night(?:fall)?|midnight|after dark",
    "morning": r"morning|dawn|sunrise|daybreak",
    "daytime": r"daytime|midday|noon|daylight",
}
_MOON = re.compile(r"\b(?:moonlight|moonlit|moon[- ]light|light of the moon)\b", re.I)
_RAIN = re.compile(r"\b(?:rain(?:s|ed|ing|y)?|downpour|rainfall|rain[- ]washed)\b", re.I)
_LIGHT_SOURCE = re.compile(
    r"\b(?:sunlight|candle(?:s|lit|light)?|lantern(?:s|lit|light)?|torches|torch(?:lit|light)?|"
    r"(?:oil |gas )?lamps?|firelight|firelit|electric (?:bulbs?|light))\b", re.I,
)
_LIT = re.compile(r"\b(?:burn\w*|glow\w*|flicker\w*|shin\w*|lit|light(?:s|ed|ing)|"
                  r"cast\w*|flame\w*|illuminat\w*|pool\w*|gleam\w*)\b", re.I)
_PROGRESSION = ("afternoon", "sunset", "dusk", "night")


def narrated_clauses(text: str) -> list[str]:
    # Quoted or imagined light in narration is unsafe evidence for the current image.
    return [part for part in _phrases(_QUOTED.sub(" ", text)) if not _UNASSERTED.search(part)]


def _light_cues(clauses: list[str]) -> dict[str, str]:
    cues = {}
    for clause in clauses:
        periods = [key for key, pattern in _AMBIENT.items() if re.search(rf"\b(?:{pattern})\b", clause, re.I)]
        if len(periods) == 1:
            cues["time"] = periods[0]
        if _MOON.search(clause):
            cues["moon"] = "moonlight"
        for match in _LIGHT_SOURCE.finditer(clause):
            source = match.group().lower()
            if not (source.endswith(("lit", "light")) or _LIT.search(clause)):
                continue
            noun = re.sub(r"(?:lit|light)$", "", source)
            if noun and not source.startswith(("sun", "electric")):
                cues["warm"] = "torch" if noun == "torches" else noun.rstrip("s")
                break
    return cues


def _source_noun(warm: str, lights: tuple[str, ...]) -> str:
    # "many lights" names no source; "candle" or "lanterns" does.
    if warm:
        return warm
    for light in lights:
        noun = light.split()[-1].lower()
        if not noun.endswith(("light", "lights", "glow")):
            return "torch" if noun == "torches" else noun.rstrip("s")
    return ""


# Every grade names its colour: grades naming none ("Cool diffuse rain light") drew lit halls and rain grey.
def _grade(scope: str, time: str, moon: bool, rain: bool, warm: str, lights: tuple[str, ...] = (), *,
           opening: str = "", rain_outside: bool = False) -> str:
    # Cliff v6 held its approved look. Step the ambient grade only when the story
    # actually advances, while keeping practical lights independent of the sky.
    # A rainy opening once graded a lit indoor prayer "Cool rain light": rain never outranks an interior.
    rain = rain and scope != "indoor"
    noun = _source_noun(warm, lights)
    point = f"{noun} light" if noun else "light"
    if moon or (rain and time != "night"):
        cool = "Cool silver-blue moonlight and deep shadows" if moon else "Cool slate-blue diffuse rain light"
        if moon and rain:
            cool += " in the rain"
        return f"Warm {warm} glow against {cool.lower()}" if warm else cool
    if rain:
        return (f"Small warm points of {point} in a slate-blue rain night" if warm or lights
                else "Slate-blue rain night, deep black shadows")
    if warm or (scope == "indoor" and lights):
        source = f"{noun} " if noun else ""
        overhead = " overhead" if scope == "indoor" else ""
        lit = f"Warm amber-gold {source}light on faces and cloth, deep umber-black shadows{overhead}"
        if scope == "indoor" and opening and (time == "night" or rain_outside):
            outside = " ".join(filter(None, ["rain" if rain_outside else "", "night" if time == "night" else ""]))
            lit += f", cool slate-blue {outside} outside the {opening}"
        return lit
    if scope == "indoor":
        return {
            "night": "Dim slate-blue night light, deep black shadows",
            "dusk": "Deep blood-red dusk light indoors, long black shadows",
            "sunset": "Warm orange-red sunset light indoors, long black shadows",
            "afternoon": "Soft golden afternoon light indoors",
            "morning": "Soft pale gold morning light indoors", "daytime": "Warm diffuse daylight indoors",
        }.get(time, "")
    if time == "night" and lights:
        return f"Small warm points of {point} in a slate-blue night"
    return {
        "afternoon": "Slanting golden afternoon sunlight with long shadows",
        "sunset": "Burning orange-red sunset sky, warm rim light, long black shadows",
        "dusk": "Deep blood-red dusk sky, crimson rim light, long black shadows",
        "night": "Slate-blue night, deep black shadows",
        "morning": "Soft pale gold morning light", "daytime": "Clear warm daylight, natural colour",
    }.get(time, "")


def grade_colour(grade: str) -> str:
    """The scene's own colour, for a lead written as "<colour>-and-ink"; "" when the grade states none."""
    lowered = grade.lower()
    for colour, words in (("amber", ("amber", "gold")), ("crimson", ("-red",)), ("slate-blue", ("-blue",))):
        if any(word in lowered for word in words):
            return colour
    return ""


# Claims no time, lamp or weather, so it can stand in any scene the text leaves unlit.
_FALLBACK_LIGHT = {"indoor": "Muted warm amber ambient light, deep umber shadows"}
_FALLBACK_ELSEWHERE = "Natural colour in soft directional light, deep shadows"
FALLBACK_LIGHTS = (*_FALLBACK_LIGHT.values(), _FALLBACK_ELSEWHERE)
_SIMULTANEOUS = re.compile(r"\b(?:at (?:the|that) (?:very )?same (?:moment|time|instant)|meanwhile)\b", re.I)


def scene_lighting_map(board, source_blocks: dict[int, str], reviewed: dict, frames: dict) -> dict[str, str]:
    # Reviewed v6 scenes omit story_time. Keep state per segment with its first
    # disclosed block as the only local evidence, resetting at scene cuts. Weather, enclosure and lamps
    # come from the panel's resolved scene frame, never from a per-segment rain accumulator.
    segments = {segment.segment_id: segment for segment in board.segments}
    grades = {}
    unlit = []  # drawn panels of the segment layer that nothing lit yet
    stated = []  # (panel_id, segment_id, place start, time)
    last_segment = None
    time = ""
    for panel in board.panels:
        segment = segments.get(panel.segment_id)
        frame = frames[panel.panel_id]
        if panel.segment_id != last_segment:
            # Night was lost where the text says a new scene happens at the very same moment.
            opening = narrated_clauses(source_blocks.get(min(panel.source_blocks), "")) if panel.source_blocks else []
            time = time if _SIMULTANEOUS.search(" ".join(opening)) else ""
            warm, moon, lit = "", False, ()
            latest, since = -1, frame.since
            last_segment = panel.segment_id
        if frame.since != since:
            warm, moon, lit, since = "", False, (), frame.since  # a place change leaves the old place's lamps behind
        if panel.withheld or panel.shape == "text_only" or panel.layer in {"imagined", "dream"}:
            grades[panel.panel_id] = ""
            continue
        if not segment or not panel.source_blocks or panel.layer != segment.layer:
            grades[panel.panel_id] = _FALLBACK_LIGHT.get(frame.scope, _FALLBACK_ELSEWHERE)
            continue
        first = min(panel.source_blocks)
        scope = frame.scope
        source = _light_cues(narrated_clauses(source_blocks.get(first, "")))
        settings = [
            row["clause"]
            for row in reviewed.get(panel.panel_id, {}).values()
            if row["kind"] == "setting" and (row.get("setting_scope") in (None, scope) or scope == "unknown")
        ]
        reviewed_cues = _light_cues([part for clause in settings for part in narrated_clauses(clause)])
        visual = _light_cues(narrated_clauses(panel.visual))
        # A board cue may disambiguate local narration, but cannot reveal a later block's lamp.
        grounded = {key: val for key, val in visual.items() if source.get(key) == val}
        cues = grounded | source | reviewed_cues
        if first >= latest:
            candidate = cues.get("time") or ("" if time else _light_cues(narrated_clauses(segment.story_time)).get("time", ""))
            # A chapter's "late in the night" opened no panel, so reading first blocks alone lost the night.
            for later in sorted(panel.source_blocks)[1:]:
                candidate = _light_cues(narrated_clauses(source_blocks.get(later, ""))).get("time", candidate)
            if "moon" in cues and not candidate:
                candidate = "night"
            if candidate:
                if time in _PROGRESSION:
                    if candidate in _PROGRESSION and _PROGRESSION.index(candidate) >= _PROGRESSION.index(time):
                        time = candidate
                else:
                    time = candidate
            warm = cues.get("warm", warm)
            moon = "moon" in cues or moon
            # Lamps stated in this panel's own block join those of earlier panels in the same place.
            lit = (*lit, *(light for light in frame.lights if light not in lit))
            latest = first
        grades[panel.panel_id] = _grade(scope, time, moon, frame.ambient_rain, warm, lit, opening=frame.opening,
                                        rain_outside=bool(_RAIN.search(frame.weather)))
        stated.append((panel.panel_id, panel.segment_id, frame.since, time))
        if not grades[panel.panel_id]:
            unlit.append(len(stated) - 1)
    # Ungraded panels were drawn with the raw approved lead, so the light the segment states later applies from its
    # start: lamps and weather within one place, the time of day across places. Never from another segment.
    for index in unlit:
        panel_id, segment_id, since, _ = stated[index]
        frame = frames[panel_id]
        borrowed = ""
        for other, other_segment, other_since, other_time in stated[index + 1:]:
            if other_segment != segment_id or not grades[other]:
                continue
            borrowed = grades[other] if other_since == since else _grade(frame.scope, other_time, False, False, "")
            if borrowed:
                break
        grades[panel_id] = borrowed or _FALLBACK_LIGHT.get(frame.scope, _FALLBACK_ELSEWHERE)
    return grades


def project_panel_light_text(text: str, evidence: str, *, withheld: bool, frame) -> str:
    # A first-block grade alone would still let future sources through the
    # protected visual field. Strip only clauses containing unsupported light cues.
    # A rain clause the frame cannot see (indoors without a stated opening) is as unsupported as a lamp.
    trusted = " ".join(narrated_clauses(evidence))
    cues = _light_cues(narrated_clauses(evidence))
    kept = []
    for clause in _phrases(text):
        if _RAIN.search(clause) and not frame.rain_visible:
            continue
        lights = [*_LIGHT_SOURCE.findall(clause), *_MOON.findall(clause)]
        if not lights:
            kept.append(clause)
            continue
        if not withheld and not _UNASSERTED.search(clause) and not _QUOTED.search(clause) and all(
            _contains_phrase(_normalized_words(trusted), _normalized_words(light))
            or (_MOON.fullmatch(light) and "moon" in cues)
            or (cues.get("warm") and light.casefold().startswith(cues["warm"]))
            for light in lights
        ):
            kept.append(clause)
    return ", ".join(kept) if len(kept) != len(_phrases(text)) else text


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
    style_override: str | dict | None = None,
    source_blocks: dict[int, str] | None = None,
    grade: str = "",
    frame=None,
) -> dict:
    """Assemble scene-local style metadata grounded in the panel and segment scope."""
    place = segment.place if segment else ""
    visual = panel.visual if panel else ""
    scope = frame.scope if frame is not None else classify_setting_scope(place, visual)
    facts = extracted_facts or {}
    global_facts = _global_style_facts(facts, scope)
    dress = [value for key in ("dress", "wardrobe", "colors_attire") for value in _claim_values(global_facts, key)]
    for key in ("dress", "wardrobe", "colors_attire"):
        global_facts.pop(key, None)

    # References use the earliest panel block as the disclosure cutoff. A later block in a
    # multi-block panel must not introduce a prop or identify a deliberately withheld person.
    target_blocks = {min(panel.source_blocks)} if panel and panel.source_blocks and not panel.withheld else set()
    local_text = [
        _normalized_words(" ".join(narrated_clauses((source_blocks or {}).get(block, "")))) for block in target_blocks
    ]
    light_sources = [
        value for value in _claim_values(facts, "light_sources")
        if any(_contains_phrase(text, _normalized_words(value)) for text in local_text)
    ]
    wardrobe_clause, local_props = _scene_local_facts(facts, target_blocks)
    override = style_override or global_facts.pop("style_override", None)
    if override:
        approved = split_approved_style(override)[0] if isinstance(override, str) else override
        if "lead" in approved:
            anchor = approved["graded_lead" if grade else "lead"] or NEUTRAL_STYLE_ANCHOR
            # Cut to a bare "ink", the lead was read as an ink painting and the panels came out grey.
            colour = grade_colour(grade)
            if colour and _PALETTE_INK.search(approved["lead"]):
                anchor = re.sub(r"\b(?=ink\b)", f"{colour}-and-", anchor, count=1, flags=re.I)
        else:
            medium, palette = approved["medium"], approved["palette"]
            if grade:
                medium = _grade_approved_clause(medium)
                palette = _grade_approved_clause(palette, palette=True)
            anchor = ", ".join(filter(None, [medium or NEUTRAL_STYLE_ANCHOR, palette, approved["era"]]))
        dress = [approved["dress"]]
    else:
        if grade and grade not in FALLBACK_LIGHTS:
            global_facts.pop("palette", None)
            if isinstance(global_facts.get("visual_style"), dict):
                vs = {k: v for k, v in global_facts["visual_style"].items() if k != "palette"}
                if vs:
                    global_facts["visual_style"] = vs
                else:
                    global_facts.pop("visual_style", None)
        anchor = derive_novel_style_anchor(global_facts)
    if not override and anchor.startswith(f"{V3_DETAIL_TAIL} "):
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

    garments, accessories = _dress_parts(", ".join([wardrobe_clause, *dress]))
    lighting = ", ".join(filter(None, [
        grade, *(source for source in light_sources
                 if not _contains_phrase(_normalized_words(grade), _normalized_words(source))),
    ]))

    return {
        "lead": anchor,
        "negative": build_tech_negative_prompt(extracted_facts),
        "place": place,
        "setting": setting_clause,
        "wardrobe": wardrobe_clause,
        "wardrobe_defaults": list(dict.fromkeys(garments)),
        "accessory_defaults": list(dict.fromkeys(accessories)),
        "lighting": lighting,
        "mood": panel.emotion if panel else "",
        "props": local_props,
        "scope": scope,
    }
