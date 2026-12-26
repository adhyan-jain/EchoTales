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

from echotales.core.enums import TargetKind, TruthStatus
from echotales.core.interval import Certainty
from echotales.core.models import DiscoursePosition
from echotales.core.visual_memory import (
    DisclosurePolicy,
    VisualAssetKind,
    VisualAssetRecord,
    VisualAssetRegistry,
    VisualMemorySelector,
    VisualRequest,
)
from echotales.pipeline import paths
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.resolve.appearance_extract import APPEARANCE_KEYS
from echotales.pipeline.storyboard.schema import Layer, Storyboard

ATTIRE_KEYS = ("attire", "outfit", "typical_attire")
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


_FACE_TRAITS = frozenset({
    'age', 'age_band', 'hair_color', 'hair_style', 'eye_color', 'eye_shape', 'skin_tone',
    'face_shape', 'facial_hair', 'distinguishing_features',
})
_CAST_RECIPE = 'scripts/ceiling/run_cast.py:254–266,358–359'


def _reference_path(root, path):
    path = (root / path).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError('missing_or_unverified_image')
    return path


def _verified_reference(root, asset, approved):
    path = _reference_path(root, asset.image_path)
    recorded = asset.image_content_digest
    if not recorded:
        raise ValueError('missing_or_unverified_image')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    legacy = approved and re.fullmatch(r'[0-9a-f]{16}', recorded) and digest.startswith(recorded)
    if digest != recorded and not legacy:
        raise ValueError('image_hash_mismatch')
    return str(path), digest


def register_cast_portrait(record: VisualAssetRecord, *, novel_root: Path, selection: str, approval_ref: str) -> Path:
    """Publish a reviewed pick with explicit embodiment and disclosure provenance.

    Cast v2 ranked candidates by identity and shared style. Its picks.json only
    saved paths, so cannot establish when a body or any of its traits is safe.
    """
    if (record.asset_kind != VisualAssetKind.CHARACTER_PORTRAIT or not record.source_facts
            or not record.self_id or not record.persona_id or not selection.strip() or not approval_ref.strip()
            or not re.fullmatch(r'[\w.-]+', record.asset_id)):
        raise ValueError('cast portrait requires identity, source facts, selection and owner approval')
    root = novel_root.resolve()
    original = (root / record.image_path).resolve()
    if not original.is_file():
        raise ValueError('missing_or_unverified_image')
    content = original.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if not content or record.image_content_digest != digest:
        raise ValueError('cast portrait image_hash_mismatch')
    directory = (root / 'cast_portraits').resolve()
    if not directory.is_relative_to(root):
        raise ValueError('cast portrait registry escapes the novel root')
    # Research picks live outside the novel registry. Publish the checked bytes
    # by hash before the manifest, so an interrupted copy cannot become eligible.
    suffix = original.suffix.lower()
    if suffix not in {'.png', '.jpg', '.jpeg', '.webp'}:
        suffix = '.portrait'
    image = directory / f'{digest}{suffix}'
    atomic_write(image, content)
    manifest = directory / f'{record.asset_id}_manifest.json'
    payload = dict(record.to_dict(), image_path=str(image.relative_to(root)),
                   manifest_path=str(manifest), source_type='cast_portrait', approved=True,
                   approval_ref=approval_ref.strip(), selection=selection.strip(), selection_recipe=_CAST_RECIPE)
    atomic_write(manifest, json.dumps(payload, indent=2, ensure_ascii=False))
    return manifest


#: Past the last block of any chapter, and still before the next one.
_CHAPTER_END = 99_999


def resolve_member_personas(resolver, member, position, cutoff):
    """Preserve valid pins while recovering bodies changed by a persona rebuild.

    RI ch1's old board pinned the previous body after its interval ended; the
    replacement must still be certain, and disclosed by the end of this panel's chapter: a page is drawn by someone
    who has read the chapter. With the panel's own block as the cutoff, the boy at the window was drawn as the old
    man he had been, because the text says he was reborn only a few lines further down.
    """
    cutoff = DiscoursePosition(chapter=cutoff.chapter, offset=_CHAPTER_END)
    state = resolver.state_of(member.entity_id, target_kind=TargetKind.SELF,
                              position=position, knowledge_pos=cutoff, include_plausible=False)
    personas = set(state.persona_ids)
    if not member.persona_id or member.persona_id in personas:
        return {member.persona_id} if member.persona_id else personas
    # Repin only a stale epoch of this same self (a body it really had). An id the self was never
    # bound to is an explicit request for another body, which must not borrow this body's face.
    own = {b.persona_id for b in resolver.store.get_self_persona_bindings(self_id=member.entity_id)}
    return personas if member.persona_id in own else set()


