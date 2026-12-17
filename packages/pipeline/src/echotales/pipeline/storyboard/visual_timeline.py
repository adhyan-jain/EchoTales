"""Image-bound chapter memory and disclosure-filtered cross-chapter arc memory."""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any


def build_visual_timeline(board, manifest, plan, lettering):
    observations = {row['panel_id']: row for row in manifest.get('observations', [])}
    intended = {row['panel_id']: row for row in plan['panels']}
    lettered = {row['panel_id']: row.get('lettered_span_ids', []) for row in lettering}
    rows = []
    for index, panel in enumerate(board.panels):
        record = manifest.get('panels', {}).get(panel.panel_id, {})
        observation = observations.get(panel.panel_id, {})
        image = None
        measured = {}
        if panel.shape.value != 'text_only':
            path = Path(record.get('receipt', {}).get('output_path', ''))
            digest = record.get('sha256')
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError(f'visual timeline image integrity failed: {panel.panel_id}')
            descriptor = observation.get('descriptor', {})
            if descriptor.get('sha256') != digest:
                raise ValueError(f'visual timeline observation mismatch: {panel.panel_id}')
            image = {'path': str(path), 'sha256': digest}
            measured = {key: observation[key] for key in ('descriptor', 'thumbnail', 'observed', 'hard_defects', 'duplicates') if key in observation}
            factual = observation.get('factual_visual_check')
            if isinstance(factual, dict) and factual.get('image_sha256') == digest:
                measured['advisory_factual_check'] = factual
        entry = intended.get(panel.panel_id, {})
        rows.append({
            'index': index, 'panel_id': panel.panel_id, 'segment_id': panel.segment_id,
            'disclosure_position': {'chapter': board.chapter, 'source_blocks': list(panel.source_blocks)},
            'image': image, 'measurements': measured,
            'lettered_span_ids': list(lettered.get(panel.panel_id, [])),
            'intended_only': {key: entry[key] for key in ('shot', 'acting', 'lighting', 'modalities', 'shot_reason') if key in entry},
            'semantic_visual_information': {'status': 'unverified', 'claims': []},
        })
    return {'version': 1, 'novel_id': board.novel_id, 'chapter': board.chapter,
            'source_key': manifest.get('source_key'), 'generation_digest': manifest.get('digest'),
            'panels': rows}


def _load_timeline(item: dict[str, Any] | Path | str) -> dict[str, Any]:
    if isinstance(item, dict):
        return item
    return json.loads(Path(item).read_text(encoding='utf-8'))


def _is_disclosed(
    row: dict[str, Any],
    *,
    up_to_chapter: float | None,
    up_to_block: int | None,
    strict: bool = False,
) -> bool:
    pos = row.get('disclosure_position', {})
    chapter = pos.get('chapter')
    if up_to_chapter is not None and (
        type(chapter) not in (int, float) or not math.isfinite(chapter)
    ):
        return False
    if up_to_chapter is not None and chapter is not None:
        if chapter > up_to_chapter:
            return False
        if strict and chapter == up_to_chapter and up_to_block is None:
            return False
        if chapter == up_to_chapter and up_to_block is not None:
            blocks = [b for b in pos.get('source_blocks', []) if type(b) is int and b >= 0]
            if not blocks or len(blocks) != len(pos.get('source_blocks', [])):
                return False
            if blocks:
                limit = max(blocks)
                if (limit >= up_to_block) if strict else (limit > up_to_block):
                    return False
    return True


def build_arc_visual_memory(
    timelines: Iterable[dict[str, Any] | Path | str],
    *,
    up_to_chapter: float | None = None,
    up_to_block: int | None = None,
) -> dict[str, Any]:
    """Aggregate chapter visual timelines into a disclosure-filtered arc summary.

    Records after ``(up_to_chapter, up_to_block)`` are excluded so future
    disclosures never leak into earlier planning. Unverified visual claims remain
    explicitly marked ``unverified``.
    """
    loaded = [_load_timeline(item) for item in timelines]
    novel_ids = {tl.get('novel_id') for tl in loaded}
    if len(novel_ids) > 1:
        raise ValueError('Cannot combine visual timelines from different novels')
    loaded.sort(key=lambda tl: (float(tl.get('chapter', 0)), str(tl.get('generation_digest', ''))))

    records: list[dict[str, Any]] = []
    scenes_map: dict[tuple[float, str], dict[str, Any]] = {}
    chapters_seen: list[float] = []
    novel_id = ''

    for tl in loaded:
        ch = tl.get('chapter')
        if up_to_chapter is not None and ch is not None and float(ch) > up_to_chapter:
            continue
        if not novel_id and tl.get('novel_id'):
            novel_id = str(tl['novel_id'])
        for row in tl.get('panels', []):
            if not _is_disclosed(row, up_to_chapter=up_to_chapter, up_to_block=up_to_block):
                continue
            pos = row.get('disclosure_position', {})
            row_ch = float(pos.get('chapter', ch or 0))
            if row_ch not in chapters_seen:
                chapters_seen.append(row_ch)
            seg_id = str(row.get('segment_id', ''))
            record = {
                'chapter': row_ch,
                'panel_id': row.get('panel_id', ''),
                'segment_id': seg_id,
                'disclosure_position': pos,
                'image': row.get('image'),
                'measurements': row.get('measurements', {}),
                'lettered_span_ids': list(row.get('lettered_span_ids', [])),
                'intended_only': row.get('intended_only', {}),
                'semantic_visual_information': {'status': 'unverified', 'claims': []},
            }
            records.append(record)
            scene = scenes_map.setdefault(
                (row_ch, seg_id),
                {
                    'chapter': row_ch,
                    'segment_id': seg_id,
                    'panel_ids': [],
                    'image_hashes': [],
                    'lettered_span_ids': [],
                    'intended_shots': [],
                    'semantic_visual_information': {'status': 'unverified', 'claims': []},
                },
            )
            scene['panel_ids'].append(record['panel_id'])
            if isinstance(record['image'], dict) and record['image'].get('sha256'):
                scene['image_hashes'].append(record['image']['sha256'])
            scene['lettered_span_ids'].extend(record['lettered_span_ids'])
            shot = record['intended_only'].get('shot')
            if shot:
                scene['intended_shots'].append(shot)

    scenes = list(scenes_map.values())
    payload = {
        'version': 1,
        'novel_id': novel_id,
        'up_to_chapter': up_to_chapter,
        'up_to_block': up_to_block,
        'chapters': sorted(chapters_seen),
        'scenes': scenes,
        'records': records,
    }
    payload['digest'] = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode('utf-8')
    ).hexdigest()
    return payload


def retrieve_visual_history(
    arc_memory: dict[str, Any],
    *,
    segment_id: str | None = None,
    chapter: float | None = None,
    block: int | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve prior observed visual records strictly before ``(chapter, block)``."""
    if limit == 0:
        return []
    out: list[dict[str, Any]] = []
    for rec in arc_memory.get('records', []):
        if segment_id is not None and rec.get('segment_id') != segment_id:
            continue
        if chapter is not None and not _is_disclosed(
            rec, up_to_chapter=chapter, up_to_block=block, strict=True
        ):
            continue
        out.append(rec)
    return out[-max(0, limit):] if limit >= 0 else out


__all__ = ['build_arc_visual_memory', 'build_visual_timeline', 'retrieve_visual_history']
