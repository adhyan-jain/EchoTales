"""Prefix-causal, text-grounded inputs for character design."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from echotales.core.epoch_traits import epoch_traits
from echotales.core.models import Attribute, DiscoursePosition


@dataclass(frozen=True)
class AttestedTrait:
    value: str
    source_fact_id: int | None


@dataclass
class DesignBrief:
    character_id: str
    position: float
    traits: dict[str, AttestedTrait] = field(default_factory=dict)
    gaps: list[str] = field(default_factory=list)
    # Generated choices remain separate from evidence and are scoped by the caller's scene.
    design: dict[str, Any] = field(default_factory=dict)


_ALIASES = {
    "age_band": ("age_band",),
    "outfit": ("attire", "typical_attire", "outfit"),
    "hair": ("hair", "hair_colour", "hair_color"),
    "build": ("build",),
    "eye_colour": ("eye_colour", "eye_color"),
    "signature_item": ("signature_item", "signature_items"),
    "silhouette": ("silhouette",),
    "palette": ("palette",),
    "posture": ("posture",),
}


def build_design_brief(
    facts: Iterable[Mapping[str, Any] | Attribute], character_id: str, position: float
) -> DesignBrief:
    """Build a brief from serialized Attribute records, with chapter-based knowledge cutoff."""
    attributes = [f if isinstance(f, Attribute) else Attribute.model_validate(f) for f in facts]
    knowledge = DiscoursePosition(chapter=int(position))
    traits: dict[str, AttestedTrait] = {}
    # Reusing the selector also preserves observer, retraction, and certainty semantics.
    for slot, keys in _ALIASES.items():
        candidates = [f.model_copy(update={"key": "age_band"}) for f in attributes if f.key in keys]
        result = epoch_traits(candidates, character_id, position, knowledge_pos=knowledge)
        value = result["age_band"]
        if value is not None:
            ids = result["source_fact_ids"]
            traits[slot] = AttestedTrait(value, ids[0] if ids else None)
    gaps = [
        slot
        for slot in ("silhouette", "palette", "signature_item", "posture")
        if slot not in traits
    ]
    return DesignBrief(character_id, position, traits, gaps)


def render_llm_request(
    brief: DesignBrief, genre_lead: str | None, avoid: list[dict[str, Any]] | None = None
) -> str:
    """Ask a local model for inferred slots without mixing them with evidence."""
    constraints = json.dumps({k: v.value for k, v in brief.traits.items()}, ensure_ascii=False)
    lead = f"\nStyle guidance: {genre_lead}" if genre_lead else ""
    return (
        f"Hard constraints (attested traits): {constraints}.\n"
        f"Fill only these gaps: {json.dumps(brief.gaps)}. "
        "The palette, if requested, must contain exactly three colours. "
        "Choices must be compatible with all hard constraints. "
        "Return a JSON object containing only the gap slots. "
        "Do not invent names or plot." + lead
        + ("\nMust differ from these in palette, silhouette and signature item: "
           + json.dumps(avoid, ensure_ascii=False) if avoid else "")
    )


_COLOURS = frozenset(
    [
        "burgundy",
        "charcoal",
        "black",
        "brown",
        "blond",
        "blonde",
        "red",
        "white",
        "grey",
        "gray",
        "silver",
        "gold",
        "golden",
        "blue",
        "green",
        "purple",
        "pink",
        "orange",
        "auburn",
        "ginger",
    ]
)
_AGES = frozenset(
    ["child", "infant", "toddler", "teenager", "teen", "adolescent", "adult", "elderly", "senior"]
)
_CLOTHES = frozenset(
    [
        "shirt",
        "coat",
        "jacket",
        "dress",
        "robe",
        "robes",
        "tunic",
        "uniform",
        "suit",
        "cloak",
        "trousers",
        "pants",
        "skirt",
        "armor",
        "armour",
    ]
)


def _words(value: str) -> set[str]:
    return set(re.findall(r"[a-z]+", value.lower()))


def check_design_against_brief(
    brief: DesignBrief, design_json: Mapping[str, Any] | str
) -> list[str]:
    """Flag explicit conflicting values; free-text detection is necessarily heuristic."""
    design = json.loads(design_json) if isinstance(design_json, str) else design_json
    conflicts: list[str] = []
    for slot, vocabulary in (("hair", _COLOURS), ("age_band", _AGES), ("outfit", _CLOTHES)):
        if slot not in brief.traits:
            continue
        expected = _words(brief.traits[slot].value) & vocabulary
        for key, value in design.items():
            text = str(value).lower()
            direct = key.lower() in {slot, "hair_color", "hair_colour", "attire"}
            context = (
                (slot == "hair" and "hair" in text)
                or (slot == "age_band" and bool(_words(text) & _AGES))
                or (slot == "outfit" and bool(_words(text) & _CLOTHES))
            )
            found = _words(text) & vocabulary
            if (direct and text.strip() and expected and found and found - expected) or (
                context and expected and found and found - expected
            ):
                conflicts.append(f"{key} contradicts attested {slot}")
    return conflicts


# The first real run repeated generic palettes, silhouettes and items across characters.
_STOP_WORDS = frozenset(["a", "an", "the", "with", "and", "or", "of", "in", "on", "for", "to", "is", "wearing", "has"])
_COLOUR_ALIASES = {"gray": "grey", "golden": "gold"}


def distinctness_report(briefs: Iterable[DesignBrief]) -> list[dict[str, Any]]:
    """Report each pair and every comparable slot that overlaps substantially."""
    items = list(briefs)
    report = []

    def tokens(brief: DesignBrief, slot: str) -> set[str]:
        value = brief.design.get(slot, brief.traits.get(slot))
        if isinstance(value, AttestedTrait):
            value = value.value
        words = _words(str(value)) if value else set()
        if slot == "palette":
            return {_COLOUR_ALIASES.get(w, w) for w in words if w in _COLOURS}
        return words - _STOP_WORDS

    def head(brief: DesignBrief) -> str | None:
        value = brief.design.get("signature_item", brief.traits.get("signature_item"))
        if isinstance(value, AttestedTrait):
            value = value.value
        words = re.findall(r"[a-z]+", str(value).lower()) if value else []
        # Descriptions commonly attach a qualifier after the item's noun.
        for marker in ("with", "of", "in"):
            if marker in words:
                words = words[:words.index(marker)]
        words = [w for w in words if w not in _STOP_WORDS]
        return words[-1].removesuffix("s") if words else None

    for i, left in enumerate(items):
        for right in items[i + 1:]:
            if left.character_id == right.character_id:
                continue
            slots = []
            for slot in ("palette", "silhouette"):
                a, b = tokens(left, slot), tokens(right, slot)
                if a and b and len(a & b) / len(a | b) >= 0.5:
                    slots.append(slot)
            if head(left) and head(left) == head(right):
                slots.append("signature_item")
            if slots:
                report.append({"pair": (left.character_id, right.character_id), "slots": slots})
    return report


def distinctness_conflicts(briefs: Iterable[DesignBrief]) -> list[tuple[str, str]]:
    """Return conflicting pairs in the original API shape."""
    return [entry["pair"] for entry in distinctness_report(briefs)]
