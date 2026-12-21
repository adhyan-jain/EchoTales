"""Disclosure-scoped character conditioning for storyboard panels.

Only manifests emitted as VisualAssetRecords are eligible; legacy portraits and
unscoped, whole-book design descriptions do not establish disclosure safety.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from echotales.core.enums import TargetKind
from echotales.core.models import DiscoursePosition
from echotales.core.visual_memory import (
    DisclosurePolicy,
    VisualAssetRecord,
    VisualAssetRegistry,
    VisualMemorySelector,
    VisualRequest,
)
from echotales.pipeline import paths
from echotales.pipeline.resolve.appearance_extract import APPEARANCE_KEYS
from echotales.pipeline.storyboard.schema import Layer, Storyboard

_RETROSPECTIVE_LAYERS = {Layer.PAST, Layer.MEMORY}


def resolve_panel_coordinates(board, segment, panel, chapter):
    """Story position, reader cutoff and disclosure policy for one panel, or None when time is unknown.

    The two axes are never conflated: the cutoff is always the panel's own discourse block in `board.chapter`
    (what the reader has been told), while the story position is where the depicted events sit. RI ch1 applied
    identity references to 0 of 64 panels because every non-PRESENT segment was refused here; a located PAST or
    MEMORY segment now selects the body that held at `segment.story_pos` without widening what may be disclosed.
    Dream, imagined and lore layers, unlocated flashbacks, and positions after the present panel stay None.
    """
    if segment is None:
        return None
    block = min(panel.source_blocks)
    cutoff = DiscoursePosition(chapter=int(board.chapter), offset=block)
    present_pos = board.chapter + block / len(chapter.blocks)
    if segment.layer == Layer.PRESENT and panel.layer == Layer.PRESENT:
        return present_pos, cutoff, DisclosurePolicy.IN_SEQUENCE
    if segment.layer in _RETROSPECTIVE_LAYERS and panel.layer in _RETROSPECTIVE_LAYERS:
        pos = segment.story_pos
        if (isinstance(pos, (int, float)) and not isinstance(pos, bool) and math.isfinite(pos)
                and 0 <= pos <= present_pos):
            return float(pos), cutoff, DisclosurePolicy.RETROSPECTIVE
    return None


def assign_narrated_in_place_positions(board: Storyboard, n_blocks_by_chapter: dict[float, int]) -> Storyboard:
    """Locate past-layer segments that the text narrates in their own story order.

    A chapter that opens in the past and then moves to the present tells that past directly, so its story
    position is where it is read. A past segment inside a present scene (a PRESENT segment before it and another
    in the same place after it) is a recollection interrupting that scene, whose true time the text does not give,
    so it stays unlocated. MEMORY, DREAM, IMAGINED and LORE are never guessed, and an existing position is kept.
    """
    present = [s for s in board.segments if s.layer == Layer.PRESENT]

    def interrupts_present_scene(seg) -> bool:
        return any(a.chapter == seg.chapter and a.block_from < seg.block_from
                   and any(b.chapter == seg.chapter and b.block_from > seg.block_to and b.place == a.place
                           for b in present)
                   for a in present)

    out = board.model_copy(deep=True)
    for seg in out.segments:
        n_blocks = n_blocks_by_chapter.get(seg.chapter)
        if (seg.layer != Layer.PAST or seg.story_pos is not None or not n_blocks
                or interrupts_present_scene(seg)):
            continue
        seg.story_pos = seg.chapter + seg.block_from / n_blocks
        seg.story_pos_source = "narrated_in_place"
    return out


def references_for_panel(store, board, panel, *, data_root, manifest_cache=None) -> dict:
    """Return safe reference paths, grounded appearance clauses, and an audit trail.

    A panel spanning blocks is bounded by its earliest block. A non-present
    segment is conditioned only when it carries a validated `story_pos`
    (see `resolve_panel_coordinates`); otherwise its characters are left unconditioned.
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
    coords = resolve_panel_coordinates(board, segment, panel, chapter)
    if coords is None:
        result["rejected"].append({"reason": "unknown_story_time"})
        return result
    position, cutoff, policy = coords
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
        # Only a unique, explicitly compatible body can contribute bodily facts. include_plausible=False matches
        # VisualMemorySelector.select, so the body chosen for facts is the body the selector will admit.
        state = selector.resolver.state_of(member.entity_id, target_kind=TargetKind.SELF,
                                           position=position, knowledge_pos=cutoff, include_plausible=False)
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
                                target_persona_id=member.persona_id, policy=policy)
        selection = selector.select(request, member_registry)
        result['rejected'].extend({'self_id': member.entity_id, 'asset_id': ev.asset_id,
                                   'reason': ev.rejection_reason.value} for ev in selection.candidate_evaluations
                                  if not ev.admissible)
        # Distinct codes: 0 bodies is a data gap to fill, >1 (clone/avatar) is an identity ambiguity to review.
        if not personas:
            result['rejected'].append({'self_id': member.entity_id, 'reason': 'no_persona'})
            continue
        if len(personas) > 1:
            result['rejected'].append({'self_id': member.entity_id, 'reason': 'multiple_personas_unresolved'})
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
