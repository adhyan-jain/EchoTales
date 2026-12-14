"""Conservative, auditable preservation of narration at risk of being lost."""
from __future__ import annotations

import re

from echotales.pipeline.storyboard.schema import Letter, LetterKind
from echotales.pipeline.storyboard.validators import panel_duration

# Small synonym sets deliberately err toward retaining source text when a
# paraphrase cannot be recognized. They are cues, not semantic verification.
_EVENTS = {
    'find': r'\b(?:found|finds?|finding|discover(?:ed|s|ing)?)\b',
    'open': r'\b(?:opened|opens?|opening|blossomed|blossoms?|bloomed|blooms?)\b',
    'close': r'\b(?:closed|closes?|closing|shut)\b',
    'break': r'\b(?:broke|broken|breaks?|breaking|shattered|shatters?)\b',
    'take': r'\b(?:took|takes?|taking|picked up|picks up)\b',
    'give': r'\b(?:gave|gives?|giving|handed|hands?)\b',
    'fall': r'\b(?:fell|falls?|falling|dropped|drops?)\b',
    'die': r'\b(?:died|dies|dying|killed|kills?)\b',
    'change': r'\b(?:became|becomes?|turned into|transformed)\b',
}
_EVENT_PATTERNS = {key: re.compile(pattern, re.I) for key, pattern in _EVENTS.items()}
_NUMBER = re.compile(r'\b(?:\d+(?:\.\d+)?|zero|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)\b', re.I)
_CAUSE = re.compile(r'\b(?:because|therefore|consequently|as a result|so that)\b', re.I)
_WORD = re.compile(r"[a-z]+", re.I)
_STOP = set(['a', 'an', 'the', 'as', 'at', 'by', 'in', 'on', 'of', 'to', 'from', 'her', 'his', 'their', 'its', 'she', 'he', 'they', 'it', 'was', 'were', 'is', 'are', 'and', 'or', 'with', 'into', 'for', 'then', 'that', 'this', 'while', 'when', 'after', 'before', 'because', 'so', 'result', 'therefore', 'consequently'])


def _tokens(text):
    return {word.lower().rstrip('s') for word in _WORD.findall(text) if len(word) > 2 and word.lower() not in _STOP}


def _risks(source, visible):
    """Identify recognizable cues lacking supporting words; not a factual verdict."""
    risks = []
    for label, pattern in _EVENT_PATTERNS.items():
        for match in pattern.finditer(source):
            # Compare the immediate clause, avoiding another event's nouns.
            start = max(source.rfind(',', 0, match.start()), source.rfind('.', 0, match.start())) + 1
            ends = [i for i in (source.find(',', match.end()), source.find('.', match.end())) if i >= 0]
            clause = source[start:min(ends) if ends else len(source)]
            anchors = _tokens(pattern.sub(' ', clause))
            hits = list(pattern.finditer(visible))
            if not any(not anchors or anchors & _tokens(visible[max(0, hit.start()-100):hit.end()+100]) for hit in hits):
                risks.append('action:' + label)
    source_numbers = {m.group().lower() for m in _NUMBER.finditer(source)}
    visible_numbers = {m.group().lower() for m in _NUMBER.finditer(visible)}
    if source_numbers - visible_numbers:
        risks.append('number')
    if _CAUSE.search(source) and not _CAUSE.search(visible):
        risks.append('causal_relation')
    return list(dict.fromkeys(risks))


def preserve_at_risk_narration(board, inp):
    """Return receipts for heuristic risks; retain exact text where safe to do so."""
    receipts = []
    order = {line.span_id: i for i, line in enumerate(inp.lines) if line.span_id}
    for line in inp.lines:
        if line.kind != 'narration' or not line.span_id or not line.text.strip():
            continue
        linked = [panel for panel in board.panels if line.block in panel.source_blocks and not panel.invented]
        if not linked:
            continue
        if any(letter.source_span_id == line.span_id for panel in board.panels for letter in panel.letters):
            continue
        visible = ' '.join([panel.visual + ' ' + ' '.join(letter.text for letter in panel.letters) for panel in linked])
        risks = _risks(line.text, visible)
        if not risks:
            continue
        receipt = {'source_span_id': line.span_id, 'source_block': line.block,
                   'risk_cues': risks, 'status': 'unresolved_withheld'}
        # Do not expose text from a deliberately concealed beat.
        if not any(panel.withheld for panel in linked):
            panel = linked[0]
            panel.letters.append(Letter(kind=LetterKind.NARRATION, text=line.text, source_span_id=line.span_id))
            panel.letters.sort(key=lambda letter: order.get(letter.source_span_id, len(order)))
            panel.duration_s = panel_duration(panel)
            receipt.update(status='preserved', panel_id=panel.panel_id)
        receipts.append(receipt)
    return receipts
