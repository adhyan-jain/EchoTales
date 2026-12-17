"""Disclosure-scoped character conditioning for storyboard panels.

Only manifests emitted as VisualAssetRecords are eligible; legacy portraits and
unscoped, whole-book design descriptions do not establish disclosure safety.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from echotales.core.enums import TargetKind
from echotales.core.models import DiscoursePosition
from echotales.core.visual_memory import (
    VisualAssetRecord,
    VisualAssetRegistry,
    VisualMemorySelector,
    VisualRequest,
)
from echotales.pipeline import paths
from echotales.pipeline.resolve.appearance_extract import APPEARANCE_KEYS
from echotales.pipeline.storyboard.schema import Layer


def references_for_panel(store, board, panel, *, data_root, manifest_cache=None) -> dict:
    """Return safe reference paths, grounded appearance clauses, and an audit trail.

    A panel spanning blocks is bounded by its earliest block. A non-present
    segment has no machine-readable story coordinate in the storyboard contract,
    so its characters are deliberately left unconditioned.
    """
    result = {"references": [], "design_clauses": {}, "rejected": [], "reference_hashes": {}, "provenance": []}
    if store is None or panel.withheld or not panel.source_blocks:
        result["rejected"].append({"reason": "missing_scope_or_withheld"})
        return result
    if int(board.chapter) != board.chapter:
        result['rejected'].append({'reason': 'ambiguous_chapter_cutoff'})
        return result
    chapter = store.get_chapter(board.novel_id, board.chapter)
    blocks = {b.index for b in chapter.blocks} if chapter else set()
    if not blocks or any(b not in blocks for b in panel.source_blocks):
        result["rejected"].append({"reason": "invalid_source_blocks"})
        return result
    segment = next((s for s in board.segments if s.segment_id == panel.segment_id), None)
    if segment is None or segment.layer != Layer.PRESENT or panel.layer != Layer.PRESENT:
        result["rejected"].append({"reason": "unknown_story_time"})
        return result
    block = min(panel.source_blocks)
    position = board.chapter + block / len(chapter.blocks)
    cutoff = DiscoursePosition(chapter=int(board.chapter), offset=block)
    root = paths.novel_root(board.novel_id, data_root=data_root).resolve()
    registry = VisualAssetRegistry()
    records = {}
    design_metadata = {}
    approved_legacy = set()
    provisional_assets = set()
    manifests = manifest_cache if manifest_cache is not None else load_manifests(root)
    for data in manifests:
        try:
            record = VisualAssetRecord.from_dict(data)
            if data.get('approved') is True:
                approved_legacy.add(record.asset_id)
            if record.asset_id in records:
                records[record.asset_id] = None
            else:
                records[record.asset_id] = record
                if data.get('provisional') is True:
                    provisional_assets.add(record.asset_id)
                if 'presentation_status' in data:
                    design_metadata[record.asset_id] = {
                        'presentation_status': data['presentation_status'],
                        'provisional': data.get('provisional') is True,
                        'creative_completion': data.get('creative_completion', {}),
                    }
        except (OSError, ValueError, KeyError, TypeError):
            continue
    # Validate the entire parent chain, including effective cutoff: the core
    # selector validates fact lineage but does not check every parent cutoff.
    def safe_lineage(record, seen):
        if record.asset_id in seen or record.effective_cutoff > cutoff:
            return False
        return all((parent := records.get(pid)) is not None
                   and parent.self_id == record.self_id and parent.persona_id == record.persona_id
                   and safe_lineage(parent, seen | {record.asset_id}) for pid in record.parent_asset_ids)

    eligible_records = [
        record for record in records.values()
        if record is not None and safe_lineage(record, set()) and record.transitive_facts(records)
    ]
    for record in eligible_records:
        registry.register(record)
    from echotales.pipeline.bible.design_sheets import _presentation_facts

    selector = VisualMemorySelector(store, novel_id=board.novel_id)
    for member in panel.cast:
        if member.invented:
            continue
        # Only a unique, explicitly compatible body can contribute bodily facts.
        state = selector.resolver.state_of(member.entity_id, target_kind=TargetKind.SELF,
                                           position=position, knowledge_pos=cutoff)
        personas = set(state.persona_ids)
        if member.persona_id:
            personas &= {member.persona_id}
        member_registry = registry
        if len(personas) == 1:
            pid = next(iter(personas))
            attrs = selector.resolver.resolve_admissible_attributes(pid, target_kind=TargetKind.PERSONA,
                                                                      position=position, knowledge_pos=cutoff)
            values = {a.key: a.value for a in attrs if a.key in APPEARANCE_KEYS and a.value}
            if values:
                result['design_clauses'][member.entity_id] = ', '.join(f'{k.replace("_", " ")}: {v}' for k, v in sorted(values.items()))
            if _presentation_facts(store, member.entity_id, pid, position, cutoff)[2] == 'known':
                excluded = {
                    r.asset_id for r in eligible_records
                    if r.asset_id in provisional_assets and r.self_id == member.entity_id and r.persona_id == pid
                }
                if excluded:
                    member_registry = VisualAssetRegistry()
                    for r in eligible_records:
                        if r.asset_id in excluded:
                            result['rejected'].append({
                                'self_id': member.entity_id,
                                'asset_id': r.asset_id,
                                'reason': 'provisional_superseded_by_known_presentation',
                            })
                        else:
                            member_registry.register(r)
        request = VisualRequest(self_id=member.entity_id, story_pos=position, discourse_cutoff=cutoff,
                                target_persona_id=member.persona_id)
        selection = selector.select(request, member_registry)
        result['rejected'].extend({'self_id': member.entity_id, 'asset_id': ev.asset_id,
                                   'reason': ev.rejection_reason.value} for ev in selection.candidate_evaluations
                                  if not ev.admissible)
        if len(personas) != 1:
            result['rejected'].append({'self_id': member.entity_id, 'reason': 'ambiguous_embodiment'})
            continue
        asset = selection.selected_asset
        if asset is None:
            result['rejected'].append({'self_id': member.entity_id, 'reason': selection.reason.value})
            continue
        path = Path(asset.image_path)
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if not path.is_relative_to(root) or not path.is_file() or not asset.image_content_digest:
            result['rejected'].append({'self_id': member.entity_id, 'asset_id': asset.asset_id, 'reason': 'missing_or_unverified_image'})
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        recorded = asset.image_content_digest
        legacy_verified = (asset.asset_id in approved_legacy and re.fullmatch(r'[0-9a-f]{16}', recorded)
                           and digest.startswith(recorded))
        if digest != recorded and not legacy_verified:
            result['rejected'].append({'self_id': member.entity_id, 'asset_id': asset.asset_id, 'reason': 'image_hash_mismatch'})
            continue
        result['references'].append(str(path))
        result['reference_hashes'][str(path)] = digest
        result['provenance'].append({'path': str(path), 'self_id': member.entity_id, 'persona_id': asset.persona_id,
                                     'asset_id': asset.asset_id, 'story_pos': position,
                                     'cutoff': cutoff.model_dump(),
                                     'design_status': design_metadata.get(asset.asset_id, {}),
                                     'source_facts': [f.to_dict() for f in sorted(asset.transitive_facts(registry.as_mapping()), key=lambda f: f.fact_ref)]})
    return result


def load_manifests(root: Path) -> list[dict]:
    """Read a novel's manifests once for a batch of panels."""
    result = []
    for manifest in sorted(root.rglob('*_manifest.json')) if root.is_dir() else ():
        # Run-local generated sheets are selected only when explicitly supplied.
        if 'design_sheets' in manifest.relative_to(root).parts:
            continue
        try:
            data = json.loads(manifest.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                result.append(data)
        except (OSError, ValueError):
            continue
    return result
