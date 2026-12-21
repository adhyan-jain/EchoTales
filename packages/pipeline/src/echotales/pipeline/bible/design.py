"""Build a disclosure-bounded, panel-local art direction plan."""

from __future__ import annotations

from collections import Counter

from echotales.core.design_brief import AttestedTrait, build_design_brief
from echotales.core.enums import TargetKind
from echotales.core.visual_memory import VisualMemorySelector
from echotales.pipeline import paths
from echotales.pipeline.bible.concepts import choose_completion
from echotales.pipeline.bible.references import (
    load_manifests,
    references_for_panel,
    resolve_member_personas,
    resolve_panel_coordinates,
)
from echotales.pipeline.bible.world_style import (
    scene_lighting_map,
    scene_style,
    split_approved_style,
)
from echotales.pipeline.storyboard.schema import Layer, Shape

_ALIASES = {
    "age_band": "age_band", "attire": "outfit", "typical_attire": "outfit", "outfit": "outfit",
    "hair": "hair", "hair_color": "hair", "hair_colour": "hair", "build": "build",
    "eye_color": "eye_colour", "eye_colour": "eye_colour", "signature_item": "signature_item",
    "signature_items": "signature_item", "silhouette": "silhouette", "palette": "palette", "posture": "posture",
}


def build_design_plan(
    store, board, *, data_root, quality, extra_manifests=(), world_profile=None, style_override=None,
    include_face_anchors=False, reviewed_rules=None, source_blocks=None, frames=None,
) -> dict:
    """Plan per-panel designs; uncertain story time and embodiment abstain.

    Completions are stylistic suggestions, never facts. Their scope includes the
    specific panel's story position and earliest source block disclosure cutoff.
    """
    root = paths.novel_root(board.novel_id, data_root=data_root).resolve()
    manifests = [*load_manifests(root, include_approved_sheets=include_face_anchors), *extra_manifests]
    segments = {s.segment_id: s for s in board.segments}
    counts = Counter(
        m.entity_id for p in board.panels
        if not p.withheld and p.shape != Shape.TEXT_ONLY and p.layer == Layer.PRESENT
        and p.segment_id in segments and segments[p.segment_id].layer == Layer.PRESENT
        for m in p.cast if not m.invented
    )
    minimum = 1 if quality == "high" else 2
    prominent = {k for k in sorted(counts, key=lambda k: (-counts[k], k))[:4] if counts[k] >= minimum}
    selector = VisualMemorySelector(store, novel_id=board.novel_id) if store is not None else None
    get_chapter = getattr(store, "get_chapter", None)
    chapter = get_chapter(board.novel_id, board.chapter) if callable(get_chapter) else None
    if source_blocks is None:
        source_blocks = {b.index: b.text for b in chapter.blocks if b.block_type.is_story_content} if chapter else {}
    # The approved lead bypasses induction. The indoor and night grades still
    # need their own evidence from the reviewed scene and disclosed narration.
    if frames is None:
        from echotales.pipeline.storyboard.scene_objects import project_scene

        frames = {pid: frame for pid, *_rest, frame in project_scene(board, source_blocks)}
    grades = scene_lighting_map(board, source_blocks, reviewed_rules or {}, frames)
    approved, diagnostics = split_approved_style(style_override) if style_override else (None, [])
    panels, concepts = {}, []
    for panel in board.panels:
        info = references_for_panel(
            store, board, panel, data_root=data_root, manifest_cache=manifests, include_face_anchors=include_face_anchors,
        )
        # JSON plans carry the identity pair explicitly because JSON object keys cannot be tuples.
        if include_face_anchors:
            info['face_anchors'] = list(info['face_anchors'].values())
        else:
            del info['face_anchors']
        # World induction sees multiple chapters. Use the same early disclosure boundary as appearance.
        cutoff = min(panel.source_blocks) if panel.source_blocks else None
        facts = (world_profile.facts_at(board.chapter, cutoff)
                 if world_profile is not None and cutoff in source_blocks and not panel.withheld else None)
        info["world_style"] = scene_style(
            segments.get(panel.segment_id), panel, extracted_facts=facts,
            source_blocks=source_blocks, style_override=approved, grade=grades[panel.panel_id],
            frame=frames[panel.panel_id],
        )
        panels[panel.panel_id] = info
        if not selector or not chapter or (info['rejected'] and any(
            r['reason'] in {'missing_scope_or_withheld', 'ambiguous_chapter_cutoff', 'invalid_source_blocks', 'unknown_story_time'}
            for r in info['rejected']
        )):
            continue
        # Same coordinates the references used, so concepts and reference images agree on the body.
        coords = resolve_panel_coordinates(board, segments.get(panel.segment_id), panel, chapter)
        if coords is None:
            continue
        position, cutoff, _policy = coords
        peers = []
        for member in panel.cast:
            if member.invented or member.entity_id not in prominent:
                continue
            personas = resolve_member_personas(selector.resolver, member, position, cutoff)
            if len(personas) != 1:
                continue
            persona = next(iter(personas))
            attrs = selector.resolver.resolve_admissible_attributes(
                persona, target_kind=TargetKind.PERSONA, position=position, knowledge_pos=cutoff)
            # Core's brief is chapter-bounded. Populate it from the resolver's
            # finer block-bounded winners, preserving their source IDs.
            brief = build_design_brief(attrs, persona, position)
            for attr in attrs:
                slot = _ALIASES.get(attr.key)
                if slot and attr.value:
                    brief.traits[slot] = AttestedTrait(attr.value, attr.source_row_id)
            brief.gaps = [k for k in ('silhouette', 'palette', 'signature_item', 'posture') if k not in brief.traits]
            brief.character_id = member.entity_id
            brief.design = choose_completion(brief, peers)
            peers.append(brief)
            grounded = {k: {'value': v.value, 'source_fact_id': v.source_fact_id} for k, v in brief.traits.items()}
            concepts.append({'panel_id': panel.panel_id, 'self_id': member.entity_id,
                             'persona_id': persona, 'story_pos': position, 'cutoff': cutoff.model_dump(),
                             'grounded_traits': grounded, 'fictional_completion': brief.design})
            # Z-Image drew the fictional silhouette as a looming figure and shifted scenes grey
            # in the 2026-12-21 render; reserve these suggestions for design sheets.
    return {'panels': panels, 'concepts': concepts, 'diagnostics': diagnostics}
