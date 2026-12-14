"""Shared source-link contract for generated and cached storyboards."""
from __future__ import annotations

import re
from itertools import pairwise

from echotales.pipeline.storyboard.schema import LetterKind
from echotales.pipeline.storyboard.validators import SPEECH_KINDS, is_exact_source_block_narration

_GENERATED = {LetterKind.SFX, LetterKind.TIME_PLACE, LetterKind.NAME_CARD}
_SOURCE_KINDS = {
    'speech': SPEECH_KINDS | {LetterKind.POEM, LetterKind.SCREEN},
    'thought': {LetterKind.THOUGHT, LetterKind.MEMORY, LetterKind.POEM, LetterKind.SCREEN},
    'narration': {LetterKind.NARRATION, LetterKind.MEMORY, LetterKind.POEM, LetterKind.SCREEN,
                  LetterKind.TIME_PLACE, LetterKind.NAME_CARD},
}


def source_link_failures(board, inp):
    """Return source-integrity failures without treating prose inference as evidence."""
    failures = []
    if not board.panels or not any(panel.source_blocks for panel in board.panels):
        failures.append('no source-linked panels')
    covered_blocks = {block for panel in board.panels for block in panel.source_blocks}
    if covered_blocks - set(inp.blocks):
        failures.append('invalid source blocks')
    if set(inp.blocks) - covered_blocks:
        failures.append('missing source block coverage')
    source = {line.span_id: line for line in inp.lines if line.span_id}
    protected_seen = set()
    linked = set()
    for panel in board.panels:
        if not panel.source_blocks and not panel.invented and not (
            panel.letters and all(letter.kind in _GENERATED and not letter.source_span_id for letter in panel.letters)
        ):
            failures.append('non-invented panels lack source blocks')
        for letter in panel.letters:
            if not letter.source_span_id:
                if is_exact_source_block_narration(panel, letter, inp):
                    continue
                if letter.kind not in _GENERATED:
                    failures.append('speech or thought lacks source ID' if letter.kind in SPEECH_KINDS | {LetterKind.THOUGHT} else 'unlinked prose')
                elif (letter.speaker_id or not letter.text.strip()
                      or (letter.kind is LetterKind.SFX and (len(letter.text.split()) > 3 or not re.fullmatch(r"[A-Za-z!?'\- ]{1,24}", letter.text)))
                      or (letter.kind is not LetterKind.SFX and len(letter.text.split()) > 6)):
                    failures.append('invalid generated SFX or card')
                continue
            line = source.get(letter.source_span_id)
            if line is None or line.text != letter.text or line.block not in panel.source_blocks:
                failures.append('invalid source letter linkage')
                continue
            if letter.kind not in _SOURCE_KINDS.get(line.kind, set()):
                failures.append('source letter kind mismatch')
                continue
            expected_speaker = line.speaker_id if line.kind in ('speech', 'thought') else None
            if letter.speaker_id != expected_speaker:
                failures.append('source speaker mismatch')
                continue
            if line.kind in ('speech', 'thought'):
                if panel.invented:
                    failures.append('invented panel carries protected dialogue')
                if line.span_id in protected_seen:
                    failures.append('duplicate protected source line')
                protected_seen.add(line.span_id)
            linked.add(line.span_id)
    missing = [line.id for line in inp.lines if line.kind in ('speech', 'thought') and (not line.span_id or line.span_id not in linked)]
    if missing:
        failures.append('missing speech or thought IDs: ' + ', '.join(missing))
    return failures


