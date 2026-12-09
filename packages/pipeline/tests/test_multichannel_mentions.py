"""Tests for Priority 2 multi-channel mention detection and referentiality filtering."""

from __future__ import annotations

import json

from echotales.core.enums import AliasType, BlockType, SpanType
from echotales.core.models import Block, Chapter
from echotales.core.store import Store
from echotales.pipeline.config import LLMMode, Settings
from echotales.pipeline.eval.mention_eval import evaluate_mentions, mentions_to_system_spans
from echotales.pipeline.eval.novel_benchmark import build_all_benchmark_cases
from echotales.pipeline.mentions.alias_type import classify_alias_type
from echotales.pipeline.mentions.gazetteer import Gazetteer
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.proposers import (
    ProposalChannel,
    propose_all_channels,
    propose_person_nominals,
    propose_pronouns,
    propose_relational_nps,
    propose_title_nominals,
    propose_vocatives,
)
from echotales.pipeline.mentions.referentiality import (
    ReferentialClass,
    classify_referentiality,
    merge_and_filter_proposals,
)
from echotales.pipeline.mentions.runner import (
    HeuristicDetector,
    detect_mentions,
    detect_mentions_in_chapter,
)


def test_vocative_and_relational_channels_and_alias_classification() -> None:
    dlg = '"Junior Brother, wait!" cried the guard. "Good heavens, Lord Vane, listen to me."'
    vocs = propose_vocatives(dlg, span_type=SpanType.DIALOGUE)
    surfs = [v.surface for v in vocs]
    assert "Junior Brother" in surfs
    assert "Lord Vane" in surfs
    assert "Good heavens" not in surfs
    assert all(v.is_address for v in vocs)

    nar = "Arthur bowed to his uncle while Arthur's sister spoke with her father."
    rels = propose_relational_nps(nar)
    rel_surfs = {r.surface for r in rels}
    assert {"his uncle", "Arthur's sister", "her father"} <= rel_surfs
    # Non-person possessive NPs ("his sword") must not be proposed as relational persons
    assert propose_relational_nps("Arthur drew his sword.") == []

    at_rel, _ = classify_alias_type("his uncle")
    assert at_rel is AliasType.RELATIONAL_DEICTIC
    assert at_rel is not AliasType.RIGID_NAME

    at_addr, _ = classify_alias_type("Junior Brother", is_address=True)
    assert at_addr is AliasType.RELATIONAL_DEICTIC
    assert at_addr is not AliasType.RIGID_NAME


def test_title_nominal_and_referentiality_suppress_non_referentials() -> None:
    text = "The scarred stranger knelt before the clan head like a madman while First Supreme Elder watched."
    titles = {p.surface for p in propose_title_nominals(text)}
    assert "the clan head" in titles
    assert "First Supreme Elder" in titles

    noms = {p.surface for p in propose_person_nominals(text)}
    assert "The scarred stranger" in noms

    prons = {p.surface for p in propose_pronouns("She turned to him and hid herself.")}
    assert prons == {"She", "him", "herself"}

    # Simile predicate "like a madman" must be suppressed by referentiality filter
    merged = merge_and_filter_proposals(
        propose_all_channels(text, span_type=SpanType.NARRATION_ACTION),
        text=text,
    )
    merged_surfs = [m.surface for m in merged]
    assert "The scarred stranger" in merged_surfs
    assert "the clan head" in merged_surfs
    assert "First Supreme Elder" in merged_surfs
    assert "a madman" not in merged_surfs

    assert (
        classify_referentiality(
            "Good heavens", text="Good heavens, look!", start=0, end=12, channels=(ProposalChannel.VOCATIVE.value,)
        )
        is ReferentialClass.NON_REFERENTIAL
    )


def test_merge_keeps_possessive_pronoun_and_outer_relation() -> None:
    text = "His uncle smiled at him."
    props = propose_all_channels(text, span_type=SpanType.NARRATION_ACTION)
    merged = merge_and_filter_proposals(props, text=text)
    surfs = [(m.start, m.end, m.surface) for m in merged]
    assert (0, 3, "His") in surfs
    assert (0, 9, "His uncle") in surfs
    assert (20, 23, "him") in surfs


