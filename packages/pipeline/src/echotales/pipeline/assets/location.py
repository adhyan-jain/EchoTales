"""Location Master Plate & Environment Generator.

Generates consistent environment plates, angle variants (establishing wide,
reverse angle, interior close-up), and day/night lighting pairs using
Qwen-Image or offline worker stubs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.models import LocationBibleEntry
from echotales.pipeline.workers_contract import ImageWorkerRequest, run_image_worker


@dataclass(slots=True)
class LocationPlateAsset:
    """A master location environment plate with angle and lighting variants."""

    location_id: str
    canonical_name: str
    master_plate_path: str
    angle_variants: dict[str, str] = field(default_factory=dict)
    time_variants: dict[str, str] = field(default_factory=dict)
    ambience_sound: str | None = None
    seed: int = 100

    def to_dict(self) -> dict[str, Any]:
        return {
            "location_id": self.location_id,
            "canonical_name": self.canonical_name,
            "master_plate_path": self.master_plate_path,
            "angle_variants": dict(self.angle_variants),
            "time_variants": dict(self.time_variants),
            "ambience_sound": self.ambience_sound,
            "seed": self.seed,
        }


def build_location_prompt(
    loc: LocationBibleEntry,
    *,
    angle: str = "establishing",
    time_of_day: str = "day",
    visual_genre: str = "anime",
) -> str:
    """Build standardized prompt for an environment plate."""
    desc = loc.description or "detailed architectural interior"
    angle_phrase = {
        "establishing": "wide establishing shot, panoramic view",
        "reverse": "reverse angle shot, looking across the room",
        "detail": "interior medium shot, detailed environmental architecture",
    }.get(angle, "establishing wide shot")

    lighting_phrase = {
        "day": "clear daylight through windows, warm illumination",
        "night": "night scene, glowing oil/gas lamps, deep atmospheric shadows",
        "dusk": "golden hour dusk, orange and violet sky, moody lighting",
    }.get(time_of_day, "natural ambient light")

    from echotales.pipeline.persona.prompt import fit_to_budget
    clauses = [
        f"environment concept art, background plate, {loc.canonical_name}",
        desc,
        angle_phrase,
        lighting_phrase,
        f"clean background scenery, no people, matte painting, {visual_genre} style",
    ]
    return fit_to_budget(clauses, limit=75)


def generate_location_assets(
    loc: LocationBibleEntry,
    output_dir: Path | str,
    *,
    visual_genre: str = "anime",
    seed: int = 100,
) -> LocationPlateAsset:
    """Generate master plate and angle/lighting variants for a location."""
    out_dir = Path(output_dir) / loc.location_id.replace(":", "_")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Master Establishing Plate (Day)
    master_prompt = build_location_prompt(loc, angle="establishing", time_of_day="day", visual_genre=visual_genre)
    req_master = ImageWorkerRequest(
        prompt=master_prompt,
        width=1920,
        height=1080,
        seed=seed,
    )
    res_master = run_image_worker(req_master)
    master_path = out_dir / "master_plate.png"
    master_path.write_bytes(res_master.image_bytes)

    # 2. Angle Variants
    angle_variants: dict[str, str] = {}
    for angle in ("establishing", "reverse", "detail"):
        prompt = build_location_prompt(loc, angle=angle, time_of_day="day", visual_genre=visual_genre)
        req = ImageWorkerRequest(prompt=prompt, width=1920, height=1080, seed=seed + len(angle_variants) + 1)
        res = run_image_worker(req)
        path = out_dir / f"angle_{angle}.png"
        path.write_bytes(res.image_bytes)
        angle_variants[angle] = str(path)

    # 3. Time-of-Day Variants
    time_variants: dict[str, str] = {}
    for tod in ("day", "night", "dusk"):
        prompt = build_location_prompt(loc, angle="establishing", time_of_day=tod, visual_genre=visual_genre)
        req = ImageWorkerRequest(prompt=prompt, width=1920, height=1080, seed=seed + len(time_variants) + 10)
        res = run_image_worker(req)
        path = out_dir / f"time_{tod}.png"
        path.write_bytes(res.image_bytes)
        time_variants[tod] = str(path)

    ambience = loc.ambience_sound or f"ambient_{loc.canonical_name.lower().replace(' ', '_')}"

    return LocationPlateAsset(
        location_id=loc.location_id,
        canonical_name=loc.canonical_name,
        master_plate_path=str(master_path),
        angle_variants=angle_variants,
        time_variants=time_variants,
        ambience_sound=ambience,
        seed=seed,
    )


def _aggregate_location_attrs(attrs: list[Any]) -> tuple[str, str, str, str]:
    """Combine all unique descriptions and lighting cues across chapters without overwriting."""
    import re

    scales: list[str] = []
    parents: list[str] = []
    descs: list[str] = []
    lights: list[str] = []
    seen_d: set[str] = set()
    seen_l: set[str] = set()
    for a in attrs:
        k, v = a["key"], (a["value"] or "").strip()
        if not v:
            continue
        if k == "location_scale":
            scales.append(v)
        elif k == "parent_location":
            parents.append(v)
        elif k == "location_description":
            # Strip comparative size clauses like "larger than the village" that make T2I draw houses.
            cleaned = re.sub(r"\b(?:larger|bigger|smaller|wider)\s+than\s+(?:a|an|the)?\s*\w+", "", v, flags=re.I)
            cleaned = re.sub(r"\s*,\s*,+", ",", cleaned).strip(" ,.;")
            norm_v = cleaned.lower()
            if cleaned and norm_v not in seen_d:
                seen_d.add(norm_v)
                descs.append(cleaned)
        elif k == "location_lighting":
            norm_v = v.lower()
            if norm_v not in seen_l:
                seen_l.add(norm_v)
                lights.append(v)
    scale = scales[-1] if scales else "landmark"
    parent = parents[-1] if parents else ""
    desc_text = "; ".join(descs[:5])[:420]
    light_text = "; ".join(lights[:3])[:180]
    return scale, parent, desc_text, light_text


def _scale_framing(scale: str, genre: str = "generic") -> str:
    g = (genre or "generic").lower()
    if g in ("xianxia", "wuxia"):
        b_desc = "Detailed architectural interior or clan hall, traditional East Asian woodwork and carved stone"
        s_desc = "Panoramic establishing view of mountain settlement, tiered timber roofs and stone paths"
    elif "victorian" in g or "steampunk" in g or "gothic" in g:
        b_desc = "Detailed Victorian interior, gaslamp-lit brick and dark oak panelling, sash windows"
        s_desc = "Panoramic view of fog-draped Victorian cobblestone streets, brick townhouses, and iron gas lamps"
    elif "modern" in g or "apocalypse" in g or "scifi" in g:
        b_desc = "Detailed contemporary urban interior, concrete, steel beams, glass partitions, fluorescent light"
        s_desc = "Panoramic modern city skyline or subway district, asphalt streets and high-rise glass towers"
    else:
        b_desc = "Detailed period-faithful architectural interior, rich textured materials and atmospheric depth"
        s_desc = "Panoramic establishing view of period-faithful settlement and surrounding horizon"
    return {
        "chamber_or_cave": "Deep subterranean cavern or enclosed interior, rugged rock walls, dramatic enclosed atmosphere, no sky",
        "building": b_desc,
        "settlement": s_desc,
        "region": "Sweeping panoramic landscape establishing shot, vast terrain, mist and atmospheric depth",
        "landmark": "Dramatic wide establishing shot of iconic natural landmark, grand scale, atmospheric depth",
    }.get(scale, "Wide establishing architectural/landscape shot, rich painterly depth")


def generate_novel_location_plates(
    store: Any,
    novel_id: str,
    output_dir: Path | str,
    *,
    engine: str = "z-image-turbo",
    visual_genre: str = "Korean webtoon colour illustration, semi-realistic manhwa style, clean background scenery, no people",
    master_only: bool = True,
    force_regen: bool = False,
    seed: int = 20261129,
) -> list[LocationPlateAsset]:
    """Generate and register master location plates in `location_plate` for all `LOCATION` entities of `novel_id`."""
    import hashlib

    from echotales.core.enums import TargetKind
    from echotales.core.models import LocationPlate, RefImageCandidate
    from echotales.pipeline.knowledge.location_extract import prune_invalid_locations
    from echotales.pipeline.persona.genre import genre_of, use_store_genre
    from echotales.pipeline.render.compiled_route import generate_compiled_batch
    from echotales.pipeline.render.panels import PanelImageRequest

    use_store_genre(store, novel_id)
    novel_genre = genre_of(novel_id)
    prune_invalid_locations(store, novel_id)

    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    rows = store.conn.execute(
        "SELECT id, canonical_label, notes FROM self_entity WHERE novel_id=? AND kind=? ORDER BY first_chapter, id",
        (novel_id, TargetKind.LOCATION.value),
    ).fetchall()
    if not rows:
        return []

    existing = {p.location_id for p in store.list_location_plates(novel_id)}
    reqs: list[PanelImageRequest] = []
    secs: list[list[tuple[str, str]]] = []
    meta: list[tuple[str, str, str, Path]] = []

    for idx, r in enumerate(rows):
        loc_id, name = r["id"], r["canonical_label"]
        attrs = store.conn.execute(
            "SELECT key, value FROM attribute WHERE novel_id=? AND target_id=?",
            (novel_id, loc_id),
        ).fetchall()
        scale, parent, desc, lighting = _aggregate_location_attrs(attrs)
        desc = desc or r["notes"] or "detailed environmental setting"
        lighting = lighting or "cinematic atmospheric lighting"
        parent_clause = f"Located within {parent}. " if (parent and scale != "chamber_or_cave") else ""
        framing = _scale_framing(scale, novel_genre)
        prompt = (
            f"{visual_genre}. Environment concept plate of {name}. {parent_clause}"
            f"{desc}. Lighting: {lighting}. {framing}, no people, no figures."
        )
        loc_dir = out_root / loc_id.replace(":", "_")
        loc_dir.mkdir(parents=True, exist_ok=True)
        plate_path = loc_dir / "master_plate.png"
        if plate_path.exists() and loc_id in existing and not force_regen:
            continue
        req_seed = seed + idx
        reqs.append(PanelImageRequest(prompt=prompt, out_path=plate_path, width=1216, height=832, seed=req_seed))
        secs.append([("location", prompt)])
        meta.append((loc_id, name, prompt, plate_path))

    if reqs:
        if engine == "stub":
            from echotales.pipeline.pages.storyboard_art import StubZImageWorker
            from echotales.pipeline.render.compiled_route import set_worker

            set_worker("z-image-turbo", StubZImageWorker())
            generate_compiled_batch(reqs, secs, "z-image-turbo", greyscale=False)
        else:
            generate_compiled_batch(reqs, secs, engine, greyscale=False)

    assets: list[LocationPlateAsset] = []
    for loc_id, name, _prompt, plate_path in meta:
        if not plate_path.exists():
            continue
        pid = f"plate:{hashlib.sha1(loc_id.encode()).hexdigest()[:12]}"
        store.add_location_plate(
            LocationPlate(
                id=pid,
                novel_id=novel_id,
                location_id=loc_id,
                title=name,
                source_url=str(plate_path),
                angle="establishing",
                time_of_day="day",
                selected=True,
                is_approved=True,
            )
        )
        store.add_ref_image_candidate(
            RefImageCandidate(
                id=pid,
                novel_id=novel_id,
                self_id=loc_id,
                character_label=name,
                source="generated",
                source_url=str(plate_path),
                local_path=str(plate_path),
                title=f"{name} (Master Plate)",
                role="location",
                selected=True,
            )
        )
        assets.append(
            LocationPlateAsset(
                location_id=loc_id,
                canonical_name=name,
                master_plate_path=str(plate_path),
            )
        )
    store.conn.commit()
    return assets
