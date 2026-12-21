"""Synthetic regression cases for source-scoped storyboard direction."""
import re
from types import SimpleNamespace

from echotales.pipeline.storyboard.critic import (
    CriticPatchOut,
    SceneCriticOut,
    deterministic_critic_pass,
    enforce_bubble_word_limit,
    run_storyboard_critic,
)
from echotales.pipeline.storyboard.director import _lookahead
from echotales.pipeline.storyboard.inputs import ChapterInput, Line
from echotales.pipeline.storyboard.prompts import SYSTEM, build_prompt, render_lines
from echotales.pipeline.storyboard.qa_audits import (
    apply_minor_cast_and_ledger,
    repair_missing_setup_facts,
)
from echotales.pipeline.storyboard.schema import (
    Layer,
    Letter,
    LetterKind,
    Panel,
    Purpose,
    Segment,
    Shape,
    Shot,
)
from echotales.pipeline.storyboard.source_validation import source_link_failures
from echotales.pipeline.storyboard.story_grounding import (
    NARRATION_TAG_BATCH_SIZE,
    LedgerProp,
    LNarrationTag,
    LNarrationTagList,
    LSceneStateLedger,
    StoryFact,
    classify_narration,
    extract_scene_ledger,
)
from echotales.pipeline.storyboard.validators import Report, WPanel


def test_critic_leaves_environment_injection_to_dispatch():
    inp = ChapterInput('synthetic', 1, {0: 'A gardener plants the seed in a clay pot.'}, [], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=0, layer=Layer.PRESENT)
    panel = WPanel(Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                         visual='A gardener plants a seed', source_blocks=[0]))
    ledger = LSceneStateLedger(props=[LedgerProp(name='clay pot', evidence_blocks=[0])])
    apply_minor_cast_and_ledger([panel], [seg], None, inp, {'s': ledger}, {}, inject_attire=False)
    assert panel.panel.visual == 'A gardener plants a seed'


def test_setup_repair_restores_full_source_in_cited_block():
    text = ' '.join(['The seed holds an ancient and vital memory'] * 8)
    inp = ChapterInput('synthetic', 1, {0: 'A pond.', 1: text}, [Line('s1', 1, 'narration', text, span_id='line1')], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)
    panels = [WPanel(Panel(panel_id='p0', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, visual='A pond', source_blocks=[0]))]
    fact = StoryFact(fact_id='f', source_blocks=[1], summary='A clay pot contains mysterious seeds', is_setup=True)
    assert repair_missing_setup_facts(panels, [seg], inp, [fact]) == 1
    repaired = panels[1].panel
    assert repaired.source_blocks == [1]
    assert repaired.letters[0].text == text and repaired.letters[0].source_span_id == 'line1'
    assert 'clay pot' not in repaired.visual


def test_setup_repair_uses_exact_block_when_span_extraction_is_missing():
    text = 'The seed contains a memory of the old world and its rules.'
    inp = ChapterInput('synthetic', 1, {0: 'A pond.', 1: text}, [], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)
    panels = [WPanel(Panel(panel_id='p0', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                           visual='A pond', source_blocks=[0]))]
    fact = StoryFact(fact_id='f', source_blocks=[1], summary='The old world has rules', is_setup=True)

    assert repair_missing_setup_facts(panels, [seg], inp, [fact]) == 1
    repaired = panels[1].panel
    assert repaired.source_blocks == [1]
    assert repaired.shape is Shape.TEXT_ONLY and repaired.cast == []
    assert repaired.letters[0].kind is LetterKind.NARRATION
    assert repaired.letters[0].text == text
    board = type('Board', (), {'panels': [w.panel for w in panels]})()
    assert source_link_failures(board, inp) == []
    invented = repaired.model_copy(update={'invented': True})
    assert 'unlinked prose' in source_link_failures(type('Board', (), {'panels': [invented]})(), inp)


def test_setup_repair_does_not_duplicate_a_linked_source_line():
    text = 'A witness remembers the sealed letter.'
    line = Line('s1', 1, 'narration', text, span_id='line1')
    inp = ChapterInput('synthetic', 1, {1: text}, [line], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)
    existing = Panel(panel_id='p1', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                     visual='The witness remembers', letters=[Letter(kind=LetterKind.NARRATION,
                     text=text, source_span_id='line1')], source_blocks=[1])
    panels = [WPanel(existing)]
    fact = StoryFact(fact_id='f', source_blocks=[1], summary='An unrelated impossible summary', is_setup=True)

    assert repair_missing_setup_facts(panels, [seg], inp, [fact]) == 0
    assert len(panels) == 1
    assert [letter.source_span_id for letter in panels[0].panel.letters] == ['line1']
    board = type('Board', (), {'panels': [panels[0].panel]})()
    assert source_link_failures(board, inp) == []
    duplicate = Panel(panel_id='bad', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                      visual='', source_blocks=[1],
                      letters=[Letter(kind=LetterKind.NARRATION, text=text)])
    board.panels.append(duplicate)
    assert 'unlinked prose' in source_link_failures(board, inp)