def references_for_panel(store, board, panel, *, data_root, manifest_cache=None, include_face_anchors=True) -> dict:
    """Return safe reference paths, grounded appearance clauses, and an audit trail.

    A panel spanning blocks is bounded by its earliest block. A non-present
    segment is conditioned only when it carries a validated `story_pos`
    (see `resolve_panel_coordinates`); otherwise its characters are left unconditioned.
    """
    result = {"references": [], "design_clauses": {}, "attire": {}, "rejected": [], "reference_hashes": {}, "provenance": [], "face_anchors": {}, "audit": []}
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
    cast_portraits = set()
    manifests = manifest_cache if manifest_cache is not None else load_manifests(root, include_approved_sheets=include_face_anchors)
    for data in manifests:
        try:
            record = VisualAssetRecord.from_dict(data)
            if data.get('source_type') == 'cast_portrait':
                cast_portraits.add(record.asset_id)
                if (include_face_anchors and record.source_facts and data.get('approved') is True
                        and data.get('selection_recipe') == _CAST_RECIPE
                        and all(isinstance(data.get(k), str) and data[k].strip()
                                for k in ('approval_ref', 'selection'))
                        and re.fullmatch(r'[0-9a-f]{64}', record.image_content_digest)):
                    approved_legacy.add(record.asset_id)
            elif data.get('approved') is True:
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
    def safe_lineage(record, seen, *, for_face=False):
        if record.asset_id in seen or record.effective_cutoff > cutoff:
            return False
        if for_face and record.story_interval.contains(position) is not Certainty.CERTAIN:
            return False
        return all((parent := records.get(pid)) is not None
                   and parent.self_id == record.self_id and parent.persona_id == record.persona_id
                   and safe_lineage(parent, seen | {record.asset_id}, for_face=for_face) for pid in record.parent_asset_ids)

    eligible_records = [
        record for record in records.values()
        if record is not None and safe_lineage(record, set()) and record.transitive_facts(records)
    ]
    for record in eligible_records:
        if record.asset_id not in cast_portraits:
            registry.register(record)
    face_registry = VisualAssetRegistry()
    if include_face_anchors:
        for record in eligible_records:
            if safe_lineage(record, set(), for_face=True):
                face_registry.register(record)
    from echotales.pipeline.bible.design_sheets import _presentation_facts

    selector = VisualMemorySelector(store, novel_id=board.novel_id)
    for member in panel.cast:
        if member.invented:
            continue
        # Only a unique, explicitly compatible body can contribute bodily facts. include_plausible=False matches
        # VisualMemorySelector.select, so the body chosen for facts is the body the selector will admit.
        personas = resolve_member_personas(selector.resolver, member, position, cutoff)
        member_registry = registry
        if len(personas) == 1:
            pid = next(iter(personas))
            if member.persona_id and member.persona_id != pid:
                result['audit'].append({'self_id': member.entity_id, 'reason': 'persona_repinned',
                                        'from': member.persona_id, 'to': pid})
            attrs = selector.resolver.resolve_admissible_attributes(pid, target_kind=TargetKind.PERSONA,
                                                                      position=position, knowledge_pos=cutoff)
            # V6's shared crown overrode sourced outfits. Keep the same bitemporal
            # scope as the appearance clauses, but track clothing by wearer.
            values = {a.key: a.value for a in attrs if a.key in (*APPEARANCE_KEYS, "age") and a.key not in ATTIRE_KEYS and a.value}
            attire = {a.key: a.value for a in attrs if a.key in ATTIRE_KEYS and a.value}
            if attire:
                result['attire'][member.entity_id] = next(attire[key] for key in ATTIRE_KEYS if key in attire)
            if values:
                result['design_clauses'][member.entity_id] = ', '.join(f'{k.replace("_", " ")}: {v}' for k, v in sorted(values.items()))
            presentation, _, presentation_status = _presentation_facts(store, member.entity_id, pid, position, cutoff)
            if presentation_status == 'known':
                excluded = {
                    r.asset_id for r in eligible_records
                    if r.asset_id in provisional_assets and r.self_id == member.entity_id and r.persona_id == pid
                }
                if excluded:
                    member_registry = VisualAssetRegistry()
                    for r in registry.as_mapping().values():
                        if r.asset_id in excluded:
                            result['rejected'].append({
                                'self_id': member.entity_id,
                                'asset_id': r.asset_id,
                                'reason': 'provisional_superseded_by_known_presentation',
                            })
                        else:
                            member_registry.register(r)
        request = VisualRequest(self_id=member.entity_id, story_pos=position, discourse_cutoff=cutoff,
                                target_persona_id=next(iter(personas)) if len(personas) == 1 else None, policy=policy)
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
        if include_face_anchors:
            # Klein's chosen sheet can be unapproved. Rank only approved, scoped,
            # hash-verified face candidates so that winner cannot shadow a cast pick.
            face_candidates = sorted(
                (r for r in face_registry.find_for_self(member.entity_id, request.requested_asset_kind)
                 if r.asset_id in approved_legacy
                 and not (presentation_status == 'known' and r.asset_id in provisional_assets)),
                key=lambda r: (r.asset_id in cast_portraits, -r.effective_cutoff.as_sortable(), r.asset_id),
            )
            for candidate in face_candidates:
                evaluation = selector.evaluate_candidate(candidate, request, face_registry, personas)
                if not evaluation.admissible:
                    result['rejected'].append({'self_id': member.entity_id, 'asset_id': candidate.asset_id,
                                               'reason': evaluation.rejection_reason.value})
                    continue
                facts = candidate.transitive_facts(face_registry.as_mapping())
                if not facts or any(f.truth_status is not TruthStatus.TRUE
                                    or f.valid_interval.contains(position) is not Certainty.CERTAIN for f in facts):
                    result['rejected'].append({'self_id': member.entity_id, 'asset_id': candidate.asset_id,
                                               'reason': 'face_traits_outside_story_scope'})
                    continue
                try:
                    face_path, face_hash = _verified_reference(root, candidate, approved=True)
                except (OSError, ValueError) as exc:
                    result['rejected'].append({'self_id': member.entity_id, 'asset_id': candidate.asset_id,
                                               'reason': str(exc) if isinstance(exc, ValueError) else 'missing_or_unverified_image'})
                    continue
                traits = {a.key: a.value for a in attrs if a.key in _FACE_TRAITS and a.value.strip()
                          and a.value.strip().casefold() not in {'unknown', 'unspecified', 'unclear'}}
                if presentation:
                    traits['presentation'] = presentation
                result['face_anchors'][member.entity_id, pid] = {
                    'self_id': member.entity_id, 'persona_id': pid, 'asset_id': candidate.asset_id,
                    'path': face_path, 'sha256': face_hash, 'traits': traits,
                    'source_type': 'cast_portrait' if candidate.asset_id in cast_portraits else 'design_sheet',
                }
                break
        asset = selection.selected_asset
        if asset is None:
            result['rejected'].append({'self_id': member.entity_id, 'reason': selection.reason.value})
            continue
        try:
            path, digest = _verified_reference(root, asset, asset.asset_id in approved_legacy)
        except (OSError, ValueError) as exc:
            result['rejected'].append({'self_id': member.entity_id, 'asset_id': asset.asset_id,
                                       'reason': str(exc) if isinstance(exc, ValueError) else 'missing_or_unverified_image'})
            continue
        result['references'].append(str(path))
        result['reference_hashes'][str(path)] = digest
        result['provenance'].append({'path': str(path), 'self_id': member.entity_id, 'persona_id': asset.persona_id,
                                     'asset_id': asset.asset_id, 'story_pos': position,
                                     'cutoff': cutoff.model_dump(),
                                     'design_status': design_metadata.get(asset.asset_id, {}),
                                     'source_facts': [f.to_dict() for f in sorted(asset.transitive_facts(registry.as_mapping()), key=lambda f: f.fact_ref)]})
    return result


def load_manifests(root: Path, *, include_approved_sheets=False) -> list[dict]:
    """Read a novel's manifests once for a batch of panels."""
    result = []
    for manifest in sorted(root.rglob('*_manifest.json')) if root.is_dir() else ():
        run_local = 'design_sheets' in manifest.relative_to(root).parts
        if run_local and not include_approved_sheets:
            continue
        try:
            data = json.loads(manifest.read_text(encoding='utf-8'))
            # Generated sheets stay run-local until the owner approves the exact manifest.
            if isinstance(data, dict) and (not run_local or data.get('approved') is True):
                result.append(data)
        except (OSError, ValueError):
            continue
    return result