def repair_source_letters(board, inp):
    """Repair authoritative speaker IDs and restore lines only at unambiguous positions."""
    from echotales.pipeline.storyboard.schema import Letter, LetterKind
    from echotales.pipeline.storyboard.validators import panel_duration

    source = {line.span_id: line for line in inp.lines if line.span_id}
    order = {line.span_id: i for i, line in enumerate(inp.lines) if line.span_id}
    receipts = []
    for panel in board.panels:
        for letter in panel.letters:
            line = source.get(letter.source_span_id)
            if line and line.text == letter.text and line.block in panel.source_blocks:
                expected_kind = {
                    "speech": LetterKind.SPEECH,
                    "thought": LetterKind.THOUGHT,
                    "narration": LetterKind.NARRATION,
                }.get(line.kind)
                if expected_kind is None:
                    continue
                if letter.kind not in _SOURCE_KINDS.get(line.kind, set()):
                    letter.kind = expected_kind
                    receipts.append({'action': 'kind', 'panel_id': panel.panel_id,
                                     'source_span_id': line.span_id})
                expected = line.speaker_id if line.kind in ('speech', 'thought') else None
                if letter.speaker_id != expected:
                    letter.speaker_id = expected
                    receipts.append({'action': 'speaker', 'panel_id': panel.panel_id,
                                     'source_span_id': line.span_id})

    linked = {letter.source_span_id for panel in board.panels for letter in panel.letters
              if letter.source_span_id}
    for line in inp.lines:
        if line.kind not in ('speech', 'thought') or not line.span_id or line.span_id in linked:
            continue
        scenes = [scene for scene in inp.scenes if scene.block_from <= line.block <= scene.block_to]
        candidates = [panel for panel in board.panels if line.block in panel.source_blocks]
        if len(scenes) != 1 or len(candidates) != 1:
            continue
        panel = candidates[0]
        segments = [segment for segment in board.segments if segment.segment_id == panel.segment_id]
        if (panel.invented or panel.withheld or panel.source_blocks != [line.block]
                or len(segments) != 1 or panel.layer != scenes[0].layer
                or segments[0].layer != scenes[0].layer
                or not segments[0].block_from <= line.block <= segments[0].block_to):
            continue
        # Existing source-linked lettering must already follow source order; inserting a
        # line must not move dialogue across another panel or an ambiguous anchor.
        existing = [(i, order[letter.source_span_id]) for i, p in enumerate(board.panels)
                    for letter in p.letters if letter.source_span_id in order]
        if any(a[1] > b[1] for a, b in pairwise(existing)):
            continue
        pos = board.panels.index(panel)
        target = order[line.span_id]
        if any((i < pos and rank > target) or (i > pos and rank < target)
               for i, rank in existing):
            continue
        insert_at = next((i for i, letter in enumerate(panel.letters)
                          if letter.source_span_id in order and order[letter.source_span_id] > target),
                         len(panel.letters))
        panel.letters.insert(insert_at, Letter(kind=LetterKind.SPEECH if line.kind == 'speech' else LetterKind.THOUGHT,
                                              text=line.text, speaker_id=line.speaker_id,
                                              source_span_id=line.span_id))
        panel.duration_s = panel_duration(panel)
        linked.add(line.span_id)
        receipts.append({'action': 'restore', 'panel_id': panel.panel_id,
                         'source_span_id': line.span_id})
    return receipts


def repair_missing_panel_anchors(board, inp):
    """Restore a missing panel block anchor only from exact, unique source-letter links."""
    from echotales.pipeline.storyboard.schema import LetterKind

    source: dict[str, list] = {}
    for line in inp.lines:
        if line.span_id:
            source.setdefault(line.span_id, []).append(line)
    generated = {LetterKind.SFX, LetterKind.TIME_PLACE, LetterKind.NAME_CARD}
    receipts = []
    for panel in board.panels:
        if panel.source_blocks or panel.invented or not panel.letters:
            continue
        refs = [letter.source_span_id for letter in panel.letters if letter.source_span_id]
        if not refs or len(refs) != len(set(refs)):
            continue
        lines = []
        safe = True
        for letter in panel.letters:
            if not letter.source_span_id:
                if letter.kind not in generated:
                    safe = False
                    break
                continue
            matches = source.get(letter.source_span_id, [])
            if len(matches) != 1:
                safe = False
                break
            line = matches[0]
            if letter.text != line.text or line.kind not in _SOURCE_KINDS:
                safe = False
                break
            lines.append(line)
        if not safe or not lines:
            continue
        blocks = sorted({line.block for line in lines})
        segments = [segment for segment in board.segments if segment.segment_id == panel.segment_id]
        if len(segments) != 1 or segments[0].layer != panel.layer or any(
            not segments[0].block_from <= block <= segments[0].block_to for block in blocks
        ):
            continue
        if any(
            len(scenes := [scene for scene in inp.scenes if scene.block_from <= block <= scene.block_to]) != 1
            or scenes[0].layer != panel.layer for block in blocks
        ):
            continue
        panel.source_blocks = blocks
        receipts.append({"action": "restore_panel_anchor", "panel_id": panel.panel_id,
                         "source_blocks": blocks, "source_span_ids": refs})
    return receipts



