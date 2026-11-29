"""Resumable Volume Location Extractor: discovers major regions down to minor caves and chambers.

Extracts every physical setting (regions, villages, halls, academies, caves, secret chambers,
caravan camps, landmarks) with quote-verified evidence and architectural/lighting descriptors.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Any

from echotales.core.enums import (
    OBSERVER_SYSTEM,
    AssertedBy,
    Prominence,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import Certainty, FuzzyInterval
from echotales.core.models import Attribute, Chapter, DiscoursePosition, Self
from echotales.core.store import Store
from echotales.pipeline.knowledge.common import (
    artifact_id,
    has_artifact,
    model_id_of,
    norm,
    put_artifact,
    quote_in,
)
from echotales.pipeline.llm.tasks import Task
from pydantic import BaseModel, Field


class LocationItemOut(BaseModel):
    name: str
    scale: str = "landmark"  # region | settlement | building | chamber_or_cave | landmark
    parent_location: str = ""
    description: str = ""
    lighting: str = ""
    quote: str = ""


class LocationWindowOut(BaseModel):
    locations: list[LocationItemOut] = Field(default_factory=list)


@dataclass(slots=True)
class LocationExtractReport:
    chapters: int = 0
    skipped: int = 0
    windows: int = 0
    proposed: int = 0
    accepted: int = 0
    rejected_quote: int = 0
    new_locations: int = 0
    seconds: float = 0.0
    per_chapter_seconds: dict[float, float] = field(default_factory=dict)


def _loc_id(novel_id: str, name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", norm(name)).strip("-")[:32]
    digest = hashlib.sha1(norm(name).encode("utf-8")).hexdigest()[:6]
    return f"{novel_id}:loc:{slug or 'place'}-{digest}"


def _existing_locations(store: Store, novel_id: str) -> dict[str, Self]:
    rows = store.conn.execute(
        "SELECT * FROM self_entity WHERE novel_id=? AND kind=?",
        (novel_id, TargetKind.LOCATION.value),
    ).fetchall()
    out: dict[str, Self] = {}
    for r in rows:
        ent = store.get_self(r["id"])
        if ent is not None:
            out[norm(ent.canonical_label)] = ent
    return out


def _save_location_attr(
    store: Store,
    novel_id: str,
    loc_id: str,
    key: str,
    value: str,
    chapter_num: float,
    offset: float,
    evidence: str,
) -> None:
    if not value.strip():
        return
    attr_id = hashlib.sha1(f"{loc_id}:{key}:{norm(value)}".encode()).hexdigest()[:24]
    existing = store.conn.execute("SELECT 1 FROM attribute WHERE id=?", (attr_id,)).fetchone()
    if existing:
        return
    store.add_attribute(
        novel_id,
        Attribute(
            id=attr_id,
            target_kind=TargetKind.SELF,
            target_id=loc_id,
            key=key,
            value=value.strip(),
            interval=FuzzyInterval(
                from_lb=chapter_num,
                from_ub=chapter_num,
                to_lb=chapter_num,
                to_ub=chapter_num,
                certainty=Certainty.CERTAIN,
            ),
            learned_at_pos=DiscoursePosition(chapter=int(chapter_num), offset=offset),
            observer_id=OBSERVER_SYSTEM,
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
            evidence=evidence,
            confidence=0.85,
        ),
    )


def _extract_chapter_locations(
    store: Store,
    client: Any,
    novel_id: str,
    chapter: Chapter,
    known: dict[str, Self],
    model: str,
    windows_fn: Any,
) -> LocationExtractReport:
    from echotales.pipeline.knowledge.dossier import _window_blocks

    rep = LocationExtractReport()
    n_blocks = max((b.index for b in chapter.blocks), default=0) + 1
    for win_text in windows_fn(chapter, tagged=False):
        rep.windows += 1
        win_blocks = _window_blocks(win_text)
        start_b = min(win_blocks) if win_blocks else 0
        blocks = [b for b in chapter.blocks if b.index in win_blocks]
        raw_text = " ".join(b.text for b in blocks) if blocks else win_text
        if not raw_text.strip():
            continue
        prompt = (
            "Extract EVERY physical location, setting, region, village, building, room, hall, "
            "cliff, forest, river, cave, or secret chamber mentioned or visited in this passage.\n"
            "Do not skip minor or unnamed special caves/chambers if described (e.g. 'Flower Wine Monk cave', "
            "'Spirit Spring cave', 'clan academy hall').\n"
            "For each location return:\n"
            "- name: clear canonical name\n"
            "- scale: one of region, settlement, building, chamber_or_cave, landmark\n"
            "- parent_location: enclosing place if known, else \"\"\n"
            "- description: concise visual/architectural details stated or implied in the passage\n"
            "- lighting: lighting/atmosphere if mentioned\n"
            "- quote: exact verbatim substring (>= 8 chars) copied from the passage\n\n"
            f"Passage (Chapter {chapter.number:g}):\n{win_text}\n"
        )
        try:
            out = client.complete(
                Task.READER, prompt, LocationWindowOut, novel_id=novel_id, chapter=chapter.number, max_tokens=700
            ).value
        except Exception:
            continue

        offset = round(start_b / max(n_blocks, 1), 4)
        for item in out.locations:
            rep.proposed += 1
            name = item.name.strip()
            if len(name) < 2:
                continue
            if not quote_in(item.quote, raw_text):
                rep.rejected_quote += 1
                continue
            rep.accepted += 1
            key = norm(name)
            ent = known.get(key)
            if ent is None:
                lid = _loc_id(novel_id, name)
                ent = Self(
                    id=lid,
                    novel_id=novel_id,
                    canonical_label=name,
                    first_attested_pos=DiscoursePosition(chapter=int(chapter.number), offset=offset),
                    prominence=Prominence.RECURRING if item.scale in ("region", "settlement", "building") else Prominence.INCIDENTAL,
                    kind=TargetKind.LOCATION,
                    notes=f"scale={item.scale}" + (f"; parent={item.parent_location}" if item.parent_location else ""),
                )
                store.add_self(ent)
                known[key] = ent
                rep.new_locations += 1
            ev = f'"{item.quote.strip()}" [ch{chapter.number:g} {model}]'
            _save_location_attr(store, novel_id, ent.id, "location_scale", item.scale, chapter.number, offset, ev)
            _save_location_attr(store, novel_id, ent.id, "parent_location", item.parent_location, chapter.number, offset, ev)
            _save_location_attr(store, novel_id, ent.id, "location_description", item.description, chapter.number, offset, ev)
            _save_location_attr(store, novel_id, ent.id, "location_lighting", item.lighting, chapter.number, offset, ev)
    store.conn.commit()
    return rep


def extract_volume_locations(
    store: Store,
    client: Any,
    novel_id: str,
    chapters: list[float] | None = None,
    *,
    force: bool = False,
    say: Any = print,
) -> LocationExtractReport:
    """Resumably extract all locations across the selected chapters into `self_entity` (kind=LOCATION)."""
    from echotales.pipeline.reader.speakers_pass import windows

    model = model_id_of(client)
    known = _existing_locations(store, novel_id)
    report = LocationExtractReport()
    for number in chapters if chapters is not None else store.chapter_numbers(novel_id):
        art = artifact_id("location-map", novel_id, f"{number:g}", model)
        if not force and has_artifact(store, art):
            report.skipped += 1
            continue
        ch = store.get_chapter(novel_id, number)
        if ch is None:
            continue
        t0 = time.perf_counter()
        one = _extract_chapter_locations(store, client, novel_id, ch, known, model, windows)
        one.seconds = time.perf_counter() - t0
        put_artifact(
            store,
            art,
            {
                "chapter": number,
                "model": model,
                "new_locations": one.new_locations,
                "accepted": one.accepted,
                "seconds": round(one.seconds, 2),
            },
        )
        report.chapters += 1
        report.windows += one.windows
        report.proposed += one.proposed
        report.accepted += one.accepted
        report.rejected_quote += one.rejected_quote
        report.new_locations += one.new_locations
        report.seconds += one.seconds
        report.per_chapter_seconds[number] = one.seconds
        say(f"locations ch{number:g}: +{one.new_locations} new ({one.accepted} quotes) in {one.seconds:.1f}s")
    return report
