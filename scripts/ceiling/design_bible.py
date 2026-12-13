"""Build prefix-causal character sheets from a read-only graph."""

import argparse
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from echotales.core.design_brief import (
    build_design_brief,
    check_design_against_brief,
    distinctness_report,
    render_llm_request,
)
from echotales.core.enums import TargetKind
from echotales.core.store import Store
from echotales.pipeline.config import LLMMode, ModelBackend, get_settings
from echotales.pipeline.llm.base import LLMError
from echotales.pipeline.llm.client import ModelClient
from echotales.pipeline.llm.tasks import Task
from pydantic import ConfigDict, create_model


def build(db, novel, through, top, genre_lead=None, fill=False):
    # Store.__init__ migrates; reuse its readers on an explicitly read-only connection.
    conn = sqlite3.connect(Path(db).resolve().as_uri() + '?mode=ro', uri=True)
    conn.row_factory = sqlite3.Row
    store = Store.__new__(Store)
    store.conn = conn
    try:
        rows = conn.execute(
            "SELECT id, canonical_label FROM self_entity WHERE novel_id=? AND kind='SELF' "
            "AND first_chapter<=?", (novel, through)
        ).fetchall()
        # mention_counts_by_chapter is the store's prefix-safe ranking helper.
        ranked = []
        for row in rows:
            counts = store.mention_counts_by_chapter(novel, row['id'])
            count = sum(n for chapter, n in counts.items() if chapter <= through)
            if count:
                ranked.append((count, row['id'], row['canonical_label']))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        records, all_briefs = [], []
        client = None
        if fill:
            settings = get_settings()
            # The legacy stub mode is independent of ModelClient's provider setting.
            if settings.llm_mode == LLMMode.STUB:
                settings = settings.model_copy(update={'llm_provider': 'stub',
                                                       'model_backend': ModelBackend.STUB})
            client = ModelClient(settings=settings)
        for _, character_id, name in ranked[:top]:
            bindings = store.get_self_persona_bindings(self_id=character_id)
            personas = {b.persona_id for b in bindings if b.learned_at_pos.chapter <= through}
            # Some graphs use the self id directly as their persona id.
            personas.add(character_id)
            epochs = []
            for persona in sorted(personas):
                ids = {r[0] for r in conn.execute(
                    'SELECT id FROM attribute WHERE novel_id=? AND target_id=?', (novel, persona)
                )}
                facts = [f for f in store.get_attributes(TargetKind.PERSONA, persona)
                         if f.source_row_id in ids]
                if not facts and persona == character_id and len(personas) > 1:
                    continue
                # Attribute interval starts are the temporal labels in this schema.
                positions = sorted({f.interval.from_lb for f in facts
                                    if 0 < f.interval.from_lb <= through
                                    and f.learned_at_pos.chapter <= f.interval.from_lb})
                if not positions:
                    positions = [through]
                for position in positions:
                    brief = build_design_brief(facts, persona, position)
                    brief.character_id = character_id
                    status, contradictions = 'ok', []
                    if fill and brief.gaps:
                        schema = create_model('DesignGaps', __config__=ConfigDict(extra='forbid'),
                                              **{slot: (str, ...) for slot in brief.gaps})
                        # Prior choices counter the measured collapse to one generic design.
                        prior = [b for b in all_briefs if b.character_id != character_id]
                        avoid = [{'character_id': b.character_id, **{
                            slot: b.design.get(slot, b.traits[slot].value if slot in b.traits else None)
                            for slot in ('palette', 'silhouette', 'signature_item')}} for b in prior]
                        prompt = render_llm_request(brief, genre_lead, avoid)
                        try:
                            for attempt in range(2):
                                response = client.complete(Task.PANEL_DIRECTION, prompt, schema)
                                brief.design = response.value.model_dump()
                                contradictions = check_design_against_brief(brief, brief.design)
                                if not contradictions:
                                    break
                                if attempt == 0:
                                    prompt += '\nCorrect these contradictions: ' + '; '.join(contradictions)
                            if contradictions:
                                status = 'contradiction'
                            conflicts = distinctness_report([*prior, brief])
                            slots = sorted({slot for entry in conflicts
                                            if character_id in entry['pair']
                                            for slot in entry['slots']})
                            if slots:
                                retry_prompt = prompt + '\nChange these conflicting slots: ' + ', '.join(slots)
                                response = client.complete(Task.PANEL_DIRECTION, retry_prompt, schema)
                                brief.design = response.value.model_dump()
                                contradictions = check_design_against_brief(brief, brief.design)
                                status = 'contradiction' if contradictions else 'ok'
                        except LLMError:
                            status = 'llm_failed'
                    epochs.append({'persona_id': persona, 'label': str(position), 'position': position,
                                   'attested_traits': {k: asdict(v) for k, v in brief.traits.items()},
                                   'gaps': brief.gaps, 'filled_slots': brief.design,
                                   'status': status, 'contradictions': contradictions})
                    all_briefs.append(brief)
            statuses = {e['status'] for e in epochs}
            status = 'llm_failed' if 'llm_failed' in statuses else (
                'contradiction' if 'contradiction' in statuses else 'ok')
            records.append({'id': character_id, 'display_name': name, 'epochs': epochs,
                            'status': status, 'conflicts': []})
        conflicts = distinctness_report(all_briefs)
        for record in records:
            record['conflict_report'] = [entry for entry in conflicts if record['id'] in entry['pair']]
            record['conflicts'] = sorted({other for entry in record['conflict_report']
                                          for other in entry['pair'] if other != record['id']})
        return records
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', required=True)
    parser.add_argument('--novel', required=True)
    parser.add_argument('--through-chapter', type=int, required=True)
    parser.add_argument('--top', type=int, required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--genre-lead-json')
    parser.add_argument('--fill', action='store_true')
    args = parser.parse_args(argv)
    if args.top < 1 or args.through_chapter < 1:
        parser.error('--top and --through-chapter must be positive')
    lead = json.loads(Path(args.genre_lead_json).read_text())['genre_lead'] if args.genre_lead_json else None
    result = build(args.db, args.novel, args.through_chapter, args.top, lead, args.fill)
    Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
