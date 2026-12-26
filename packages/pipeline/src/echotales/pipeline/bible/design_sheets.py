"""Generate a small set of run-local, evidence-scoped character sheets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path

from echotales.core.design_brief import AttestedTrait, DesignBrief, check_design_against_brief
from echotales.core.enums import OBSERVER_READER, AttributeCertainty, TargetKind, TruthStatus
from echotales.core.interval import Certainty
from echotales.core.models import MAIN_TIMELINE, DiscoursePosition
from echotales.core.readset import observable_ref
from echotales.core.state import _temporal_certainty, _visible_to_observer, current_bindings
from echotales.core.visual_memory import (
    FactProvenance,
    VisualAssetKind,
    VisualAssetRecord,
    VisualMemorySelector,
)
from echotales.pipeline.bible.design import _ALIASES
from echotales.pipeline.bible.references import resolve_member_personas
from echotales.pipeline.persistence import atomic_write
from echotales.pipeline.render.engine import renderer_spec
from echotales.pipeline.resolve.appearance_extract import APPEARANCE_KEYS
from echotales.pipeline.storyboard.schema import Layer, Shape


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


_PRESENTATION = {
    "female": "feminine", "woman": "feminine", "feminine": "feminine",
    "male": "masculine", "man": "masculine", "masculine": "masculine",
}


def _presentation_facts(store, sid, pid, position, cutoff):
    """Return known presentation, no evidence yet, or conflicting/invalid visible evidence."""
    facts = []
    values = set()
    for kind, target in ((TargetKind.SELF, sid), (TargetKind.PERSONA, pid)):
        for attr in store.get_attributes(kind, target):
            if attr.key not in {"gender", "visual_presentation"}:
                continue
            if not _visible_to_observer(attr, OBSERVER_READER, cutoff):
                continue
            if _temporal_certainty(attr, MAIN_TIMELINE, position) is not Certainty.CERTAIN:
                continue
            # A visible claim that is uncertain, retracted, or lacks provenance is not the same as
            # having no presentation claim yet. Keep abstaining on that conflict.
            if (attr.truth_status is not TruthStatus.TRUE or
                    attr.attribute_certainty is not AttributeCertainty.ESTABLISHED or
                    attr.source_row_id is None or not attr.evidence.strip()):
                return None, [], 'ambiguous'
            value = _PRESENTATION.get(attr.value.strip().casefold())
            if value is None:
                return None, [], 'ambiguous'
            values.add(value)
            facts.append(attr)
    if len(values) != 1:
        return None, [], 'ambiguous' if values else 'unknown'
    return next(iter(values)), facts, 'known'


def generate_design_sheets(store, board, design_plan, *, data_root, run_dir, backend, render) -> dict:
    """Render at most two leads; cached images are valid only for identical evidence.

    Returns ``sheets`` (asset_id, image_path, manifest_path, self_id, persona_id,
    panel_id, sha256, reused) and ``measurements`` from the injected renderer.
    Sidecars remain unapproved and must be explicitly supplied to the plan.
    """
    del data_root
    result = {'sheets': [], 'measurements': None}
    if store is None or int(board.chapter) != board.chapter:
        return result
    renderer = renderer_spec(backend)
    chapter = store.get_chapter(board.novel_id, board.chapter)
    if chapter is None or not chapter.blocks:
        return result
    block_indices = {block.index for block in chapter.blocks}
    panels = {p.panel_id: p for p in board.panels}
    segments = {s.segment_id: s for s in board.segments}
    selector = VisualMemorySelector(store, novel_id=board.novel_id)
    out = Path(run_dir).resolve() / 'design_sheets'
    seen = set()
    pending = []
    # A provisional gender-ambiguous sheet can itself be rendered with a gendered appearance.
    # If the chapter later discloses presentation, defer the one reusable sheet to the first
    # in-sequence disclosure instead of letting a provisional image override that evidence.
    leads_with_known_presentation = set()
    for concept in design_plan.get('concepts', []):
        try:
            status = _presentation_facts(
                store, concept.get('self_id'), concept.get('persona_id'), concept.get('story_pos'),
                DiscoursePosition.model_validate(concept.get('cutoff')),
            )[2]
        except (TypeError, ValueError):
            continue
        if status == 'known':
            leads_with_known_presentation.add(concept.get('self_id'))
    for concept in design_plan.get('concepts', []):
        if len(seen) >= 2:
            break
        panel = panels.get(concept.get('panel_id'))
        if (panel is None or panel.withheld or panel.shape == Shape.TEXT_ONLY or not panel.source_blocks
                or any(b not in block_indices for b in panel.source_blocks)):
            continue
        segment = segments.get(panel.segment_id)
        if not segment or segment.layer != Layer.PRESENT or panel.layer != Layer.PRESENT:
            continue
        sid, pid = concept.get('self_id'), concept.get('persona_id')
        if sid in seen or not any(m.entity_id == sid and not m.invented and
                                  (not m.persona_id or m.persona_id == pid) for m in panel.cast):
            continue
        cutoff = DiscoursePosition(chapter=int(board.chapter), offset=min(panel.source_blocks))
        position = board.chapter + min(panel.source_blocks) / len(chapter.blocks)
        if concept.get('cutoff') != cutoff.model_dump() or concept.get('story_pos') != position:
            continue
        # The same body choice as the panels, or a body explained a few lines below its first scene gets no sheet.
        member = next(m for m in panel.cast if m.entity_id == sid)
        if resolve_member_personas(selector.resolver, member, position, cutoff) != {pid}:
            continue
        bindings = [b for b in current_bindings(store.get_self_persona_bindings(self_id=sid))
                    if b.persona_id == pid and b.learned_at_pos.chapter <= cutoff.chapter and b.interval.contains(position) is Certainty.CERTAIN]
        if len(bindings) != 1:
            continue
        attrs = selector.resolver.resolve_admissible_attributes(pid, target_kind=TargetKind.PERSONA,
                                                                 position=position, knowledge_pos=cutoff)
        presentation, presentation_attrs, presentation_status = _presentation_facts(store, sid, pid, position, cutoff)
        if presentation_status == 'ambiguous':
            continue
        if presentation_status == 'unknown' and sid in leads_with_known_presentation:
            continue
        grounded = concept.get('grounded_traits', {})
        selected = []
        for attr in attrs:
            trait = grounded.get(_ALIASES.get(attr.key, ''), {})
            if (attr.key in APPEARANCE_KEYS and attr.value and attr.source_row_id is not None
                    and trait.get('value') == attr.value and trait.get('source_fact_id') == attr.source_row_id):
                selected.append(attr)
        if not selected:
            continue
        brief = DesignBrief(sid, position, traits={_ALIASES[a.key]: AttestedTrait(a.value, a.source_row_id)
                                                     for a in selected if a.key in _ALIASES})
        completion = concept.get('fictional_completion', {})
        if not isinstance(completion, dict) or any(k not in {'silhouette', 'palette', 'posture'} or
                                                   not isinstance(v, str) for k, v in completion.items()):
            continue
        if any(k in brief.traits for k in completion) or check_design_against_brief(brief, completion):
            continue
        facts = tuple(FactProvenance(fact_ref=observable_ref(a), learned_at_pos=a.learned_at_pos,
                                     valid_interval=a.interval, retracted_at=a.retracted_at,
                                     observer_id=a.observer_id, truth_status=a.truth_status,
                                     certainty=a.interval.contains(position), source_row_id=a.source_row_id)
                      for a in [*selected, *presentation_attrs])
        person = f'{presentation}-presenting person' if presentation else 'gender-ambiguous person'
        parts = [f'Single {person}, full-body standing figure, front three-quarter view, plain light neutral background']
        parts.extend(f'{a.key.replace("_", " ")}: {a.value}' for a in selected)
        parts.extend(f'{k}: {v}' for k, v in sorted(completion.items()))
        parts.append('flat cel-shaded manhwa illustration, clean lineart')
        prompt = ', '.join(parts)
        evidence = {'self_id': sid, 'persona_id': pid, 'interval': bindings[0].interval.model_dump(),
                    'facts': [f.to_dict() for f in facts], 'cutoff': cutoff.model_dump(), 'position': position,
                    'prompt': prompt, 'backend': backend, 'renderer': renderer, 'version': 3,
                    'presentation_status': presentation_status}
        key = _digest(evidence)
        asset_id = f'sheet_{key[:24]}'
        image = out / f'{asset_id}.png'
        manifest = out / f'{asset_id}_manifest.json'
        receipt_path = out / f'{asset_id}_receipt.json'
        seed = int(key[:15], 16)
        record = VisualAssetRecord(asset_id=asset_id, asset_kind=VisualAssetKind.CHARACTER_PORTRAIT,
                                   self_id=sid, persona_id=pid, story_interval=bindings[0].interval,
                                   source_facts=facts, effective_cutoff=cutoff, story_pos=position,
                                   discourse_cutoff=cutoff, prompt=prompt, manifest_path=str(manifest),
                                   image_path=str(image), prompt_digest=hashlib.sha256(prompt.encode()).hexdigest(),
                                   engine_id=backend, seed=seed)
        metadata = {'asset_id': asset_id, 'image_path': str(image), 'manifest_path': str(manifest),
                    'receipt_path': str(receipt_path),
                    'self_id': sid, 'persona_id': pid, 'panel_id': panel.panel_id,
                    'presentation_status': presentation_status,
                    'provisional': presentation_status == 'unknown',
                    'creative_completion': completion}
        seen.add(sid)
        try:
            old = VisualAssetRecord.from_dict(json.loads(manifest.read_text(encoding='utf-8')))
            actual = hashlib.sha256(image.read_bytes()).hexdigest()
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            valid = (old == replace(record, image_content_digest=actual)
                     and receipt.get('renderer') == renderer
                     and receipt.get('sha256') == actual and receipt.get('prompt') == prompt
                     and receipt.get('seed') == seed
                     and receipt.get('protected_coverage') == {f'design_clause_{i}': True for i in range(len(parts))})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            valid = False
        if valid:
            result['sheets'].append({**metadata, 'sha256': actual, 'reused': True})
        else:
            request = {'panel_id': asset_id, 'prompt': prompt,
                       'protected': {f'design_clause_{i}': part for i, part in enumerate(parts)}, 'references': [],
                       'width': 576, 'height': 768, 'seed': seed, 'output_path': str(image)}
            pending.append((record, metadata, request))
    if pending:
        out.mkdir(parents=True, exist_ok=True)
        receipts, result['measurements'] = render([row[2] for row in pending], backend)
        if len(receipts) != len(pending):
            raise RuntimeError('sheet renderer returned an unexpected number of receipts')
        for (record, metadata, request), receipt in zip(pending, receipts, strict=True):
            image = Path(metadata['image_path'])
            digest = hashlib.sha256(image.read_bytes()).hexdigest()
            if (receipt.get('output_path') != str(image) or receipt.get('sha256') != digest or
                    receipt.get('renderer') != renderer or
                    receipt.get('prompt') != request['prompt'] or receipt.get('seed') != request['seed'] or
                    receipt.get('protected_coverage') != dict.fromkeys(request['protected'], True)):
                raise RuntimeError('sheet renderer receipt does not match request')
            atomic_write(Path(metadata['receipt_path']), json.dumps(receipt, indent=2))
            manifest_data = replace(record, image_content_digest=digest).to_dict()
            manifest_data.update({
                'presentation_status': metadata['presentation_status'],
                'provisional': metadata['provisional'],
                'creative_completion': metadata['creative_completion'],
            })
            atomic_write(Path(metadata['manifest_path']), json.dumps(manifest_data, indent=2, sort_keys=True))
            result['sheets'].append({**metadata, 'sha256': digest, 'reused': False})
    return result
