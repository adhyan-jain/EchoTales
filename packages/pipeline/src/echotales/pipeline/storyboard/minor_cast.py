"""Persistent Minor-Cast & Unnamed Crowd Sheets (cross-chapter visual identity for unnamed recurring roles).

Why: Unnamed speaking accusers, clan elders, guards, and bystanders in novel scenes must not render as clones
or change appearance between Ch 1 ("elders praying") and Ch 3 ("elders presiding at awakening"). This module
allocates N distinct visual sheets per unnamed group (honoring text cues + ledger overrides) and persists them
in SQLite `derived_artifact` so future chapters reuse the same character sheets deterministically.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.storyboard.schema import CastMember
from pydantic import BaseModel, Field

_ARTIFACT_KIND = "minor_cast_sheet_v1"

# Diverse neutral archetype variation bank (combined deterministically, overridden by scene prose/gender/age cues)
_BUILDS = ("lean wiry build", "broad-shouldered sturdy build", "gaunt narrow frame", "compact muscular build", "tall angular frame")
_FEMALE_BUILDS = ("slender poised build", "lithe agile frame", "graceful narrow build", "slim resilient posture")
_HAIR_STYLES = (
    "short neatly combed dark hair parted at the temple",
    "medium-length tousled dark hair",
    "swept-back dark hair",
    "closely cropped dark hair with textured fringe",
    "wavy parted hair falling softly over the brow",
)
_XIANXIA_HAIR_STYLES = (
    "short jagged hair tucked in a loose topknot",
    "swept-back silver-streaked hair bound with cloth",
    "thick dark hair parted unevenly over the brow",
    "shaved temples with neat knotted back hair",
    "braided side locks worn loose past the jaw",
)
_FACIAL_HAIR = (
    "clean-shaven sharp jaw",
    "short trimmed goatee",
    "bushy salt-and-pepper moustache",
    "light stubble along the chin",
    "long wispy grey beard",
)
_MARKS = (
    "faint pale scar across the cheek",
    "heavy weathered brow lines",
    "sharp sunken cheekbones",
    "weathered sun-darkened skin",
    "bandaged forearm wound",
)
_FEMALE_HAIR = (
    "high pinned bun with trailing dark locks",
    "long straight hair bound with a plain sash ribbon",
    "half-tied hair with sharp framing strands",
    "neat braided crown hair",
)


class MinorCastSheet(BaseModel):
    slot_id: str
    novel_id: str
    group_key: str
    display_name: str
    gender: str = "unknown"  # "male" | "female" | "unknown"
    age_band: str = "adult"
    build: str = ""
    hair: str = ""
    facial_hair: str = ""
    mark: str = ""
    attire: str = ""
    pose_or_affect_cue: str = ""

    def to_look(self) -> str:
        parts = [p for p in (self.gender if self.gender != "unknown" else "", self.age_band, self.build, self.hair, self.facial_hair, self.mark, self.attire, self.pose_or_affect_cue) if p]
        return "; ".join(parts)

    def to_cast_member(self) -> CastMember:
        return CastMember(
            entity_id=self.slot_id,
            name=self.display_name,
            look_id=self.slot_id,
            invented=True,
            look=self.to_look(),
            look_source="minor_cast_sheet",
        )


def _artifact_id(novel_id: str, group_key: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "_", group_key.lower()).strip("_") or "crowd"
    return f"minor_cast:{novel_id}:{slug}"


def load_minor_cast_group(store: Store | None, novel_id: str, group_key: str) -> list[MinorCastSheet]:
    """Load persisted unnamed character sheets for `(novel_id, group_key)` if previously created."""
    if store is None:
        return []
    aid = _artifact_id(novel_id, group_key)
    row = store.conn.execute(
        "SELECT payload_json FROM derived_artifact WHERE id=? AND invalidated=0", (aid,)
    ).fetchone()
    if not row:
        return []
    try:
        items = json.loads(row[0])
        return [MinorCastSheet.model_validate(it) for it in items]
    except Exception:
        return []


def save_minor_cast_group(store: Store | None, novel_id: str, group_key: str, sheets: list[MinorCastSheet]) -> None:
    """Persist minor-cast visual sheets in SQLite so future chapters reuse exact character designs."""
    if store is None or not sheets:
        return
    aid = _artifact_id(novel_id, group_key)
    payload = json.dumps([s.model_dump() for s in sheets], ensure_ascii=False)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    store.record_artifact(aid, _ARTIFACT_KIND, [f"{novel_id}:{aid}"], digest, payload)
    store.conn.commit()


def parse_crowd_cues(prose_descriptors: list[str]) -> list[dict[str, str]]:
    """Turn free-text crowd descriptions (e.g. 'experienced elders, young heroes, injured frightened man') into slot traits."""
    cues: list[dict[str, str]] = []
    for raw in prose_descriptors:
        for chunk in re.split(r"[,;]+|\band\b", raw or ""):
            t = chunk.strip()
            if len(t) < 3:
                continue
            low = t.lower()
            d: dict[str, str] = {"cue": t}
            if any(w in low for w in ("female", "woman", "maiden", "girl", "lady")):
                d["gender"] = "female"
            elif any(w in low for w in ("male", "man", "elder", "youth", "young hero", "beard")):
                d["gender"] = "male"
            if any(w in low for w in ("old", "experienced", "elder", "grey", "senior")):
                d["age_band"] = "elder"
            elif any(w in low for w in ("young", "youth", "teen")):
                d["age_band"] = "young adult"
            elif any(w in low for w in ("middle-aged", "middle aged")):
                d["age_band"] = "middle-aged"
            cues.append(d)
    return cues


def allocate_minor_cast_slots(
    store: Store | None,
    novel_id: str,
    group_key: str,
    slot_specs: list[dict[str, Any]],
    *,
    prose_descriptors: list[str] | None = None,
    default_attire: str = "",
) -> list[MinorCastSheet]:
    """Ensure `len(slot_specs)` distinct persisted `MinorCastSheet`s exist for `(novel_id, group_key)`.

    Each element of `slot_specs` may supply `display_name`, `gender`, `age_band`, `attire`, `affect_cue`.
    Existing saved slots are reused and extended (never overwritten onto identical clones) across chapters.
    """
    existing = load_minor_cast_group(store, novel_id, group_key)
    parsed_cues = parse_crowd_cues(prose_descriptors or [])
    by_slot = {s.slot_id: s for s in existing}
    out: list[MinorCastSheet] = []
    slug_grp = re.sub(r"[^a-z0-9_-]+", "_", group_key.lower()).strip("_") or "crowd"

    for i, spec in enumerate(slot_specs):
        slot_id = f"crowd:{slug_grp}_{i + 1}"
        cue = parsed_cues[i % len(parsed_cues)] if parsed_cues else {}
        prev = by_slot.get(slot_id)
        gender = spec.get("gender") or cue.get("gender") or (prev.gender if prev else "unknown")
        if gender not in ("male", "female"):
            gender = "female" if (i % 4 == 3 and "elder" not in slug_grp) else "male"
        age_band = spec.get("age_band") or cue.get("age_band") or (prev.age_band if prev else ("elder" if "elder" in slug_grp else "adult"))
        attire = spec.get("attire") or default_attire or (prev.attire if prev else "")
        h_seed = int(hashlib.sha1(f"{novel_id}:{slot_id}".encode()).hexdigest()[:8], 16) + i

        if prev is not None and prev.gender == gender and prev.age_band == age_band:
            sheet = prev.model_copy(update={
                "attire": attire or prev.attire,
                "pose_or_affect_cue": spec.get("affect_cue") or cue.get("cue") or prev.pose_or_affect_cue,
            })
        else:
            if gender == "female":
                hair = _FEMALE_HAIR[h_seed % len(_FEMALE_HAIR)]
                fhair = ""
            else:
                use_xianxia = any(k in (attire + " " + group_key).lower() for k in ("robe", "cultivator", "elder", "sect", "clan"))
                bank = _XIANXIA_HAIR_STYLES if use_xianxia else _HAIR_STYLES
                hair = bank[(h_seed + i) % len(bank)]
                fhair = _FACIAL_HAIR[(h_seed + i * 2) % len(_FACIAL_HAIR)] if age_band in ("elder", "middle-aged", "adult") else "clean-shaven youthful jaw"
            disp = str(spec.get("display_name") or "").strip()
            if not disp or disp.lower() in ("is_crowd", "crowd", "unknown"):
                disp = f"Speaker #{i + 1}"
            sheet = MinorCastSheet(
                slot_id=slot_id,
                novel_id=novel_id,
                group_key=group_key,
                display_name=disp,
                gender=gender,
                age_band=age_band,
                build=_FEMALE_BUILDS[(h_seed + i) % len(_FEMALE_BUILDS)] if gender == "female" else _BUILDS[(h_seed + i) % len(_BUILDS)],
                hair=hair,
                facial_hair=fhair,
                mark=_MARKS[(h_seed + i * 3) % len(_MARKS)],
                attire=attire,
                pose_or_affect_cue=spec.get("affect_cue") or cue.get("cue") or "",
            )
        by_slot[slot_id] = sheet
        out.append(sheet)

    merged_save = [by_slot[k] for k in sorted(by_slot)]
    save_minor_cast_group(store, novel_id, group_key, merged_save)
    return out
