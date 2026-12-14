"""Image-bound chapter memory; plans never become observed story facts."""
from __future__ import annotations

import hashlib
from pathlib import Path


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
