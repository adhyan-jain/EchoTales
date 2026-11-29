"""Incremental Multi-Volume Ingestion & Processing.

Appends new chapters (e.g., Volume 2 chapters 200-405) into an existing novel database
without wiping Volume 1 entities, personas, dossiers, or approved design assets, then
runs incremental span/name linking, dossier updates, and location extraction.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from echotales.core.store import Store
from echotales.pipeline.ingest.adapters import get_adapter
from echotales.pipeline.ingest.adapters.base import ChapterRange
from echotales.pipeline.ingest.epub import Epub
from echotales.pipeline.ingest.sources import get_source


@dataclass(slots=True)
class VolumeAddReport:
    novel_id: str
    chapters_requested: str
    chapters_added: list[float] = field(default_factory=list)
    chapters_skipped: list[float] = field(default_factory=list)
    spans_added: int = 0
    mentions_linked: int = 0
    dossier_facts_added: int = 0
    locations_added: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "novel_id": self.novel_id,
            "chapters_requested": self.chapters_requested,
            "chapters_added": list(self.chapters_added),
            "chapters_skipped": list(self.chapters_skipped),
            "spans_added": self.spans_added,
            "mentions_linked": self.mentions_linked,
            "dossier_facts_added": self.dossier_facts_added,
            "locations_added": self.locations_added,
        }


def list_volumes(store: Store, novel_id: str) -> dict[str, Any]:
    """Summarize ingested chapter range and knowledge counts for `novel_id`."""
    nums = sorted(store.chapter_numbers(novel_id))
    char_cnt = store.conn.execute(
        "SELECT COUNT(*) FROM self_entity WHERE novel_id=? AND kind='SELF'", (novel_id,)
    ).fetchone()[0]
    loc_cnt = store.conn.execute(
        "SELECT COUNT(*) FROM self_entity WHERE novel_id=? AND kind='LOCATION'", (novel_id,)
    ).fetchone()[0]
    plate_cnt = store.conn.execute(
        "SELECT COUNT(*) FROM location_plate WHERE novel_id=?", (novel_id,)
    ).fetchone()[0]
    ref_cnt = store.conn.execute(
        "SELECT COUNT(*) FROM ref_image_candidate WHERE novel_id=?", (novel_id,)
    ).fetchone()[0]
    return {
        "novel_id": novel_id,
        "chapter_count": len(nums),
        "min_chapter": nums[0] if nums else None,
        "max_chapter": nums[-1] if nums else None,
        "characters": char_cnt,
        "locations": loc_cnt,
        "location_plates": plate_cnt,
        "character_designs": ref_cnt,
    }


def add_volume(
    store: Store,
    novel_id: str,
    chapters_spec: str,
    *,
    source_path: str | Path | None = None,
    adapter_name: str | None = None,
    sources_toml: str | Path = "data/sources.toml",
    client: Any = None,
    run_knowledge: bool = True,
    say: Any = print,
) -> VolumeAddReport:
    """Append chapters matching `chapters_spec` into `store` and process them incrementally."""
    report = VolumeAddReport(novel_id=novel_id, chapters_requested=chapters_spec)
    wanted = ChapterRange.parse(chapters_spec)
    existing = set(store.chapter_numbers(novel_id))

    if source_path is None or adapter_name is None:
        cfg = get_source(novel_id, sources_toml)
        src_p = Path(source_path) if source_path is not None else Path(cfg.path)
        adp_name = adapter_name or cfg.adapter
    else:
        src_p = Path(source_path)
        adp_name = adapter_name

    if not src_p.exists():
        raise FileNotFoundError(f"Volume source file not found: {src_p}")

    adapter_cls = get_adapter(adp_name)
    added_nums: list[float] = []
    with Epub(src_p) as epub:
        adapter = adapter_cls(epub, novel_id)
        for ch in adapter.chapters(wanted):
            if ch.number in existing:
                report.chapters_skipped.append(ch.number)
                continue
            store.add_chapter(ch)
            added_nums.append(ch.number)
            report.chapters_added.append(ch.number)
            say(f"volume ingest: added ch{ch.number:g} ({len(ch.blocks)} blocks)")

    store.conn.commit()
    if not added_nums:
        return report

    # Extract spans for newly added chapters without touching earlier chapters
    try:
        from echotales.pipeline.spans.extract import extract_spans_for_chapter

        for num in added_nums:
            ch = store.get_chapter(novel_id, num)
            if ch is not None:
                spans = extract_spans_for_chapter(ch)
                for sp in spans:
                    store.add_span(sp)
                report.spans_added += len(spans)
        store.conn.commit()
    except Exception as exc:
        say(f"volume spans skipped/partial: {exc}")

    # Link known entities in the newly added chapters without wiping Volume 1 self_entity rows
    try:
        from echotales.pipeline.knowledge.link import link_name_mentions

        report.mentions_linked = link_name_mentions(store, novel_id)
    except Exception as exc:
        say(f"volume link skipped/partial: {exc}")

    if run_knowledge and client is not None:
        from echotales.pipeline.knowledge import (
            build_briefs,
            build_dossiers,
            extract_volume_locations,
        )

        d_rep = build_dossiers(store, client, novel_id, added_nums, say=say)
        report.dossier_facts_added = d_rep.accepted
        l_rep = extract_volume_locations(store, client, novel_id, added_nums, say=say)
        report.locations_added = l_rep.new_locations
        build_briefs(store, novel_id, added_nums)

    return report