def test_setup_repair_deduplicates_block_facts_and_inserts_in_the_cited_segment():
    first = 'The seed stores an ancient memory of the old world.'
    inp = ChapterInput('synthetic', 1, {0: first, 1: 'The traveler reaches a new hall.'}, [], [], [])
    seg0 = Segment(segment_id='s0', chapter=1, block_from=0, block_to=0, layer=Layer.PAST)
    seg1 = Segment(segment_id='s1', chapter=1, block_from=1, block_to=1, layer=Layer.PRESENT)
    later = WPanel(Panel(panel_id='later', segment_id='s1', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                         visual='A traveler enters the hall', source_blocks=[1]))
    panels = [later]
    facts = [
        StoryFact(fact_id='f1', source_blocks=[0], summary='The seed stores an ancient memory', is_setup=True),
        StoryFact(fact_id='f2', source_blocks=[0], summary='The ancient memory describes the old world', is_setup=True),
    ]

    assert repair_missing_setup_facts(panels, [seg0, seg1], inp, facts) == 1
    assert len(panels) == 2
    assert panels[0].panel.segment_id == 's0'
    assert panels[1].panel.panel_id == 'later'


def test_setup_repair_refuses_a_citation_outside_all_scenes():
    inp = ChapterInput('synthetic', 1, {7: 'A secret rule survives.'}, [], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT)
    panels = []
    fact = StoryFact(fact_id='f', source_blocks=[7], summary='A secret rule survives', is_setup=True)

    assert repair_missing_setup_facts(panels, [seg], inp, [fact]) == 0
    assert panels == []


def test_optional_critic_cannot_drop_exact_source_block_narration():
    text = 'The rule is recorded in the exact source block.'
    inp = ChapterInput('synthetic', 1, {0: 'Opening.', 1: text, 2: 'Closing.'}, [], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=2, layer=Layer.PRESENT)
    panels = [
        WPanel(Panel(panel_id='p0', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                     visual='An opening view', source_blocks=[0])),
        WPanel(Panel(panel_id='p1', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                     shape=Shape.TEXT_ONLY, shot=Shot.WIDE,
                     visual='', letters=[Letter(kind=LetterKind.NARRATION, text=text)], source_blocks=[1])),
        WPanel(Panel(panel_id='p2', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT,
                     visual='A closing view', source_blocks=[2])),
    ]

    class OmitAllNarration:
        def complete(self, *_args, **_kwargs):
            return type('Result', (), {'value': SceneCriticOut(patches=[CriticPatchOut(panel_index=1, omit_narration_indices=[0])])})()

    out = run_storyboard_critic(panels, [seg], inp, Report(), client=OmitAllNarration(), story_facts=[],
                                narration_tags={}, speaker_tags={}, ledgers={})
    assert out[1].panel.letters[0].text == text


def test_narration_classifier_uses_bounded_batches_and_keeps_every_tag():
    class BatchClient:
        def __init__(self):
            self.calls = []

        def complete(self, _task, prompt, _schema, **_kwargs):
            refs = re.findall(r"\[b\d+\] (s\d+):", prompt)
            self.calls.append(refs)
            return SimpleNamespace(value=LNarrationTagList(items=[
                LNarrationTag(ref=ref, classification='needed_exposition') for ref in refs
            ]))

    lines = [Line(f's{i}', i, 'narration', f'The source rule for chapter {i} is established.') for i in range(45)]
    inp = ChapterInput('synthetic', 1, {line.block: line.text for line in lines}, lines, [], [])
    client = BatchClient()

    tagged = classify_narration(inp, client=client)

    assert len(client.calls) == 3
    assert max(map(len, client.calls)) <= NARRATION_TAG_BATCH_SIZE
    assert {tag.ref for tag in tagged.values()} == {line.id for line in lines}
    assert all(tag.classification == 'needed_exposition' for tag in tagged.values())


def test_ledger_environment_uses_only_attested_source_words():
    inp = ChapterInput('synthetic', 1, {0: 'A figure faces the etched glass panes.'}, [], [], [])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=0, layer=Layer.PRESENT)

    class LedgerClient:
        def complete(self, *_args, **_kwargs):
            return SimpleNamespace(value=LSceneStateLedger(required_environment=['painted window panes']))

    ledger = extract_scene_ledger(None, inp, seg, [], client=LedgerClient())
    assert ledger.required_environment == ['etched glass panes']


def test_prompt_and_critic_preserve_needed_exposition_and_next():
    text = 'The old world had rules. ' * 30 + 'The crucial final rule survives.'
    next_text = 'Later the traveler walks. ' * 45 + 'The traveler reveals the hidden letter.'
    line = Line('s0', 0, 'narration', text, span_id='span0')
    inp = ChapterInput('synthetic', 1, {0: text, 1: next_text}, [line], [], [])
    assert text in render_lines([line])
    lookahead = _lookahead(inp, 0)
    assert next_text in lookahead
    prompt = build_prompt(inp, [line], [], [], [], chapter_start=True, fixed_presence=True, carry='', lookahead=lookahead, n_examples=0, budget_tokens=1)
    assert text in prompt and next_text in prompt
    assert '< 15%' not in SYSTEM and 'hypothetical' in SYSTEM
    letter = Letter(kind=LetterKind.NARRATION, text=text, source_span_id='span0')
    assert enforce_bubble_word_limit([letter])[0] == letter
    panel = Panel(panel_id='p', segment_id='s', layer=Layer.PRESENT, purpose=Purpose.BEAT, visual='A person stands', letters=[letter], source_blocks=[0])
    seg = Segment(segment_id='s', chapter=1, block_from=0, block_to=1, layer=Layer.PRESENT)
    tags = {'s0': LNarrationTag(ref='s0', classification='needed_exposition')}
    result = deterministic_critic_pass([WPanel(panel)], [seg], inp, Report(), story_facts=[], narration_tags=tags, speaker_tags={}, ledgers={})
    assert result[0].panel.letters[0] == letter
