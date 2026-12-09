"""Tests for Priority 1 gold extensions, mention_eval/FMPR, and the 10-case adversarial benchmark."""

from __future__ import annotations

from pathlib import Path

from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    BlockType,
    EventType,
    ReferenceMode,
    SpanType,
    TargetKind,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    AliasBinding,
    Attribute,
    Block,
    Chapter,
    DiscoursePosition,
    Mention,
    Persona,
    Relation,
    ResolutionEvent,
    Self,
    SelfPersonaBinding,
    Span,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.eval.gold import (
    AttributedClaimGold,
    GoldMention,
    GoldSet,
    MentionCategory,
    MentionKind,
    NegativeIdentityPair,
    Provenance,
    ReviewDepth,
    read_claim_probes,
    read_gold,
    read_negative_pairs,
    write_claim_probes,
    write_gold,
    write_negative_pairs,
)
from echotales.pipeline.eval.mention_eval import (
    evaluate_fmpr,
    evaluate_mentions,
    mentions_to_system_spans,
)
from echotales.pipeline.eval.novel_benchmark import (
    build_all_benchmark_cases,
    verify_benchmark_case_integrity,
)


def test_all_ten_benchmark_cases_have_valid_offsets_and_coverage() -> None:
    cases = build_all_benchmark_cases()
    assert len(cases) >= 10
    seen_ids = set()
    for case in cases:
        seen_ids.add(case.case_id)
        errors = verify_benchmark_case_integrity(case)
        assert errors == [], f"Offset integrity failure in {case.case_id}: {errors}"
        assert len(case.gold_mentions.confirmed_only) == len(case.gold_mentions)
    assert len(seen_ids) == len(cases)


def test_gold_backward_compat_and_new_record_types_roundtrip(tmp_path: Path) -> None:
    legacy = {
        "novel_id": "n",
        "chapter": 1.0,
        "offset": 5,
        "surface": "Arthur Vane",
        "identity": "arthur",
    }
    gm_legacy = GoldMention.from_json(legacy)
    assert gm_legacy.mention_category == ""
    assert gm_legacy.is_unresolved_gold is False
    assert "mention_category" not in gm_legacy.to_json()
    assert "is_unresolved_gold" not in gm_legacy.to_json()

    gm_ext = GoldMention(
        novel_id="n",
        chapter=2.0,
        offset=10,
        surface="Lord Vane",
        identity="",
        alias_type=AliasType.TRANSFERABLE_TITLE,
        provenance=Provenance.HUMAN,
        confirmed=True,
        confirmed_by="tester",
        review_depth=ReviewDepth.PER_RECORD,
        mention_category=MentionCategory.VOCATIVE.value,
        is_unresolved_gold=True,
    )
    gold_path = write_gold(GoldSet("n", [gm_legacy, gm_ext]), tmp_path / "gold.jsonl")
    loaded = read_gold(gold_path)
    assert len(loaded) == 2
    assert loaded.mentions[1].mention_category == "vocative"
    assert loaded.mentions[1].is_unresolved_gold is True

    pairs = [
        NegativeIdentityPair(
            novel_id="n",
            identity_a="arthur",
            identity_b="darius",
            reason="simultaneous_presence",
            chapter=1.0,
            confirmed_by="tester",
        )
    ]
    np_path = write_negative_pairs(pairs, tmp_path / "neg.jsonl")
    loaded_np = read_negative_pairs(np_path)
    assert len(loaded_np) == 1
    assert loaded_np[0].identity_a == "arthur"
    assert loaded_np[0].hard is True

    probes = [
        AttributedClaimGold(
            novel_id="n",
            probe_id="p1",
            chapter=1.0,
            subject="thief",
            predicate="identity",
            object_value="Lord Vane",
            truth_status="claimed",
            speaker="thief",
            category="false_identity",
            required_any=("claim", "no"),
        )
    ]
    pr_path = write_claim_probes(probes, tmp_path / "probes.jsonl")
    loaded_pr = read_claim_probes(pr_path)
    assert len(loaded_pr) == 1
    assert loaded_pr[0].truth_status == "claimed"
    assert loaded_pr[0].required_any == ("claim", "no")


