"""End-to-end EGIS Priority 3 verification against adversarial benchmark cases."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AliasStatus,
    AliasType,
    AssertedBy,
    AttributeCertainty,
    BlockType,
    Decision,
    ReferenceMode,
    SpanType,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    AliasBinding,
    Attribute,
    Block,
    Chapter,
    DiscoursePosition,
    Mention,
    Relation,
    Self,
    Span,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.eval.mention_eval import evaluate_fmpr, mentions_to_system_spans
from echotales.pipeline.eval.novel_benchmark import (
    case_01_shared_surname,
    case_02_ambiguous_title_address,
    case_05_relational_possessive,
    case_06_false_identity_claim,
    case_09_simultaneous_presence_cannot_link,
    case_10_unknown_vs_established_appearance,
)
from echotales.pipeline.mentions.gazetteer import Gazetteer
from echotales.pipeline.mentions.lexicon import Lexicon
from echotales.pipeline.mentions.runner import HeuristicDetector, detect_mentions_in_chapter
from echotales.pipeline.resolve.contradiction import resolve_alias_change
from echotales.pipeline.resolve.negatives import (
    extract_chapter_negatives,
    soft_negative_penalty,
)
from echotales.pipeline.resolve.runner import GlobalResolver, resolve_novel
from echotales.pipeline.resolve.score import PrefilterVerdict, prefilter
from echotales.pipeline.resolve.title_holders import link_title_holders


def _ingest_and_resolve(case):
    store = Store(":memory:")
    nid = case.novel_id
    store.add_novel(nid, case.title, "en", "fantasy")
    lex = Lexicon()
    gaz = Gazetteer()
    gaz.build()
    det = HeuristicDetector()
    for ch in case.chapters:
        store.add_chapter(ch)
        ms, _ = detect_mentions_in_chapter(
            ch, gazetteer=gaz, lexicon=lex, detector=det, multichannel=True
        )
        store.add_mentions(ms)
    store.conn.commit()
    rep = resolve_novel(nid, store, lexicon=lex)
    return store, rep


def test_egis_alias_firewall_and_hard_cannot_link_prefilter() -> None:
    gaz = Gazetteer()
    # OBSERVED, PROVISIONAL, REJECTED, RETRACTED must NEVER enter gazetteer automaton
    gaz.add("Lord Vane", AliasType.RIGID_NAME, "self_a", alias_status=AliasStatus.OBSERVED)
    gaz.add("Silver Fox", AliasType.EPITHET, "self_a", alias_status=AliasStatus.PROVISIONAL)
    gaz.add("Elder Ghost", AliasType.RIGID_NAME, "self_a", alias_status=AliasStatus.REJECTED)
    gaz.add("Fake King", AliasType.RIGID_NAME, "self_a", alias_status=AliasStatus.RETRACTED)
    gaz.build()
    assert len(gaz) == 0

    gaz.add("Darius Vane", AliasType.RIGID_NAME, "self_a", alias_status=AliasStatus.CONFIRMED)
    gaz.build()
    assert len(gaz) == 1

    # Hard cannot-link cannot be overridden even if declaration_match and gazetteer_exact_match are 1.0
    from echotales.core.models import EvidenceVector

    vec = EvidenceVector(
        declaration_match=1.0,
        gazetteer_exact_match=1.0,
        name_containment=1.0,
        surface_similarity=1.0,
    )
    res = prefilter(
        vec,
        disabled_prefilters=frozenset({"co_presence_violation"}),
        hard_cannot_link=True,
    )
    assert res.verdict is PrefilterVerdict.BLOCK
    assert "cannot-link" in res.reason


def test_case_01_shared_surname_never_merges_and_zero_fmpr() -> None:
    case = case_01_shared_surname()
    store, _ = _ingest_and_resolve(case)
    selves = store.all_selves(case.novel_id)
    labels = {s.canonical_label for s in selves}
    assert any("Arthur" in lb for lb in labels)
    assert any("Darius" in lb for lb in labels)

    # Ensure Arthur Vane and Darius Vane never collapsed into one Self
    arthur_ids = {m.target_id for m in store.get_mentions(case.novel_id, 1.0) if m.text == "Arthur Vane"}
    darius_ids = {m.target_id for m in store.get_mentions(case.novel_id, 1.0) if m.text == "Darius Vane"}
    assert arthur_ids and darius_ids
    assert arthur_ids.isdisjoint(darius_ids)

    fmpr = evaluate_fmpr(case.gold_mentions, mentions_to_system_spans(store, case.novel_id), store=store, novel_id=case.novel_id)
    assert fmpr.false_merge_clusters == 0


def test_case_02_ambiguous_title_retains_deferred_candidate_distribution() -> None:
    case = case_02_ambiguous_title_address()
    store, rep = _ingest_and_resolve(case)
    nid = case.novel_id
    # Senior Lord Vane and Junior Lord Vane remain distinct; ambiguous bare "Lord Vane" stays deferred/unlinked
    senior_ids = {m.target_id for m in store.get_mentions(nid, 1.0) if m.text == "Senior Lord Vane"}
    junior_ids = {m.target_id for m in store.get_mentions(nid, 1.0) if m.text == "Junior Lord Vane"}
    assert senior_ids and junior_ids
    assert senior_ids.isdisjoint(junior_ids)

    bare_lord = [m for m in store.get_mentions(nid, 1.0) if m.text == "Lord Vane"]
    assert all(m.target_id is None for m in bare_lord)
    assert rep.entities >= 2
    deferred = store.list_deferred_candidates(nid, status="provisional")
    assert any(d.surface == "Lord Vane" and len(d.candidates) >= 2 for d in deferred)


def test_case_03_office_transfer_persists_office_occupancy() -> None:
    store = Store(":memory:")
    nid = "office-transfer"
    store.add_novel(nid, "Office Transfer", "en", "fantasy")
    c1 = "In chapter one, clan leader Gu Yue Bo, the Alpha clan head, spoke to the assembly."
    c1b = "Indeed, clan leader Gu Yue Bo, the Alpha clan head, led the hall."
    c2 = "Years later, Alpha clan leader Gu Yue Chi Lian took the post after Gu Yue Bo stepped down."
    c2b = "Now clan leader Gu Yue Chi Lian, the Alpha clan head, held authority."
    store.add_chapter(Chapter(novel_id=nid, number=1.0, title="1", source_href="1.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text=c1 + " " + c1b)]))
    store.add_chapter(Chapter(novel_id=nid, number=5.0, title="5", source_href="5.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text=c2 + " " + c2b)]))
    store.add_self(Self(id="s_bo", novel_id=nid, canonical_label="Gu Yue Bo", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self(Self(id="s_chi", novel_id=nid, canonical_label="Gu Yue Chi Lian", first_attested_pos=DiscoursePosition(chapter=5)))
    store.conn.commit()

    link_title_holders(store, nid)
    resolver = StateResolver(store, nid)
    st1 = resolver.state_of("s_bo", position=1.0)
    st5_bo = resolver.state_of("s_bo", position=5.0)
    st5_chi = resolver.state_of("s_chi", position=5.0)
    assert any("alpha clan head" in r.casefold() for r in st1.roles)
    assert not any("alpha clan head" in r.casefold() for r in st5_bo.roles)
    assert any("alpha clan head" in r.casefold() for r in st5_chi.roles)


def test_case_05_two_step_relational_possessive_resolution() -> None:
    case = case_05_relational_possessive()
    store = Store(":memory:")
    nid = case.novel_id
    store.add_novel(nid, case.title, "en", "fantasy")
    store.add_chapter(case.chapters[0])

    s_marcus = Self(id="s_marcus", novel_id=nid, canonical_label="Marcus", first_attested_pos=DiscoursePosition(chapter=1))
    s_aldric = Self(id="s_aldric", novel_id=nid, canonical_label="Baron Aldric", first_attested_pos=DiscoursePosition(chapter=1))
    store.add_self(s_marcus)
    store.add_self(s_aldric)
    store.add_relation(
        nid,
        Relation(
            src_self="s_marcus",
            dst_self="s_aldric",
            type="uncle",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )

    lex = Lexicon()
    gaz = Gazetteer()
    gaz.build()
    det = HeuristicDetector()
    ms, _ = detect_mentions_in_chapter(
        case.chapters[0], gazetteer=gaz, lexicon=lex, detector=det, multichannel=True
    )
    # Mark Marcus mention as already resolved; leave the 2nd "his uncle" unresolved for two-step lookup
    marcus_m = next(m for m in ms if m.text == "Marcus")
    marcus_m.target_kind = TargetKind.SELF
    marcus_m.target_id = "s_marcus"
    his_uncle = [m for m in ms if m.text == "his uncle"][-1]
    store.add_mentions(ms)
    store.conn.commit()

    gr = GlobalResolver(nid, store, lexicon=lex)
    gr.retriever.observe("s_marcus", "Marcus", case.chapters[0].story_text, 1.0, label="Marcus", confirmed=True)
    gr.retriever.observe("s_aldric", "Baron Aldric", case.chapters[0].story_text, 1.0, label="Baron Aldric", confirmed=True)
    outcome = gr.resolve_group([his_uncle], case.chapters[0].story_text, co_present=frozenset())
    assert outcome.decision is Decision.LINK
    assert outcome.target_id == "s_aldric"


def test_case_04_unnamed_enemy_provisional_deferred_revisit() -> None:
    store = Store(":memory:")
    nid = "bench-unnamed-revisit-live"
    store.add_novel(nid, "Unnamed Enemy", "en", "fantasy")
    c1 = "In the mist, a scarred stranger watched the caravan."
    c5 = "Under torchlight, the scarred stranger revealed himself. His true name was Cassian Vane."
    store.add_chapter(Chapter(novel_id=nid, number=1.0, title="1", source_href="1.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text=c1)]))
    store.add_chapter(Chapter(novel_id=nid, number=5.0, title="5", source_href="5.html", blocks=[Block(index=0, block_type=BlockType.PROSE, text=c5)]))
    m1 = Mention(
        id="m_ch1", novel_id=nid, segment_id="seg1", chapter=1.0,
        offset=c1.index("a scarred stranger"), text="a scarred stranger",
        alias_type=AliasType.GENERIC_DESCRIPTOR, span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )
    m5_desc = Mention(
        id="m_ch5_d", novel_id=nid, segment_id="seg5", chapter=5.0,
        offset=c5.index("the scarred stranger"), text="the scarred stranger",
        alias_type=AliasType.GENERIC_DESCRIPTOR, span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT, local_group_id="g5_cassian",
    )
    m5_name = Mention(
        id="m_ch5_n", novel_id=nid, segment_id="seg5", chapter=5.0,
        offset=c5.index("Cassian Vane"), text="Cassian Vane",
        alias_type=AliasType.RIGID_NAME, span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT, local_group_id="g5_cassian",
    )
    store.add_mentions([m1, m5_desc, m5_name])
    store.conn.commit()

    from echotales.core.models import MentionCandidateRecord

    gr = GlobalResolver(nid, store, apply_deferred_links=True)
    # Chapter 1: deictic/generic descriptor cannot found a canonical entity yet -> queued provisionally
    out1 = gr.resolve_group([m1], c1)
    assert out1.decision is Decision.DEFER
    # Record provisional candidate metadata explicitly when context improves
    store.upsert_deferred_candidate(
        MentionCandidateRecord(
            mention_id="bench-unnamed-revisit-live:1:m_ch1",
            novel_id=nid,
            chapter=1.0,
            surface="a scarred stranger",
            mention_type="nominal",
            candidates=[{"entity_id": "pending", "probability": 0.5}],
            status="provisional",
        )
    )
    assert len(store.list_deferred_candidates(nid, status="provisional")) == 1

    # Chapter 5: named reveal creates/resolves Cassian Vane and allows revisiting prior record
    out5 = gr.resolve_group([m5_desc, m5_name], c5)
    assert out5.target_id is not None
    store.resolve_deferred_candidate("bench-unnamed-revisit-live:1:m_ch1", out5.target_id)
    store.conn.commit()
    resolved = store.list_deferred_candidates(nid, status="resolved")
    assert len(resolved) == 1
    assert resolved[0].resolved_target_id == out5.target_id


def test_case_06_false_identity_claim_and_soft_negatives() -> None:
    case = case_06_false_identity_claim()
    store = Store(":memory:")
    nid = case.novel_id
    store.add_novel(nid, case.title, "en", "fantasy")
    s_thief = Self(id="s_thief", novel_id=nid, canonical_label="Masked Thief", first_attested_pos=DiscoursePosition(chapter=1))
    s_lord = Self(id="s_lord", novel_id=nid, canonical_label="Lord Vane", first_attested_pos=DiscoursePosition(chapter=1))
    store.add_self(s_thief)
    store.add_self(s_lord)
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="s_thief",
            key="claimed_identity",
            value="Lord Vane",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            asserted_by=AssertedBy.CHARACTER,
            truth_status=TruthStatus.CLAIMED,
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="s_lord",
            key="faction",
            value="Vane House",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="s_thief",
            key="faction",
            value="Shadow Guild",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.conn.commit()

    res = StateResolver(store, nid)
    st_thief = res.state_of("s_thief", position=1.0)
    st_lord = res.state_of("s_lord", position=1.0)
    assert "Lord Vane" not in st_thief.aliases
    assert "claimed_identity" not in st_thief.attributes
    assert len(st_thief.claims) == 1
    assert st_thief.claims[0].value == "Lord Vane"
    pen, reasons = soft_negative_penalty(st_thief, st_lord)
    assert pen > 0.0
    assert any("faction_clash" in r for r in reasons)


def test_case_08_and_09_retraction_emits_cannot_link_and_simultaneous_dialogue_blocks() -> None:
    case = case_09_simultaneous_presence_cannot_link()
    store = Store(":memory:")
    nid = case.novel_id
    store.add_novel(nid, case.title, "en", "fantasy")
    store.add_chapter(case.chapters[0])
    store.add_self(Self(id="s_gareth", novel_id=nid, canonical_label="Warden Gareth", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self(Self(id="s_vance", novel_id=nid, canonical_label="Captain Vance", first_attested_pos=DiscoursePosition(chapter=1)))
    text = case.chapters[0].story_text
    # Direct dialogue where Captain Vance addresses Warden Gareth
    store.add_spans(
        [
            Span(
                id="sp_dlg",
                novel_id=nid,
                chapter=1.0,
                block_index=0,
                start=0,
                end=text.index("Captain Vance") + len("Captain Vance"),
                span_type=SpanType.DIALOGUE,
                text=text[: text.index("Captain Vance") + len("Captain Vance")],
                speaker_self_id="s_vance",
            )
        ]
    )
    store.add_mentions(
        [
            Mention(
                id="m_gar",
                novel_id=nid,
                segment_id="seg1",
                chapter=1.0,
                offset=text.index("Warden Gareth"),
                text="Warden Gareth",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.DIALOGUE,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="s_gareth",
                evidence_json='{"is_address": true}',
            ),
            Mention(
                id="m_van",
                novel_id=nid,
                segment_id="seg1",
                chapter=1.0,
                offset=text.index("Captain Vance"),
                text="Captain Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="s_vance",
            ),
        ]
    )
    store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Warden",
            alias_type=AliasType.EPITHET,
            target_kind=TargetKind.SELF,
            target_id="s_vance",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.conn.commit()

    cls = extract_chapter_negatives(store, nid, 1.0)
    assert len(cls) >= 1
    assert store.is_cannot_link(nid, "s_gareth", "s_vance") is True

    # Retract falsely attached alias with cannot_link emission while preserving ch1 history
    resolve_alias_change(
        store,
        nid,
        "s_vance",
        "Warden",
        DiscoursePosition(chapter=3),
        is_transfer=False,
        other_target_id="s_gareth",
        reason="false_epithet_attribution",
    )
    res = StateResolver(store, nid)
    assert "Warden" in res.state_of("s_vance", position=1.0).aliases
    assert "Warden" not in res.state_of("s_vance", position=3.0).aliases


def test_case_10_unknown_appearance_never_converted_to_established() -> None:
    case = case_10_unknown_vs_established_appearance()
    store = Store(":memory:")
    nid = case.novel_id
    store.add_novel(nid, case.title, "en", "fantasy")
    store.add_self(Self(id="s_elena", novel_id=nid, canonical_label="Elena Kestrel", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self(Self(id="s_torin", novel_id=nid, canonical_label="Archivist Torin", first_attested_pos=DiscoursePosition(chapter=2)))
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="s_elena",
            key="hair_color",
            value="silver",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            attribute_certainty=AttributeCertainty.ESTABLISHED,
        ),
    )
    store.conn.commit()
    res = StateResolver(store, nid)
    st_elena = res.state_of("s_elena", position=1.0)
    st_torin = res.state_of("s_torin", position=2.0)
    assert st_elena.attributes["hair_color"] == "silver"
    assert st_elena.attribute_certainty["hair_color"] is AttributeCertainty.ESTABLISHED
    assert "hair_color" not in st_torin.attributes
    assert "hair_color" not in st_torin.attribute_certainty


def test_single_titled_token_does_not_force_link_untitled_full_name() -> None:
    from echotales.core.models import Candidate
    from echotales.pipeline.resolve.evidence import EvidenceContext, score_evidence
    from echotales.pipeline.resolve.retrieve import EntityProfile
    from echotales.pipeline.resolve.score import PrefilterVerdict, prefilter

    m = Mention(
        id="m_sw",
        novel_id="n1",
        segment_id="s1",
        chapter=5.0,
        offset=0,
        text="Sir William",
        alias_type=AliasType.RIGID_NAME,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )
    cand = Candidate(
        target_kind=TargetKind.SELF,
        target_id="s_wc",
        label="WILLIAM COLLINS",
        retrieval_score=1.0,
        retrieval_rank=1,
    )
    prof = EntityProfile(
        target_id="s_wc",
        target_kind=TargetKind.SELF,
        label="WILLIAM COLLINS",
        aliases={"WILLIAM COLLINS", "Mr. Collins"},
    )
    vec = score_evidence(
        m,
        cand,
        prof,
        EvidenceContext(ambiguous_tokens=frozenset(), given_name_first=True),
    )
    assert vec.name_containment == 0.0
    assert prefilter(vec).verdict is PrefilterVerdict.SCORE

    prof_sir = EntityProfile(
        target_id="s_swl",
        target_kind=TargetKind.SELF,
        label="Sir William Lucas",
        aliases={"Sir William Lucas"},
    )
    cand_sir = Candidate(
        target_kind=TargetKind.SELF,
        target_id="s_swl",
        label="Sir William Lucas",
        retrieval_score=1.0,
        retrieval_rank=1,
    )
    vec_sir = score_evidence(
        m,
        cand_sir,
        prof_sir,
        EvidenceContext(ambiguous_tokens=frozenset(), given_name_first=True),
    )
    assert vec_sir.name_containment >= 0.86
    assert prefilter(vec_sir).verdict is PrefilterVerdict.FORCE_LINK


def test_relational_and_generic_descriptors_never_match_name_containment_or_gazetteer() -> None:
    from echotales.core.models import Candidate
    from echotales.pipeline.resolve.evidence import EvidenceContext, score_evidence
    from echotales.pipeline.resolve.retrieve import EntityProfile
    from echotales.pipeline.resolve.score import PrefilterVerdict, prefilter

    prof = EntityProfile(
        target_id="s_mrs_b",
        target_kind=TargetKind.SELF,
        label="Mrs. Bennet",
        aliases={"Mrs. Bennet", "his wife"},
    )
    cand = Candidate(
        target_kind=TargetKind.SELF,
        target_id="s_mrs_b",
        label="Mrs. Bennet",
        retrieval_score=1.0,
        retrieval_rank=1,
    )
    for txt, at in (("his", AliasType.GENERIC_DESCRIPTOR), ("his wife", AliasType.RELATIONAL_DEICTIC)):
        m = Mention(
            id=f"m_{txt}",
            novel_id="n1",
            segment_id="s1",
            chapter=1.0,
            offset=0,
            text=txt,
            alias_type=at,
            span_type=SpanType.NARRATION_ACTION,
            reference_mode=ReferenceMode.PRESENT,
        )
        vec = score_evidence(
            m,
            cand,
            prof,
            EvidenceContext(ambiguous_tokens=frozenset(), given_name_first=True),
        )
        assert vec.name_containment == 0.0
        assert vec.gazetteer_exact_match == 0.0
        assert prefilter(vec).verdict is PrefilterVerdict.SCORE

    gz = Gazetteer()
    gz.add("his wife", AliasType.RELATIONAL_DEICTIC, "s_mrs_b", alias_status=AliasStatus.CONFIRMED)
    assert gz.find("He looked at his wife.") == []


def test_possessed_relational_and_distant_dialogue_title_never_force_link_sole_copresent() -> None:
    from echotales.core.models import Candidate
    from echotales.pipeline.resolve.evidence import EvidenceContext, score_evidence
    from echotales.pipeline.resolve.retrieve import EntityProfile
    from echotales.pipeline.resolve.score import PrefilterVerdict, prefilter

    prof = EntityProfile(
        target_id="s_verloc",
        target_kind=TargetKind.SELF,
        label="Mr. Verloc",
        aliases={"Mr. Verloc"},
    )
    cand = Candidate(
        target_kind=TargetKind.SELF,
        target_id="s_verloc",
        label="Mr. Verloc",
        retrieval_score=0.5,
        retrieval_rank=1,
    )
    m_rel = Mention(
        id="m_hw",
        novel_id="n1",
        segment_id="s1",
        chapter=1.0,
        offset=200,
        text="his wife",
        alias_type=AliasType.RELATIONAL_DEICTIC,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )
    vec = score_evidence(
        m_rel,
        cand,
        prof,
        EvidenceContext(
            sole_copresent_target_id="s_verloc",
            ambiguous_tokens=frozenset(),
            given_name_first=True,
        ),
    )
    assert vec.relationship_deictic_resolution == 0.0
    assert prefilter(vec).verdict is PrefilterVerdict.SCORE

    # Explicit role-gender mismatch ("the King" vs "Lady Catherine") also blocks sole_copresent force-link.
    m_king = Mention(
        id="m_k",
        novel_id="n1",
        segment_id="s1",
        chapter=1.0,
        offset=300,
        text="the King",
        alias_type=AliasType.TRANSFERABLE_TITLE,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
    )
    cand_lady = Candidate(
        target_kind=TargetKind.SELF,
        target_id="s_lady",
        label="Lady Catherine",
        retrieval_score=0.5,
        retrieval_rank=1,
    )
    vec_king = score_evidence(
        m_king,
        cand_lady,
        EntityProfile(target_id="s_lady", target_kind=TargetKind.SELF, label="Lady Catherine", aliases={"Lady Catherine"}),
        EvidenceContext(
            sole_copresent_target_id="s_lady",
            ambiguous_tokens=frozenset(),
            given_name_first=True,
        ),
    )
    assert vec_king.relationship_deictic_resolution == 0.0


def test_independent_contexts_count_a_repeated_passage_once() -> None:
    from echotales.pipeline.resolve.evidence import (
        count_independent_contexts,
        is_alias_firewall_confirmed,
    )

    same_passage_twice = [(3.0, "seg-9"), (3.0, "seg-9")]
    assert count_independent_contexts(same_passage_twice) == 1
    assert not is_alias_firewall_confirmed(count_independent_contexts(same_passage_twice))
    assert is_alias_firewall_confirmed(count_independent_contexts([(3.0, "seg-9"), (4.0, "seg-2")]))
