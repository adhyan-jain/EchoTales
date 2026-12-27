"""Validate reviewed scene constraints before spending on chapter renders."""
import json
from pathlib import Path


def check(board, contract):
    errors = []
    panels = board['panels']
    scenes = contract['scenes']
    end = contract['story_end']
    covered = {i for p in panels for i in p['source_blocks']}
    story_blocks = set(contract.get('story_blocks', range(contract.get('story_start', 0), end + 1)))
    missing = sorted(story_blocks - covered)
    if missing:
        errors.append(dict(kind='missing_blocks', blocks=missing))
    for p in panels:
        blocks = p['source_blocks']
        if not blocks:
            continue
        matches = [s for s in scenes if all(s['start'] <= b <= s['end'] for b in blocks)]
        if not matches:
            errors.append(dict(kind='cross_scene_panel', panel=p['panel_id'], blocks=blocks))
        for beat in contract.get('withheld', []):
            if beat in blocks and (not p.get('withheld') or len(blocks) != 1):
                errors.append(dict(kind='early_identity_reveal', panel=p['panel_id'], block=beat))
        if p.get('withheld') and any(not member.get('invented') for member in p.get('cast', [])):
            errors.append(dict(kind='concealed_identity_cast', panel=p['panel_id']))
        if matches:
            forbidden = matches[0].get('absent_names', [])
            names = {c.get('name') for c in p.get('cast', [])}
            for name in forbidden:
                if name in names and not (p.get('purpose') == 'referenced_inset' and p.get('layer') == 'imagined'):
                    errors.append(dict(kind='referenced_person_present', panel=p['panel_id'], name=name))
    expected = contract.get('source_lines', {})
    seen = set()
    for panel in panels:
        for letter in panel.get('letters', []):
            span = letter.get('source_span_id')
            if span not in expected:
                continue
            line = expected[span]
            if span in seen:
                errors.append(dict(kind='duplicate_source_line', span=span))
            seen.add(span)
            if letter.get('speaker_id') != line['speaker_id']:
                errors.append(dict(kind='wrong_speaker', panel=panel['panel_id'], span=span))
            if line['kind'] == 'thought' and letter.get('kind') != 'thought':
                errors.append(dict(kind='thought_spoken_aloud', panel=panel['panel_id'], span=span))
    for span in sorted(set(expected) - seen):
        errors.append(dict(kind='missing_source_line', span=span))
    return dict(status='failed' if errors else 'passed', errors=errors,
                limitation='Checks reviewed source constraints, not visual identity or artistic quality.')



def enforce_story_contract(board, data_root):
    path = Path(data_root) / 'story_contracts' / board.novel_id / f'ch{board.chapter:g}.json'
    if not path.exists():
        return None
    contract = json.loads(path.read_text())
    if contract.get('novel_id') != board.novel_id or contract.get('chapter') != board.chapter:
        raise ValueError('Story contract identity mismatch')
    report = check(board.model_dump(mode='json'), contract)
    if report['status'] != 'passed':
        raise ValueError('Reviewed story constraints failed: ' + json.dumps(report['errors']))
    return report


def apply_input_contract(inp, db_path):
    """Apply a text-pinned editorial contract to planning inputs, leaving the DB intact."""
    import hashlib

    from echotales.pipeline.storyboard.inputs import RosterEntry, Scene
    from echotales.pipeline.storyboard.schema import Layer

    path = Path(db_path).parent / 'story_contracts' / inp.novel_id / f'ch{inp.chapter:g}.json'
    if not path.exists():
        return
    contract = json.loads(path.read_text())
    digest = hashlib.sha256(json.dumps(sorted(inp.blocks.items()), ensure_ascii=False).encode()).hexdigest()
    if (contract.get('novel_id') != inp.novel_id or contract.get('chapter') != inp.chapter
            or contract.get('source_sha256') != digest):
        raise ValueError('Reviewed planning contract does not match chapter text')
    roles = {r.name: r.entity_id for r in inp.roster}
    for role in contract.get('anonymous_roles', []):
        if role in roles:
            raise ValueError('Anonymous role shadows a source character')
        roles[role] = f'{inp.novel_id}:anon:reviewed:{role.replace(" ", "_")}'
        inp.roster.append(RosterEntry(roles[role], role))
    speakers, quotes = contract.get('speakers', {}), contract.get('quote_speakers', {})
    for line in inp.lines:
        if line.kind not in ('speech', 'thought'):
            continue
        assignment = quotes.get(line.span_id or line.id, speakers.get(str(line.block)))
        if assignment:
            if assignment not in roles:
                raise ValueError(f'Unknown reviewed speaker {assignment}')
            line.speaker_id, line.speaker_name = roles[assignment], assignment
    scenes = []
    for spec in contract['scenes']:
        present = [roles[n] for n in spec['present_names']]
        referenced = [roles[n] for n in spec.get('absent_names', [])]
        scenes.append(Scene(spec['start'], spec['end'], layer=Layer(spec.get('layer', 'present')),
                            place=spec['set'], present_ids=present, referenced_ids=referenced,
                            cut_signal=spec.get('cut_signal', ''), from_graph=False))
    inp.withheld_blocks = tuple(contract.get("withheld", []))
    inp.scenes = scenes
    inp.presence_contract = True
    inp.reviewed_contract = hashlib.sha256(path.read_bytes()).hexdigest()


def repair_reviewed_concealment(board, inp):
    """Reapply explicit concealment after source narration recovery inserts panels."""
    if not inp.reviewed_contract:
        return
    from echotales.pipeline.storyboard.schema import Shot
    from echotales.pipeline.storyboard.validators import Report, WPanel, _detect_and_mark_withheld

    wrappers = [WPanel(panel) for panel in board.panels]
    _detect_and_mark_withheld(wrappers, board.segments, inp, Report())
    for block in inp.withheld_blocks or ():
        matches = [w for w in wrappers if w.panel.source_blocks == [block]]
        if not matches:
            continue
        target = matches[0].panel
        letters = {}
        for wrapper in matches:
            for letter in wrapper.panel.letters:
                letters[(letter.source_span_id, letter.text, letter.kind)] = letter
        target.letters = list(letters.values())
        target.withheld = True
        target.shot = Shot.EXTREME_CLOSE
        target.cast = []
        target.visual = f'Extreme close-up on an anonymous detail, identity concealed: {inp.blocks[block]}'
        for wrapper in matches[1:]:
            wrappers.remove(wrapper)
    board.panels = [w.panel for w in wrappers]
    for index, panel in enumerate(board.panels):
        panel.panel_id = f'{board.novel_id}:{board.chapter:g}:p{index:03d}'


def remove_unanchored_establishing(board, inp):
    """Discard decorative establishing shots with no source anchor or lettering.

    Reviewed runs recover omitted source narration separately. Assigning one of
    those blocks to an unanchored image would guess its meaning and position.
    """
    if not inp.reviewed_contract:
        return []
    from echotales.pipeline.storyboard.schema import Purpose

    removed = []
    kept = []
    for panel in board.panels:
        if panel.purpose == Purpose.ESTABLISHING and not panel.source_blocks and not panel.letters:
            removed.append(dict(panel_id=panel.panel_id, reason='unanchored_establishing', visual=panel.visual))
        else:
            kept.append(panel)
    board.panels = kept
    return removed