def test_mention_eval_categories_partial_and_false_person_rate() -> None:
    nid = "n"
    text = (
        "Arthur Vane whispered to Lord Vane. His uncle nodded, "
        "'Silver Qi glows,' said he, looking at the young courier."
    )
    gold = GoldSet(
        nid,
        [
            GoldMention(nid, 1.0, text.index("Arthur Vane"), "Arthur Vane", identity="arthur", mention_category="proper"),
            GoldMention(nid, 1.0, text.index("Lord Vane"), "Lord Vane", identity="darius", alias_type=AliasType.TRANSFERABLE_TITLE, mention_category="title"),
            GoldMention(nid, 1.0, text.index("His uncle"), "His uncle", identity="uncle", alias_type=AliasType.RELATIONAL_DEICTIC, mention_category="relational"),
            GoldMention(nid, 1.0, text.index("he"), "he", identity="arthur", alias_type=AliasType.GENERIC_DESCRIPTOR, mention_category="pronoun"),
            GoldMention(nid, 1.0, text.index("the young courier"), "the young courier", identity="courier", alias_type=AliasType.GENERIC_DESCRIPTOR, mention_category="nominal"),
            GoldMention(nid, 1.0, text.index("Silver Qi"), "Silver Qi", identity="", kind=MentionKind.NOT_AN_ENTITY),
        ],
    )
    # System detects: exact Arthur Vane, partial "Vane" (inside Lord Vane), exact His uncle,
    # misses "he" & "the young courier", and falsely proposes "Silver Qi" as a character.
    sys_mentions = [
        Mention(
            id="m1", novel_id=nid, segment_id="s1", chapter=1.0, offset=text.index("Arthur Vane"),
            text="Arthur Vane", alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="e_arthur",
        ),
        Mention(
            id="m2", novel_id=nid, segment_id="s1", chapter=1.0, offset=text.index("Lord Vane") + 5,
            text="Vane", alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="e_darius",
        ),
        Mention(
            id="m3", novel_id=nid, segment_id="s1", chapter=1.0, offset=text.index("His uncle"),
            text="His uncle", alias_type=AliasType.RELATIONAL_DEICTIC, span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="e_uncle",
        ),
        Mention(
            id="m4", novel_id=nid, segment_id="s1", chapter=1.0, offset=text.index("Silver Qi"),
            text="Silver Qi", alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="e_item",
        ),
    ]
    rep = evaluate_mentions(gold, sys_mentions)
    assert rep.gold_entities == 5
    assert rep.system_person_mentions == 4
    assert rep.exact_matches == 2
    assert rep.partial_matches == 3
    assert rep.by_category["proper"].exact_recall == 1.0
    assert rep.by_category["relational"].exact_recall == 1.0
    assert rep.by_category["title"].partial_recall == 1.0
    assert rep.by_category["title"].exact_recall == 0.0
    assert rep.by_category["pronoun"].exact_recall == 0.0
    assert rep.false_person_on_not_entity == 1
    assert rep.false_person_rate == 0.25


