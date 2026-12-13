"""Prefix-causal checks for unexplained changes in extracted attributes."""

from collections import defaultdict
from itertools import pairwise

from echotales.core.enums import AttributeCertainty, ObservationKind, TargetKind, TruthStatus
from echotales.core.state import _visible_to_observer
from echotales.core.store import Store

_KEYS = {
    'age': 'age_band', 'apparent_age': 'age_band', 'age_band': 'age_band',
    'attire': 'outfit', 'typical_attire': 'outfit', 'clothing': 'outfit', 'outfit': 'outfit',
    'hair': 'hair_color', 'hair_colour': 'hair_color', 'hair_color': 'hair_color',
    'hair_style': 'hair_style', 'location': 'location', 'alive': 'alive_dead',
    'alive_dead': 'alive_dead', 'status': 'alive_dead', 'life_status': 'alive_dead',
}
_TRANSITIONS = {'epoch', 'epoch_boundary', 'transition', 'rebirth', 'reincarnation'}


def audit_continuity(store: Store, novel_id: str, through_chapter: int | None = None) -> list[dict]:
    """Compare successive reader-visible assertions, retaining their original row IDs."""
    groups = defaultdict(list)
    targets = store.conn.execute(
        'SELECT DISTINCT target_kind, target_id FROM attribute WHERE novel_id=?', (novel_id,)
    ).fetchall()
    events = store.list_ledger_observations(novel_id, kind=ObservationKind.EVENT, include_superseded=True)
    result = []
    for row in targets:
        kind, entity = TargetKind(row['target_kind']), row['target_id']
        # get_attributes is target-scoped, so filter IDs to this novel as well.
        ids = {r[0] for r in store.conn.execute(
            'SELECT id FROM attribute WHERE novel_id=? AND target_kind=? AND target_id=?',
            (novel_id, kind.value, entity),
        )}
        facts = [f for f in store.get_attributes(kind, entity) if f.source_row_id in ids]
        explanations = []
        for event in events:
            if any(target == entity for _, target in store.resolved_arguments(event.id)):
                explanations.append((event.discourse_pos, event.predicate.lower()))
        aliases = sorted(store.get_aliases_for(kind, entity), key=lambda a: a.learned_at_pos.as_sortable())
        for previous, current in pairwise(aliases):
            if previous.alias != current.alias:
                explanations.append((current.learned_at_pos, 'designation'))
        for fact in facts:
            if fact.key.lower() in _TRANSITIONS:
                explanations.append((fact.learned_at_pos, 'transition'))
            key = _KEYS.get(fact.key.lower())
            if (not key or not fact.value.strip() or fact.truth_status is TruthStatus.CLAIMED
                    or fact.attribute_certainty in (AttributeCertainty.UNKNOWN, AttributeCertainty.DESIGNED)
                    or not _visible_to_observer(fact, 'READER', fact.learned_at_pos)
                    or (through_chapter is not None and fact.learned_at_pos.chapter > through_chapter)):
                continue
            if key == 'alive_dead' and fact.value.strip().lower() not in {'alive', 'dead'}:
                continue
            groups[(entity, kind.value, fact.timeline_id, key)].append(fact)
        for (target, target_kind, timeline, key), items in list(groups.items()):
            if target != entity or target_kind != kind.value:
                continue
            items.sort(key=lambda f: (f.learned_at_pos.as_sortable(), f.source_row_id or 0))
            for old, new in pairwise(items):
                start, end = old.learned_at_pos, new.learned_at_pos
                if old.value.strip().casefold() == new.value.strip().casefold():
                    continue
                if old.retracted_at is not None and start < old.retracted_at <= end:
                    continue
                if any(start < pos <= end for pos, _ in explanations):
                    continue
                result.append({
                    'entity': entity, 'attribute': key, 'timeline': timeline,
                    'old_value': old.value, 'new_value': new.value,
                    'old_fact_id': old.source_row_id, 'new_fact_id': new.source_row_id,
                    'old_time': start.model_dump(), 'time': end.model_dump(),
                    'severity': 'hard' if key in {'alive_dead', 'location'} else 'soft',
                    'reason': 'No recorded event, designation change, transition, or retraction in the window.',
                })
    return sorted(result, key=lambda x: (x['time']['chapter'], x['time']['offset'], x['entity'], x['attribute'], x['new_fact_id']))