def repair_missing_narration_blocks(board, inp, diagnostics=None):
    """Restore fully parsed narration only where its source position is certain."""
    from echotales.pipeline.storyboard.schema import Letter, Panel, Purpose, Shape
    from echotales.pipeline.storyboard.validators import panel_duration

    covered = {block for panel in board.panels for block in panel.source_blocks}
    missing = [block for block in inp.blocks if block not in covered]
    # Diagnostics contain only indices, enum labels, counts, and booleans.
    # Limit every collection so failure reporting remains bounded.
    limit = 20
    anchors = [block for panel in board.panels for block in panel.source_blocks]
    inversions = [i for i, (left, right) in enumerate(pairwise(anchors)) if left > right]
    unanchored = [(i, panel.purpose.value) for i, panel in enumerate(board.panels)
                  if not panel.source_blocks]
    mismatches = [i for i, panel in enumerate(board.panels)
                  if len([segment for segment in board.segments
                          if segment.segment_id == panel.segment_id
                          and all(segment.block_from <= block <= segment.block_to
                                  for block in panel.source_blocks)]) != 1]
    first_anchored = next((i for i, p in enumerate(board.panels) if p.source_blocks), len(board.panels))
    ambiguous = [i for i, panel in enumerate(board.panels) if not panel.source_blocks
                 and not (panel.purpose is Purpose.COLD_OPEN and i < first_anchored)
                 and panel.purpose is not Purpose.TRANSITION and not panel.cut_signal]
    board_reasons = []
    if not anchors:
        board_reasons.append('no_anchors')
    if any(block not in inp.blocks for block in anchors):
        board_reasons.append('invalid_anchor_order')
    if list(inp.blocks) != sorted(inp.blocks) or [line.block for line in inp.lines] != sorted(line.block for line in inp.lines):
        board_reasons.append('invalid_source_order')
    if mismatches:
        board_reasons.append('segment_mismatch')
    if ambiguous:
        board_reasons.append('ambiguous_unanchored')
    if diagnostics is not None:
        diagnostics.update({'board_reasons': board_reasons, 'unanchored': unanchored[:limit],
                            'unanchored_count': len(unanchored), 'anchor_order': anchors[:limit],
                            'anchor_count': len(anchors), 'anchor_inversion_positions': inversions[:limit],
                            'anchor_inversion_count': len(inversions), 'missing_blocks': missing[:limit],
                            'segment_mismatch_indices': mismatches[:limit],
                            'segment_mismatch_count': len(mismatches), 'blocks': [],
                            'missing_count': len(missing)})
    if board_reasons:
        return []
    receipts = []
    narration_types = {'NARRATION_ACTION', 'NARRATION_DESCRIPTION', 'NARRATION_EXPOSITION'}
    for block in missing:
        lines = [line for line in inp.lines if line.block == block]
        scenes = [scene for scene in inp.scenes if scene.block_from <= block <= scene.block_to]
        segments = [segment for segment in board.segments if segment.block_from <= block <= segment.block_to]
        remaining = inp.blocks[block]
        exact_coverage = bool(lines)
        for line in lines:
            stripped = remaining.lstrip()
            if not stripped.startswith(line.text) or not line.text:
                exact_coverage = False
                break
            remaining = stripped[len(line.text):]
        exact_coverage = exact_coverage and not remaining.strip()
        straddles = any(min(panel.source_blocks) < block < max(panel.source_blocks)
                        for panel in board.panels if panel.source_blocks)
        reasons = []
        if (not lines or len(scenes) != 1 or len(segments) != 1
                or (len(scenes) == 1 and len(segments) == 1 and segments[0].layer != scenes[0].layer)
                or any(line.kind != 'narration' or line.source_type not in narration_types
                       or not line.span_id or not line.text.strip() for line in lines)
                or len({line.span_id for line in lines}) != len(lines)
                or any(sum(other.span_id == line.span_id for other in inp.lines) != 1 for line in lines)
                or any(letter.source_span_id in {line.span_id for line in lines}
                       for panel in board.panels for letter in panel.letters)):
            reasons.append('source_ineligible')
        if not exact_coverage:
            reasons.append('inexact_coverage')
        if straddles and len(scenes) == 1 and len(segments) == 1:
            # A text-only panel cannot be placed inside an existing panel's
            # span without guessing reading order. A narrower safe repair is
            # possible when exactly one ordinary panel has exact, ordered
            # source-letter anchors on both sides of this complete narration
            # block. Insert the source text at that verified point and expand
            # its coverage; otherwise retain the fail-closed behavior.
            line_by_span = {line.span_id: line for line in inp.lines if line.span_id}
            candidates = []
            spanning_panels = [panel for panel in board.panels if panel.source_blocks
                               and min(panel.source_blocks) < block < max(panel.source_blocks)]
            for panel_position, panel in enumerate(board.panels):
                if (not panel.source_blocks or not min(panel.source_blocks) < block < max(panel.source_blocks)
                        or panel.invented or panel.withheld):
                    continue
                prior_anchors = [anchor for earlier in board.panels[:panel_position]
                                 for anchor in earlier.source_blocks]
                later_anchors = [anchor for later in board.panels[panel_position + 1:]
                                 for anchor in later.source_blocks]
                if (any(anchor >= block for anchor in prior_anchors)
                        or any(anchor <= block for anchor in later_anchors)):
                    continue
                segment_matches = [segment for segment in board.segments
                                   if segment.segment_id == panel.segment_id]
                if (len(segment_matches) != 1 or segment_matches[0].layer != panel.layer
                        or segment_matches[0].layer != scenes[0].layer
                        or not segment_matches[0].block_from <= block <= segment_matches[0].block_to):
                    continue
                cited = []
                safe = True
                for index, letter in enumerate(panel.letters):
                    if not letter.source_span_id:
                        safe = False
                        break
                    source_line = line_by_span.get(letter.source_span_id)
                    if (source_line is None or source_line.block not in panel.source_blocks
                            or source_line.text != letter.text
                            or letter.kind not in _SOURCE_KINDS.get(source_line.kind, set())
                            or letter.speaker_id != (source_line.speaker_id
                                                     if source_line.kind in ('speech', 'thought') else None)):
                        safe = False
                        break
                    cited.append((index, source_line.block))
                if (not safe or len({letter.source_span_id for letter in panel.letters}) != len(panel.letters)
                        or not any(source_block < block for _, source_block in cited) \
                        or not any(source_block > block for _, source_block in cited)):
                    continue
                if any(left_block > right_block for (_, left_block), (_, right_block) in pairwise(cited)):
                    continue
                insert_at = next(index for index, source_block in cited if source_block > block)
                candidates.append((panel, insert_at))
            if (len(spanning_panels) == 1 and len(candidates) == 1
                    and spanning_panels[0] is candidates[0][0]
                    and not any(reason in reasons for reason in
                                ('source_ineligible', 'inexact_coverage'))):
                panel, insert_at = candidates[0]
                restored = [Letter(kind=LetterKind.NARRATION, text=line.text,
                                   source_span_id=line.span_id) for line in lines]
                panel.letters[insert_at:insert_at] = restored
                panel.source_blocks = sorted(set(panel.source_blocks) | {block})
                receipts.append({'action': 'restore_narration_in_spanning_panel',
                                 'panel_id': panel.panel_id, 'source_block': block,
                                 'source_span_ids': [line.span_id for line in lines]})
                if diagnostics is not None and len(diagnostics['blocks']) < limit:
                    diagnostics['blocks'].append({'block': block, 'line_count': len(lines),
                        'line_types': [('narration', line.source_type) for line in lines],
                        'scene_count': len(scenes), 'segment_count': len(segments),
                        'exact_coverage': exact_coverage, 'straddle': True,
                        'restored_inside_panel': True, 'reasons': []})
                continue
            reasons.append('straddle')
        if len(segments) == 1 and not any(p.segment_id == segments[0].segment_id for p in board.panels):
            reasons.append('no_related_panel')
        # Find an insertion interval compatible with every anchor and every
        # unanchored panel whose position is established by its segment.
        lower, upper = 0, len(board.panels)
        for i, existing in enumerate(board.panels):
            if existing.source_blocks:
                if max(existing.source_blocks) < block:
                    lower = max(lower, i + 1)
                elif min(existing.source_blocks) > block:
                    upper = min(upper, i)
            elif existing.purpose is Purpose.COLD_OPEN and i < first_anchored:
                lower = max(lower, i + 1)
            else:
                context = next(seg for seg in board.segments if seg.segment_id == existing.segment_id)
                if context.block_to < block:
                    lower = max(lower, i + 1)
                elif context.block_from > block:
                    upper = min(upper, i)
                else:
                    reasons.append('ambiguous_transition')
        if lower > upper:
            reasons.append('inconsistent_position')
        if any(panel.panel_id == f'source-narration-{block}' for panel in board.panels):
            reasons.append('duplicate_panel_id')
        if diagnostics is not None and len(diagnostics['blocks']) < limit:
            diagnostics['blocks'].append({'block': block, 'line_count': len(lines),
                'line_types': sorted({(line.kind if line.kind in {'narration', 'speech', 'thought'} else 'other',
                                      line.source_type if line.source_type in narration_types else 'other')
                                     for line in lines})[:limit],
                'scene_count': len(scenes), 'segment_count': len(segments),
                'exact_coverage': exact_coverage, 'straddle': straddles, 'reasons': reasons})
        if reasons:
            continue
        segment = segments[0]
        pos = upper
        panel_id = f'source-narration-{block}'
        panel = Panel(panel_id=panel_id, segment_id=segment.segment_id, layer=segment.layer,
                      purpose=Purpose.BEAT, shape=Shape.TEXT_ONLY, source_blocks=[block],
                      letters=[Letter(kind=LetterKind.NARRATION, text=line.text,
                                      source_span_id=line.span_id) for line in lines])
        panel.duration_s = panel_duration(panel)
        board.panels.insert(pos, panel)
        receipts.append({'action': 'restore_narration_block', 'panel_id': panel_id,
                         'source_block': block, 'source_span_ids': [line.span_id for line in lines]})
    return receipts

def source_failure_summary(failures):
    """Bound diagnostics without including source text or an unbounded list of IDs."""
    from collections import Counter

    missing_prefix = 'missing speech or thought IDs: '
    counts = Counter(failure for failure in failures if not failure.startswith(missing_prefix))
    parts = [f'{name} ({count})' for name, count in counts.items()]
    for failure in failures:
        if failure.startswith(missing_prefix):
            ids = failure[len(missing_prefix):].split(', ')
            sample = ', '.join(ids[:5])
            parts.append(f'missing speech or thought IDs ({len(ids)}; first: {sample})')
    return '; '.join(parts)
