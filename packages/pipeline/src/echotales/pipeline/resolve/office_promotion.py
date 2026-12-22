"""Promote reviewed Studio office sidecars into faction-scoped store rows."""

from __future__ import annotations

import hashlib
import json
from math import isfinite
from typing import TYPE_CHECKING, Any

from echotales.core.enums import TargetKind
from echotales.core.models import MAIN_TIMELINE, DiscoursePosition, Office, OfficeOccupancy
from echotales.core.store import STUDIO_OFFICE_PROMOTION, is_group_office, normalize_office_type
from echotales.pipeline.eval.annotation_records import is_human
from echotales.pipeline.resolve.office_proposals import _OfficeEntities

if TYPE_CHECKING:
    from pathlib import Path

    from echotales.core.store import Store

def _id(kind: str, *parts: str | float) -> str:
    key = json.dumps(parts, ensure_ascii=False).encode()
    return f"studio-{kind}:{hashlib.sha256(key).hexdigest()[:24]}"


def _evidence_position(
    store: Store, novel_id: str, row: dict[str, Any], quote: str
) -> tuple[float, DiscoursePosition] | None:
    chapter = next(
        (
            float(row[key])
            for key in ("evidence_chapter", "chapter", "observed_at_chapter")
            if row.get(key) not in (None, "")
        ),
        None,
    )
    if row.get("evidence_start") is not None and row.get("evidence_end") is not None:
        # Correcting Studio offsets can move the evidence to a different block.
        # Use the reviewed chapter offsets before considering draft metadata.
        source = store.get_chapter(novel_id, chapter) if chapter is not None else None
        if source is None:
            return None
        start, end = int(row["evidence_start"]), int(row["evidence_end"])
        story = source.story_text
        cited = " ".join(story[start:end].split())
        # Studio exports clip long quotes but preserve the original offsets.
        if not 0 <= start < end <= len(story) or quote not in (
            cited,
            cited[:120].rstrip(),
        ):
            return None
        cursor = 0
        for block in source.blocks:
            if block.block_type.is_story_content:
                block_end = cursor + len(block.text)
                if cursor <= start < end <= block_end:
                    return source.number, DiscoursePosition(
                        chapter=int(source.number), offset=block.index
                    )
                cursor = block_end + 2
        return None
    if row.get("learned_at_pos") is not None:
        position = DiscoursePosition.model_validate(row["learned_at_pos"])
        if chapter is None or int(chapter) == position.chapter:
            return chapter if chapter is not None else float(position.chapter), position

    # The Studio's independent office form exports a quote without offsets.
    # Locate it in prose and abstain if it could have come from multiple blocks.
    numbers = [chapter] if chapter is not None else store.chapter_numbers(novel_id)
    match = None
    for number in numbers:
        source = store.get_chapter(novel_id, number)
        if source is None:
            continue
        for block in source.blocks:
            if block.block_type.is_story_content and quote in " ".join(block.text.split()):
                if match is not None:
                    return None
                match = number, DiscoursePosition(chapter=int(number), offset=block.index)
    return match


def _resolved_id(
    entities: _OfficeEntities,
    surface: str,
    kind: TargetKind,
    chapter: float,
    pos: DiscoursePosition,
) -> str | None:
    if entities.kinds.get(surface) == kind:
        return surface
    matches = entities.matches(surface, kind, chapter, pos)
    return next(iter(matches)) if len(matches) == 1 else None


def _close_predecessor(store: Store, occ: OfficeOccupancy, predecessor: str) -> None:
    for earlier in store.get_office_holders(
        occ.novel_id, occ.office_id, timeline_id=occ.timeline_id, position=occ.valid_from
    ):
        if (
            earlier.holder_self_id == predecessor
            and earlier.valid_from < occ.valid_from
            and earlier.evidence.startswith(f"{STUDIO_OFFICE_PROMOTION}: ")
        ):
            store.close_office_occupancy(earlier.id, occ.valid_from)