def test_multichannel_detect_mentions_persists_non_rigid_mentions_with_nn4() -> None:
    store = Store(":memory:")
    nid = "mc-test"
    store.add_novel(nid, "MC Test", "en", "fantasy")
    text = (
        "In the mist, a scarred stranger greeted his uncle.\n\n"
        '"Senior Brother, watch out!" whispered Lyra.'
    )
    store.add_chapter(
        Chapter(
            novel_id=nid,
            number=1.0,
            title="Ch 1",
            source_href="ch1.html",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)],
        )
    )
    cfg = Settings(mentions_detector="multichannel", llm_mode=LLMMode.STUB)
    rep = detect_mentions(nid, store, lexicon=Lexicon(), settings=cfg, use_commonness_filter=False)
    assert rep.detector_name == "HeuristicDetector" or rep.mentions > 0
    mentions = store.get_mentions(nid, 1.0)
    by_surface = {m.text: m for m in mentions}
    assert "a scarred stranger" in by_surface
    assert "his uncle" in by_surface
    assert "Senior Brother" in by_surface
    assert by_surface["a scarred stranger"].alias_type is AliasType.GENERIC_DESCRIPTOR
    assert by_surface["his uncle"].alias_type is AliasType.RELATIONAL_DEICTIC
    assert by_surface["Senior Brother"].alias_type is AliasType.RELATIONAL_DEICTIC
    ev = json.loads(by_surface["his uncle"].evidence_json or "{}")
    assert ev.get("possessor") == "his"
    assert ev.get("relation_head") == "uncle"
    # NN4: non-rigid mentions never enter gazetteer / alias_binding
    assert store.conn.execute("SELECT COUNT(*) FROM alias_binding").fetchone()[0] == 0


def test_multichannel_recovers_all_hard_categories_across_benchmark_cases() -> None:
    cases = build_all_benchmark_cases()
    lex = Lexicon()
    gaz = Gazetteer()
    gaz.build()
    det = HeuristicDetector()
    all_gold = []
    all_sys = []

    for case in cases:
        all_gold.extend(case.gold_mentions.mentions)
        for ch in case.chapters:
            ms, _stats = detect_mentions_in_chapter(
                ch, gazetteer=gaz, lexicon=lex, detector=det, multichannel=True
            )
            # Re-map mentions to benchmark case novel_id via SystemSpan in case coordinate
            all_sys.extend(ms)

    # Score per-case then aggregate category counts cleanly
    exact_by_cat = {}
    gold_by_cat = {}
    total_gold = 0
    total_partial = 0
    for case in cases:
        ms_case = []
        for ch in case.chapters:
            ms, _ = detect_mentions_in_chapter(
                ch, gazetteer=gaz, lexicon=lex, detector=det, multichannel=True
            )
            ms_case.extend(ms)
        st = Store(":memory:")
        st.add_novel(case.novel_id, case.title, "en", "fantasy")
        for ch in case.chapters:
            st.add_chapter(ch)
        st.add_mentions(ms_case)
        rep = evaluate_mentions(case.gold_mentions, mentions_to_system_spans(st, case.novel_id))
        total_gold += rep.gold_entities
        total_partial += rep.partial_matches
        for cat, cr in rep.by_category.items():
            gold_by_cat[cat] = gold_by_cat.get(cat, 0) + cr.gold
            exact_by_cat[cat] = exact_by_cat.get(cat, 0) + cr.partial_matched

    overall_partial_recall = total_partial / total_gold
    assert overall_partial_recall >= 0.85, f"Expected >= 85% recall on benchmark, got {overall_partial_recall:.2%}"
    for weak_cat in ("title", "relational", "vocative", "pronoun", "nominal"):
        if gold_by_cat.get(weak_cat, 0) > 0:
            rec = exact_by_cat[weak_cat] / gold_by_cat[weak_cat]
            assert rec >= 0.80, f"Weak category {weak_cat} recall too low: {rec:.2%}"


def test_vocative_proposer_ignores_dialogue_discourse_starters() -> None:
    from echotales.core.enums import SpanType
    from echotales.pipeline.mentions.proposers import propose_vocatives

    text = '"But, why would you say that? Why, Elizabeth, she was married yesterday!"'
    props = propose_vocatives(
        text,
        span_type=SpanType.DIALOGUE,
        lowercase_words=frozenset({"but", "why", "married"}),
    )
    surfaces = {p.surface for p in props}
    assert "Elizabeth" in surfaces
    assert "But" not in surfaces
    assert "Why" not in surfaces


def test_proposers_ignore_body_part_head_and_speech_attribution_tags() -> None:
    from echotales.core.enums import SpanType
    from echotales.pipeline.mentions.proposers import propose_relational_nps, propose_vocatives

    voc = propose_vocatives(
        '"Let us go," sighed Meg, "for it is late, said Beth."',
        span_type=SpanType.DIALOGUE,
    )
    voc_surfs = {p.surface for p in voc}
    assert "sighed Meg" not in voc_surfs
    assert "said Beth" not in voc_surfs

    rel = propose_relational_nps("She shook her head and ran to her mother.")
    rel_surfs = {p.surface.lower() for p in rel}
    assert "her mother" in rel_surfs
    assert "her head" not in rel_surfs