def test_fmpr_counts_corrupted_downstream_records_on_false_merge() -> None:
    store = Store(":memory:")
    nid = "fmpr-test"
    text = "Arthur Vane bowed. Darius Vane smiled across the hall."
    store.add_novel(nid, "FMPR Test", "en", "fantasy")
    store.add_chapter(
        Chapter(
            novel_id=nid,
            number=1.0,
            title="Ch 1",
            source_href="ch1.html",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)],
        )
    )
    # Wrongly merge both distinct gold characters into one Self entity `self_merged`
    store.add_self(Self(id="self_merged", novel_id=nid, canonical_label="Arthur Vane", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self(Self(id="self_clean", novel_id=nid, canonical_label="Clean Bystander", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_mentions(
        [
            Mention(
                id="m1", novel_id=nid, segment_id="seg1", chapter=1.0,
                offset=text.index("Arthur Vane"), text="Arthur Vane",
                alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="self_merged",
            ),
            Mention(
                id="m2", novel_id=nid, segment_id="seg1", chapter=1.0,
                offset=text.index("Darius Vane"), text="Darius Vane",
                alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT, target_kind=TargetKind.SELF, target_id="self_merged",
            ),
        ]
    )
    store.add_alias_binding(
        nid,
        AliasBinding(
            id="ab1", alias="Arthur Vane", alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF, target_id="self_merged",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_alias_binding(
        nid,
        AliasBinding(
            id="ab2", alias="Darius Vane", alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF, target_id="self_merged",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            id="at1", target_kind=TargetKind.SELF, target_id="self_merged",
            key="title", value="Elder", interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1), observer_id=OBSERVER_READER,
        ),
    )
    store.add_relation(
        nid,
        Relation(
            id="r1", src_self="self_merged", dst_self="self_clean", type="ally_of",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_spans(
        [
            Span(
                id="sp1", novel_id=nid, chapter=1.0, block_index=0, start=0, end=17,
                span_type=SpanType.DIALOGUE, text="Arthur Vane bowed.",
                speaker_self_id="self_merged",
            )
        ]
    )
    store.conn.commit()

    gold = GoldSet(
        nid,
        [
            GoldMention(nid, 1.0, text.index("Arthur Vane"), "Arthur Vane", identity="arthur"),
            GoldMention(nid, 1.0, text.index("Darius Vane"), "Darius Vane", identity="darius"),
        ],
    )
    sys_spans = mentions_to_system_spans(store, nid)
    fmpr = evaluate_fmpr(gold, sys_spans, store=store, novel_id=nid)
    assert fmpr.false_merge_clusters == 1
    assert fmpr.merged_gold_identities == 2
    assert fmpr.wrong_merge_mentions == 1
    assert fmpr.corrupted_alias_bindings == 2
    assert fmpr.corrupted_attributes == 1
    assert fmpr.corrupted_relations == 1
    assert fmpr.corrupted_speaker_spans == 1
    assert fmpr.corrupted_total == 5
    assert fmpr.fmpr == 1.0


def test_core_supports_reincarnation_and_history_preserving_retraction() -> None:
    store = Store(":memory:")
    nid = "core-bench"
    store.add_novel(nid, "Core Bench", "en", "fantasy")

    # Case 7 shape: 1 Self -> 2 sequential Personas
    self_ren = Self(id="self_ren", novel_id=nid, canonical_label="Ren", first_attested_pos=DiscoursePosition(chapter=1))
    p1 = Persona(id="persona_earth", novel_id=nid, body_label="Dr. Ren Lin", first_attested_pos=DiscoursePosition(chapter=1))
    p2 = Persona(id="persona_soren", novel_id=nid, body_label="Soren Hale", first_attested_pos=DiscoursePosition(chapter=2))
    store.add_self(self_ren)
    store.add_persona(p1)
    store.add_persona(p2)
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="self_ren", persona_id="persona_earth",
            interval=FuzzyInterval.point_known(1.0, 1.99), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        )
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="self_ren", persona_id="persona_soren",
            interval=FuzzyInterval.open_ended(2.0), learned_at_pos=DiscoursePosition(chapter=2),
            observer_id=OBSERVER_READER,
        )
    )

    # Case 8 shape: retract alias at ch3 while preserving pre-retraction ch1 state
    store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Silver Fox", alias_type=AliasType.EPITHET,
            target_kind=TargetKind.SELF, target_id="self_ren",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    ab_row_id = int(
        store.conn.execute(
            "SELECT id FROM alias_binding WHERE target_id=? AND alias=?",
            ("self_ren", "Silver Fox"),
        ).fetchone()[0]
    )
    store.append_event(
        ResolutionEvent(
            id="ev_retract", novel_id=nid, seq=store.next_seq(),
            type=EventType.RETRACT, cause_pos=DiscoursePosition(chapter=3),
            target_kind=TargetKind.SELF, target_id="self_ren",
            reason="hood_removed_not_silver_fox", payload={"binding_id": ab_row_id},
        )
    )
    store.retract_alias(ab_row_id, DiscoursePosition(chapter=3))
    store.conn.commit()

    resolver = StateResolver(store, nid)
    s_ch1 = resolver.state_of("self_ren", position=1.0)
    s_ch3 = resolver.state_of("self_ren", position=3.0)
    assert "Silver Fox" in s_ch1.aliases
    assert "Silver Fox" not in s_ch3.aliases
    assert s_ch1.persona_ids == ["persona_earth"]
    assert s_ch3.persona_ids == ["persona_soren"]


def test_bitemporal_reader_state_blocks_future_spoilers_and_supports_dual_selfs() -> None:
    store = Store(":memory:")
    nid = "bitemporal-spoiler"
    store.add_novel(nid, "Spoiler Guard", "en", "fantasy")
    store.add_self(Self(id="self_host", novel_id=nid, canonical_label="Host", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self(Self(id="self_guest", novel_id=nid, canonical_label="Guest", first_attested_pos=DiscoursePosition(chapter=10)))
    store.add_persona(Persona(id="body_shared", novel_id=nid, body_label="Warden Body", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="self_host", persona_id="body_shared",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        )
    )
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="self_guest", persona_id="body_shared",
            interval=FuzzyInterval.open_ended(10.0), learned_at_pos=DiscoursePosition(chapter=10),
            observer_id=OBSERVER_READER,
        )
    )
    store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Traitorous Spy", alias_type=AliasType.EPITHET,
            target_kind=TargetKind.SELF, target_id="self_host",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=20),
            observer_id=OBSERVER_READER,
        ),
    )
    store.conn.commit()

    resolver = StateResolver(store, nid)
    early_reader = resolver.state_of("self_host", position=5.0, knowledge_pos=DiscoursePosition(chapter=5, offset=999999))
    assert "Traitorous Spy" not in early_reader.aliases
    late_reader = resolver.state_of("self_host", position=20.0, knowledge_pos=DiscoursePosition(chapter=20, offset=999999))
    assert "Traitorous Spy" in late_reader.aliases
    assert resolver.state_of("self_guest", position=12.0).persona_ids == ["body_shared"]
    assert resolver.state_of("self_host", position=12.0).persona_ids == ["body_shared"]


def test_benchmark_case_count_covers_14_scenarios() -> None:
    from echotales.pipeline.eval.novel_benchmark import (
        build_all_benchmark_cases,
        verify_benchmark_case_integrity,
    )

    cases = build_all_benchmark_cases()
    assert len(cases) == 14
    for c in cases:
        assert verify_benchmark_case_integrity(c) == []
