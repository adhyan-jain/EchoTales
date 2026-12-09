"""Tests for E3 attributed claim inference and E4 fair LLM-only baseline."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    AssertedBy,
    BlockType,
    EventType,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    AliasBinding,
    Block,
    Chapter,
    DiscoursePosition,
    Relation,
    Self,
)
from echotales.core.state import StateResolver
from echotales.core.store import Store
from echotales.pipeline.eval.baseline_e4 import answer_probe_e4, build_running_roster_e4
from echotales.pipeline.knowledge.claims import (
    ChapterClaimsOut,
    ExtractedClaim,
    ExtractedRelation,
    StateProbeAnswerOut,
    answer_probe_e3,
    extract_claims_for_novel,
)
from echotales.pipeline.llm.base import LLMResult


class _FakeClient:
    """Deterministic fake client keyed by substring triggers in prompts."""

    model_id = "fake-local-8b"

    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.calls: list[str] = []

    def complete(self, _task, prompt: str, schema: type, **_kwargs):  # type: ignore[no-untyped-def]
        self.calls.append(prompt)
        for matcher, value in self._responses:
            if isinstance(matcher, str) and matcher in prompt and isinstance(value, schema):
                return LLMResult(
                    value=value,
                    model=self.model_id,
                    tier="local",
                    prompt_tokens=10,
                    completion_tokens=10,
                    latency_ms=1,
                )
        if issubclass(schema, ChapterClaimsOut):
            return LLMResult(
                value=ChapterClaimsOut(),
                model=self.model_id,
                tier="local",
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1,
            )
        if issubclass(schema, StateProbeAnswerOut):
            return LLMResult(
                value=StateProbeAnswerOut(answer="unknown", rationale="stub"),
                model=self.model_id,
                tier="local",
                prompt_tokens=1,
                completion_tokens=1,
                latency_ms=1,
            )
        # Fallback empty instance for E4 schemas
        return LLMResult(
            value=schema(),
            model=self.model_id,
            tier="local",
            prompt_tokens=1,
            completion_tokens=1,
            latency_ms=1,
        )


def _seed_novel() -> Store:
    store = Store(":memory:")
    store.add_novel("n", "Test Novel", "t.epub", "generic")
    for sid, label in (
        ("n:self:alice", "Alice Vance"),
        ("n:self:bob", "Bob Shaw"),
        ("n:self:claire", "Claire Holt"),
    ):
        store.add_self(
            Self(
                id=sid,
                novel_id="n",
                kind=TargetKind.SELF,
                canonical_label=label,
                first_attested_pos=DiscoursePosition(chapter=1),
            )
        )
        store.add_alias_binding(
            "n",
            AliasBinding(
                alias=label,
                alias_type=AliasType.RIGID_NAME,
                target_kind=TargetKind.SELF,
                target_id=sid,
                interval=FuzzyInterval.open_ended(1.0),
                learned_at_pos=DiscoursePosition(chapter=1),
                observer_id=OBSERVER_READER,
            ),
        )
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch 1",
            source_href="c1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text="Alice Vance worked as an apprentice clerk."),
                Block(
                    index=1,
                    block_type=BlockType.PROSE,
                    text="Bob Shaw told Alice Vance that Claire Holt stole the ledger.",
                ),
            ],
        )
    )
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=2.0,
            title="Ch 2",
            source_href="c2.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text="Alice Vance was promoted to senior magistrate."),
                Block(
                    index=1,
                    block_type=BlockType.PROSE,
                    text="An audited letter proved Claire Holt had never touched the ledger and Bob Shaw lied.",
                ),
            ],
        )
    )
    store.conn.commit()
    return store


def test_quote_grounding_rejects_hallucinations_and_tracks_transition_retraction_observer() -> None:
    store = _seed_novel()
    ch1_out = ChapterClaimsOut(
        relations=[
            ExtractedRelation(
                subject="Alice Vance",
                relation_type="acquaintance",
                object="Bob Shaw",
                observer="Alice Vance",
                truth_status="TRUE",
                quote="Bob Shaw told Alice Vance",
                block=1,
            ),
            # Hallucinated quote must be dropped deterministically.
            ExtractedRelation(
                subject="Alice Vance",
                relation_type="sibling",
                object="Claire Holt",
                observer="reader",
                truth_status="TRUE",
                quote="completely invented quote not in chapter",
                block=0,
            ),
        ],
        claims=[
            ExtractedClaim(
                subject="Alice Vance",
                key="role",
                value="apprentice clerk",
                observer="reader",
                truth_status="TRUE",
                is_transition=True,
                quote="worked as an apprentice clerk",
                block=0,
            ),
            # False slander told specifically to Alice Vance (Claire was absent!)
            ExtractedClaim(
                subject="Claire Holt",
                key="ledger_theft",
                value="stole the ledger",
                observer="Alice Vance",
                truth_status="CLAIMED",
                quote="Claire Holt stole the ledger",
                block=1,
            ),
            # Unquoted hallucinated claim must be rejected.
            ExtractedClaim(
                subject="Bob Shaw",
                key="role",
                value="king",
                observer="reader",
                truth_status="TRUE",
                quote="does not exist",
                block=1,
            ),
        ],
        witnesses_present=["Alice Vance", "Bob Shaw"],
    )
    ch2_out = ChapterClaimsOut(
        claims=[
            ExtractedClaim(
                subject="Alice Vance",
                key="role",
                value="senior magistrate",
                observer="reader",
                truth_status="TRUE",
                is_transition=True,
                quote="promoted to senior magistrate",
                block=0,
            ),
            ExtractedClaim(
                subject="Claire Holt",
                key="ledger_theft",
                value="cleared of ledger theft; Bob Shaw lied",
                observer="Alice Vance",
                truth_status="TRUE",
                contradicts_earlier=True,
                retracted_claim_hint="stole the ledger",
                quote="Claire Holt had never touched the ledger and Bob Shaw lied",
                block=1,
            ),
        ],
        witnesses_present=["Alice Vance"],
    )
    client = _FakeClient(
        [
            ("apprentice clerk", ch1_out),
            ("promoted to senior magistrate", ch2_out),
        ]
    )
    rep = extract_claims_for_novel(store, client, "n")
    assert rep.rejected_quote == 2
    assert rep.retracted == 1

    resolver = StateResolver(store, "n")
    # 1. Story-time role transition (`NN5` interval end, NOT retracted):
    early_alice = resolver.state_of("n:self:alice", position=1.0, knowledge_pos=DiscoursePosition(chapter=1))
    late_alice = resolver.state_of("n:self:alice", position=2.0, knowledge_pos=DiscoursePosition(chapter=2))
    assert early_alice.attributes.get("role") == "apprentice clerk"
    assert late_alice.attributes.get("role") == "senior magistrate"

    # 2. Pre-retraction vs post-retraction on Claire's accusation:
    before_audit = resolver.state_of(
        "n:self:claire",
        position=1.0,
        knowledge_pos=DiscoursePosition(chapter=1),
        observer_id="n:self:alice",
    )
    after_audit = resolver.state_of(
        "n:self:claire",
        position=2.0,
        knowledge_pos=DiscoursePosition(chapter=2),
        observer_id="n:self:alice",
    )
    assert before_audit.attributes.get("ledger_theft") == "stole the ledger"
    assert after_audit.attributes.get("ledger_theft") == "cleared of ledger theft; Bob Shaw lied"

    # Check raw store row was genuinely retracted (`retracted_chapter == 2`), not deleted:
    claire_attrs = store.get_attributes(TargetKind.SELF, "n:self:claire")
    retracted_rows = [a for a in claire_attrs if a.retracted_at is not None]
    assert len(retracted_rows) == 1
    assert retracted_rows[0].truth_status is TruthStatus.FALSE
    assert retracted_rows[0].retracted_at == DiscoursePosition(chapter=2)
    events = store.conn.execute(
        "SELECT COUNT(*) FROM resolution_event WHERE type=?", (EventType.RETRACT.value,)
    ).fetchone()[0]
    assert events >= 1

    # 3. Observer scoping: Claire NEVER observed Alice's relation to Bob Shaw at ch1.
    claire_view_alice = resolver.state_of(
        "n:self:alice",
        position=1.0,
        knowledge_pos=DiscoursePosition(chapter=1),
        observer_id="n:self:claire",
    )
    alice_view_alice = resolver.state_of(
        "n:self:alice",
        position=1.0,
        knowledge_pos=DiscoursePosition(chapter=1),
        observer_id="n:self:alice",
    )
    assert claire_view_alice.relationships == []
    assert ("acquaintance", "n:self:bob") in alice_view_alice.relationships


def test_e4_roster_and_bm25_respect_chapter_bound() -> None:
    store = _seed_novel()
    client = _FakeClient([])
    roster = build_running_roster_e4(store, client, "n", max_chapter=1.0)
    assert roster.last_chapter == 1.0
    ans = answer_probe_e4(
        store,
        client,
        "n",
        question="What is Alice Vance's role?",
        query_chapter=1.0,
        roster=roster,
    )
    # Chapter 2 text must NEVER appear inside E4's prompt when querying chapter 1.
    assert client.calls
    assert "senior magistrate" not in client.calls[-1]
    assert isinstance(ans.answer, str)


def test_answer_probe_e3_observer_and_chapter_gating() -> None:
    store = _seed_novel()
    ch1_out = ChapterClaimsOut(
        relations=[
            ExtractedRelation(
                subject="Alice Vance",
                relation_type="acquaintance",
                object="Bob Shaw",
                observer="Alice Vance",
                truth_status="TRUE",
                quote="Bob Shaw told Alice Vance",
                block=1,
            ),
        ],
        claims=[
            ExtractedClaim(
                subject="Alice Vance",
                key="role",
                value="apprentice clerk",
                observer="reader",
                truth_status="TRUE",
                is_transition=True,
                quote="worked as an apprentice clerk",
                block=0,
            ),
            ExtractedClaim(
                subject="Claire Holt",
                key="ledger_theft",
                value="stole the ledger",
                observer="Alice Vance",
                truth_status="CLAIMED",
                quote="Claire Holt stole the ledger",
                block=1,
            ),
        ],
        witnesses_present=["Alice Vance", "Bob Shaw"],
    )
    ch2_out = ChapterClaimsOut(
        claims=[
            ExtractedClaim(
                subject="Alice Vance",
                key="role",
                value="senior magistrate",
                observer="reader",
                truth_status="TRUE",
                is_transition=True,
                quote="promoted to senior magistrate",
                block=0,
            ),
            ExtractedClaim(
                subject="Claire Holt",
                key="ledger_theft",
                value="cleared of ledger theft; Bob Shaw lied",
                observer="Alice Vance",
                truth_status="TRUE",
                contradicts_earlier=True,
                retracted_claim_hint="stole the ledger",
                quote="Claire Holt had never touched the ledger and Bob Shaw lied",
                block=1,
            ),
        ],
        witnesses_present=["Alice Vance"],
    )
    ingest_client = _FakeClient(
        [
            ("apprentice clerk", ch1_out),
            ("promoted to senior magistrate", ch2_out),
        ]
    )
    extract_claims_for_novel(store, ingest_client, "n")

    probe_client = _FakeClient([])
    ans_claire = answer_probe_e3(
        store,
        probe_client,
        "n",
        question="Does Claire Holt know about Alice's conversation with Bob Shaw?",
        query_chapter=1.0,
        observer_name="Claire Holt",
        focus_entities=["Alice Vance", "Bob Shaw"],
    )
    assert isinstance(ans_claire.answer, str)
    assert "NO observed facts" in probe_client.calls[-1]
    assert "acquaintance -> Bob Shaw" not in probe_client.calls[-1]

    answer_probe_e3(
        store,
        probe_client,
        "n",
        question="What does Alice Vance think of Claire Holt's role in the ledger theft?",
        query_chapter=2.0,
        observer_name="Alice Vance",
        focus_entities=["Claire Holt", "Alice Vance"],
    )
    assert "RETRACTED@2" in probe_client.calls[-1]
    assert "senior magistrate" in probe_client.calls[-1]


def test_store_set_relation_interval_and_retract_relation() -> None:
    store = _seed_novel()
    rel_id = store.add_relation(
        "n",
        Relation(
            src_self="n:self:alice",
            dst_self="n:self:bob",
            type="ally",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
        ),
    )
    assert rel_id > 0

    store.set_relation_interval(
        rel_id,
        FuzzyInterval(from_lb=1.0, from_ub=1.0, to_lb=2.0, to_ub=2.0),
    )
    rows = store.get_relations("n:self:alice")
    assert len(rows) == 1
    assert rows[0].source_row_id == rel_id
    assert rows[0].interval.to_ub == 2.0
    assert rows[0].retracted_at is None

    store.retract_relation(rel_id, DiscoursePosition(chapter=3, offset=4))
    rows_after = store.get_relations("n:self:alice")
    assert rows_after[0].truth_status is TruthStatus.FALSE
    assert rows_after[0].retracted_at == DiscoursePosition(chapter=3, offset=4)


def test_resolve_entity_id_rejects_pronouns_inside_word_substrings() -> None:
    from echotales.pipeline.knowledge.claims import _resolve_entity_id

    by_id: dict[str, Self] = {}
    name_map = {
        "underclothes": "n:item:underclothes",
        "mr. darcy": "n:self:darcy",
        "elizabeth bennet": "n:self:elizabeth",
    }
    assert _resolve_entity_id("he", by_id, name_map) is None
    assert _resolve_entity_id("she", by_id, name_map) is None
    assert _resolve_entity_id("underclothes", by_id, name_map) == "n:item:underclothes"
    assert _resolve_entity_id("Darcy", by_id, name_map) == "n:self:darcy"
    assert _resolve_entity_id("Elizabeth", by_id, name_map) == "n:self:elizabeth"


def test_extract_and_e4_handle_llm_parse_error_gracefully() -> None:
    from echotales.pipeline.llm.base import LLMParseError

    class BrokenClient:
        def complete(self, *args, **kwargs):
            raise LLMParseError("truncated JSON")

    store = _seed_novel()
    client = BrokenClient()

    rep = extract_claims_for_novel(store, client, "n", force=True)
    assert rep.chapters == 2
    assert rep.windows == 2
    assert rep.relations_added == 0
    assert rep.claims_added == 0

    roster = build_running_roster_e4(store, client, "n", max_chapter=1.0, force=True)
    assert roster.last_chapter == 1.0
    assert roster.entities == {}

    ans3 = answer_probe_e3(store, client, "n", question="Where is Alice?", query_chapter=1.0)
    assert ans3.answer == "Unknown"
    ans4 = answer_probe_e4(store, client, "n", question="Where is Alice?", query_chapter=1.0, roster=roster)
    assert ans4.answer == "Unknown"


def test_character_identity_claim_stays_claimed_and_surfaces_in_context() -> None:
    from echotales.pipeline.knowledge.claims import (
        ChapterClaimsOut,
        ExtractedClaim,
        format_epistemic_context,
    )

    store = _seed_novel()

    class ClaimStubClient:
        def complete(self, req, schema, **kwargs):
            class _Res:
                def __init__(self, v):
                    self.value = v
            if schema is ChapterClaimsOut:
                return _Res(
                    ChapterClaimsOut(
                        witnesses_present=["Alice Vance"],
                        claims=[
                            ExtractedClaim(
                                subject="Alice Vance",
                                key="claimed_identity",
                                value="Lord Fang",
                                quote="worked as an apprentice clerk",
                                observer="Alice Vance",
                                truth_status="TRUE",
                                block=0,
                            )
                        ],
                    )
                )
            return _Res(schema(rationale="ok", answer="claimed"))

    client = ClaimStubClient()
    extract_claims_for_novel(store, client, "n", chapters=[1.0], force=True)
    ctx = format_epistemic_context(store, "n", query_chapter=1.0, observer_name="reader", focus_entities=["Alice Vance"])
    assert "Unconfirmed character claims:" in ctx
    assert "claimed_identity=Lord Fang" in ctx


def test_truth_maintenance_cascade_and_office_speaker_integration() -> None:
    from echotales.core.enums import (
        AliasType,
        AssertedBy,
        EntityStatus,
        ReferenceMode,
        ResolutionMethod,
        SpanType,
        TargetKind,
        TruthStatus,
    )
    from echotales.core.interval import FuzzyInterval
    from echotales.core.models import (
        AliasBinding,
        Attribute,
        Mention,
        Office,
        OfficeOccupancy,
        Relation,
    )
    from echotales.core.state import StateResolver
    from echotales.pipeline.eval.calibrate import (
        CalibrationSample,
        brier_score,
        expected_calibration_error,
        risk_coverage_curve,
    )
    from echotales.pipeline.resolve.contradiction import retract_with_truth_maintenance
    from echotales.pipeline.speakers.runner import attribute_novel

    store = _seed_novel()
    nid = "n"
    store.add_alias_binding(
        nid,
        AliasBinding(
            alias="Lord Fang",
            alias_type=AliasType.TRANSFERABLE_TITLE,
            target_kind=TargetKind.SELF,
            target_id="n:self:alice",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader",
        ),
    )
    store.add_mentions(
        [
            Mention(
                id="n:1:m_lf",
                novel_id=nid,
                segment_id="n:seg1",
                chapter=1.0,
                offset=0,
                text="Lord Fang",
                alias_type=AliasType.TRANSFERABLE_TITLE,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                method=ResolutionMethod.SCORED,
            )
        ]
    )
    # Dependent attribute referencing "Lord Fang" vs unrelated valid attribute
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="n:self:alice",
            key="title_alias",
            value="First Supreme Elder",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader",
            asserted_by=AssertedBy.INFERENCE,
            truth_status=TruthStatus.TRUE,
            evidence="called Lord Fang in courtyard",
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF,
            target_id="n:self:alice",
            key="occupation",
            value="clerk",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader",
            asserted_by=AssertedBy.NARRATOR,
            truth_status=TruthStatus.TRUE,
            evidence="Alice Vance worked as a clerk",
        ),
    )
    store.add_relation(
        nid,
        Relation(
            src_self="n:self:alice",
            dst_self="n:self:bob",
            type="patron_of",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader",
            asserted_by=AssertedBy.INFERENCE,
            truth_status=TruthStatus.TRUE,
            evidence="Lord Fang sponsored Bob Shaw",
        ),
    )
    # Office + provisional speaker test
    store.add_office(Office(id="n:off:elder", novel_id=nid, name="First Supreme Elder", name_norm="first supreme elder"))
    store.add_office_occupancy(
        OfficeOccupancy(
            id="n:occ:elder1",
            office_id="n:off:elder",
            novel_id=nid,
            holder_self_id="n:self:bob",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            evidence="elder appointment",
        )
    )
    store.conn.execute("UPDATE self_entity SET status=? WHERE id=?", (EntityStatus.PROVISIONAL.value, "n:self:bob"))
    store.conn.commit()

    rep = retract_with_truth_maintenance(
        store, nid, "n:self:alice", "Lord Fang", DiscoursePosition(chapter=2), other_target_id="n:self:bob"
    )
    assert rep.aliases_retracted == 1
    assert rep.mentions_cleared == 1
    assert rep.attributes_retracted == 1
    assert rep.relations_retracted == 1
    assert rep.cannot_links_added == 1

    # Unrelated valid knowledge ("occupation=clerk") survives; pre-retraction ch1 history remains intact
    res = StateResolver(store, nid)
    st1 = res.state_of("n:self:alice", position=1.0)
    st2 = res.state_of("n:self:alice", position=2.0)
    assert st1.attributes.get("occupation") == "clerk"
    assert st2.attributes.get("occupation") == "clerk"
    assert "title_alias" in st1.attributes
    assert "title_alias" not in st2.attributes

    # Verify calibration metrics
    samples = [
        CalibrationSample(probability=0.9, is_correct=True),
        CalibrationSample(probability=0.8, is_correct=True),
        CalibrationSample(probability=0.2, is_correct=False),
    ]
    assert 0.0 <= brier_score(samples) <= 0.1
    assert 0.0 <= expected_calibration_error(samples, n_bins=5) <= 0.25
    rc = risk_coverage_curve(samples, thresholds=(0.5, 0.85))
    assert rc[0]["accuracy"] == 1.0 and rc[1]["coverage"] < 0.5
    # Touch attribute_novel on office-equipped store cleanly
    sp_rep = attribute_novel(nid, store)
    assert sp_rep.chapters == 2