def promote_offices(store: Store, novel_id: str, path: Path) -> None:
    """Promote a Studio offices JSONL export.

    A reviewed `succeeds` name or ID attests an explicit handover in the cited
    evidence. Without it, another holder's appearance cannot date a tenure end.
    """
    records = []
    with path.open(encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            row = json.loads(line)
            if (
                not is_human(row)
                # Studio marks the draft reviewed too, even when only the
                # separate export contains the corrected fields.
                or "cand_id" in row
                or row.get("novel_id", novel_id) != novel_id
                or row.get("layer", "offices") != "offices"
            ):
                continue
            quote = " ".join((row.get("evidence_quote") or "").split())
            if not quote or (evidence := _evidence_position(store, novel_id, row, quote)) is None:
                continue
            chapter, position = evidence
            start = float(row["valid_from"]) if row.get("valid_from") not in (None, "") else chapter
            end = float(row["valid_until"]) if row.get("valid_until") not in (None, "") else None
            if isfinite(start) and (end is None or (isfinite(end) and end > start)):
                records.append((start, position, end, chapter, quote, row))
    if not records:
        return

    with store.transaction() as conn:
        # Serialize lookup and insertion because the Store's add methods replace on ID conflict.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        entities = _OfficeEntities(store, novel_id)
        offices = {
            (office.faction_id, normalize_office_type(office.name_norm)): office
            for office in store.list_offices(novel_id)
        }
        for start, position, end, chapter, quote, row in sorted(
            records, key=lambda r: (r[0], r[1])
        ):
            name = normalize_office_type(row.get("title") or "")
            # Resolve the reviewed surfaces again because Correct may have changed
            # them without editing the proposal's lookup metadata.
            faction = _resolved_id(
                entities, (row.get("org") or "").strip(), TargetKind.ORGANIZATION, chapter, position
            )
            if not name or faction is None:
                continue
            single_holder = row.get("single_holder", not is_group_office(name))
            office = offices.get((faction, name))
            if office is None:
                office_id = _id("office", novel_id, faction, name)
                if store.get_office(office_id) is not None:
                    continue
                office = Office(
                    id=office_id,
                    novel_id=novel_id,
                    name=name,
                    name_norm=name,
                    single_holder=single_holder,
                    faction_id=faction,
                    notes=STUDIO_OFFICE_PROMOTION,
                )
                store.add_office(office)
                offices[faction, name] = office
            elif office.single_holder and not single_holder:
                # Attaching a group to an existing single-holder office would
                # make its concurrent holders incompatible in identity resolution.
                continue

            holder = _resolved_id(
                entities, (row.get("holder") or "").strip(), TargetKind.SELF, chapter, position
            )
            if holder is None:
                continue
            timeline = row.get("timeline_id") or MAIN_TIMELINE
            occ = OfficeOccupancy(
                id=_id("tenure", office.id, timeline, holder, start),
                novel_id=novel_id,
                office_id=office.id,
                office_name=office.name,
                holder_self_id=holder,
                timeline_id=timeline,
                valid_from=start,
                valid_until=end,
                learned_at_pos=position,
                evidence=f"{STUDIO_OFFICE_PROMOTION}: {quote}",
                confidence=1.0,
            )
            if (
                not any(
                    existing.holder_self_id == holder and existing.valid_from == start
                    for existing in store.get_office_holders(
                        novel_id, office.id, timeline_id=timeline
                    )
                )
                and conn.execute("SELECT 1 FROM office_occupancy WHERE id=?", (occ.id,)).fetchone()
                is None
            ):
                store.add_office_occupancy(occ)
            if office.single_holder and row.get("succeeds"):
                predecessor = _resolved_id(
                    entities, row["succeeds"].strip(), TargetKind.SELF, chapter, position
                )
                if predecessor is not None and predecessor != holder:
                    _close_predecessor(store, occ, predecessor)
