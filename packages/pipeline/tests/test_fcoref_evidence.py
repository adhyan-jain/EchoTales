"""Tests for E1 local coreference evidence adapter (NN1, NN4, NN9 invariants)."""

from __future__ import annotations

from collections.abc import Sequence

from echotales.core.enums import (
    OBSERVER_READER,
    AliasType,
    BlockType,
    Canonicity,
    ReferenceMode,
    ResolutionMethod,
    SegmentType,
    SpanType,
    TargetKind,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    MAIN_TIMELINE,
    AliasBinding,
    Block,
    Chapter,
    DiscoursePosition,
    Mention,
    NarrativeSegment,
    Self,
)
from echotales.core.store import Store
from echotales.pipeline.anaphora.fcoref_evidence import (
    FCorefReport,
    apply_coref_evidence,
    classify_coref_span,
)


class _StubPredictor:
    """Deterministic fake local coref predictor for offline unit tests."""

    def __init__(self, clusters_by_text: dict[str, list[list[tuple[int, int]]]]) -> None:
        self._map = clusters_by_text

    def predict_clusters(self, texts: Sequence[str]) -> list[list[list[tuple[int, int]]]]:
        return [self._map.get(t, []) for t in texts]


def _setup_store() -> Store:
    store = Store(":memory:")
    store.add_novel("n", "Novel", "n.epub", "generic")
    store.add_self(
        Self(
            id="n:self:alice",
            novel_id="n",
            kind=TargetKind.SELF,
            canonical_label="Alice Vance",
            first_attested_pos=DiscoursePosition(chapter=1),
        )
    )
    store.add_self(
        Self(
            id="n:self:bob",
            novel_id="n",
            kind=TargetKind.SELF,
            canonical_label="Bob Shaw",
            first_attested_pos=DiscoursePosition(chapter=1),
        )
    )
    store.add_alias_binding(
        "n",
        AliasBinding(
            alias="Alice Vance",
            alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF,
            target_id="n:self:alice",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.add_alias_binding(
        "n",
        AliasBinding(
            alias="Bob Shaw",
            alias_type=AliasType.RIGID_NAME,
            target_kind=TargetKind.SELF,
            target_id="n:self:bob",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        ),
    )
    store.conn.commit()
    return store


def test_classify_coref_span_never_allows_pronoun_or_nominal_into_graph() -> None:
    for surf in ("He", "he", "She", "she", "I", "me", "my", "the gentleman", "a young lady", "the artist"):
        res = classify_coref_span(surf)
        assert res is not None, f"expected span kind for {surf!r}"
        _kind, alias_type = res
        assert not alias_type.enters_graph, f"NN4 violation: {surf!r} classified as {alias_type}"
    for reject in ("they", "them", "it", "itself", "both sisters", "five soldiers", "his father", "her brother", "the two"):
        assert classify_coref_span(reject) is None


def test_attaches_pronoun_and_nominal_without_polluting_alias_binding() -> None:
    store = _setup_store()
    b0 = "Alice Vance entered the study."
    b1 = "She closed the door while the young woman thought."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text=b0),
                Block(index=1, block_type=BlockType.PROSE, text=b1),
            ],
        )
    )
    store.add_segments(
        [
            NarrativeSegment(
                id="seg0",
                novel_id="n",
                chapter_from=1.0,
                offset_from=0,
                chapter_to=1.0,
                offset_to=1,
                timeline_id=MAIN_TIMELINE,
                story_seq_from=1.0,
                story_seq_to=2.0,
                segment_type=SegmentType.MAIN,
                canonicity=Canonicity.CANONICAL,
            )
        ]
    )
    store.add_mentions(
        [
            Mention(
                id="m0",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=0,
                block_index=0,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g:alice",
                method=ResolutionMethod.GAZETTEER_EXACT,
                entity_label="character",
            )
        ]
    )
    store.conn.commit()

    full = f"{b0}\n\n{b1}"
    alice_span = (0, len("Alice Vance"))
    she_start = len(b0) + 2
    she_span = (she_start, she_start + len("She"))
    nom_start = full.index("the young woman")
    nom_span = (nom_start, nom_start + len("the young woman"))

    pred = _StubPredictor({full: [[alice_span, she_span, nom_span]]})
    rep: FCorefReport = apply_coref_evidence(store, "n", predictor=pred)
    assert rep.added == 2
    assert rep.declined_conflicts == 0

    mentions = store.get_mentions("n", 1.0)
    added = [m for m in mentions if m.detector == "fcoref"]
    assert {m.text for m in added} == {"She", "the young woman"}
    assert all(m.target_id == "n:self:alice" for m in added)
    assert all(not m.alias_type.enters_graph for m in added)
    # Capitalized "She" is offset=0 in block 1, not shifted by block 0.
    she_m = next(m for m in added if m.text == "She")
    assert she_m.block_index == 1 and she_m.offset == 0

    # NN4: neither "She" nor "the young woman" may appear in alias_binding.
    aliases = {b.alias for b in store.get_aliases_for(TargetKind.SELF, "n:self:alice")}
    assert aliases == {"Alice Vance"}


def test_nn9_conflict_policy_declines_mixed_entity_cluster() -> None:
    store = _setup_store()
    b0 = "Alice Vance met Bob Shaw. They talked; he nodded."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text=b0)],
        )
    )
    store.add_mentions(
        [
            Mention(
                id="m0",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=0,
                block_index=0,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            ),
            Mention(
                id="m1",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=b0.index("Bob Shaw"),
                block_index=0,
                text="Bob Shaw",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:bob",
                local_group_id="g1",
                method=ResolutionMethod.GAZETTEER_EXACT,
            ),
        ]
    )
    store.conn.commit()

    he_i = b0.rindex("he")
    pred = _StubPredictor(
        {
            b0: [
                [
                    (0, len("Alice Vance")),
                    (b0.index("Bob Shaw"), b0.index("Bob Shaw") + len("Bob Shaw")),
                    (he_i, he_i + 2),
                ]
            ]
        }
    )
    rep = apply_coref_evidence(store, "n", predictor=pred, conflict_policy="decline")
    assert rep.added == 0
    assert rep.declined_conflicts == 1
    assert len(store.all_selves("n")) == 2


def test_respects_timeline_layer_boundary() -> None:
    store = _setup_store()
    b0 = "Alice Vance opened her notebook."
    b1 = "She walked inside the dream."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text=b0),
                Block(index=1, block_type=BlockType.PROSE, text=b1),
            ],
        )
    )
    store.add_segments(
        [
            NarrativeSegment(
                id="seg_main",
                novel_id="n",
                chapter_from=1.0,
                offset_from=0,
                chapter_to=1.0,
                offset_to=0,
                timeline_id=MAIN_TIMELINE,
                story_seq_from=1.0,
                story_seq_to=1.0,
                segment_type=SegmentType.MAIN,
                canonicity=Canonicity.CANONICAL,
            ),
            NarrativeSegment(
                id="seg_dream",
                novel_id="n",
                chapter_from=1.0,
                offset_from=1,
                chapter_to=1.0,
                offset_to=1,
                timeline_id="dream-1",
                story_seq_from=1.5,
                story_seq_to=1.5,
                segment_type=SegmentType.DREAM_OTHER,
                canonicity=Canonicity.CANONICAL,
            ),
        ]
    )
    store.add_mentions(
        [
            Mention(
                id="m0",
                novel_id="n",
                segment_id="seg_main",
                chapter=1.0,
                offset=0,
                block_index=0,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            )
        ]
    )
    store.conn.commit()
    full = f"{b0}\n\n{b1}"
    she_i = len(b0) + 2
    pred = _StubPredictor({full: [[(0, len("Alice Vance")), (she_i, she_i + 3)]]})
    rep = apply_coref_evidence(store, "n", predictor=pred)
    assert rep.added == 0
    assert rep.skipped_layer_boundary == 1


def test_long_chapter_chunking_preserves_block_offsets() -> None:
    store = _setup_store()
    filler = "A quiet hall stretched on. " * 460  # >12k chars in block 0
    tail = "Alice Vance paused; she listened."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text=filler),
                Block(index=1, block_type=BlockType.PROSE, text=tail),
            ],
        )
    )
    store.add_mentions(
        [
            Mention(
                id="m0",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=0,
                block_index=1,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            )
        ]
    )
    store.conn.commit()
    she_i = tail.index("she")
    pred = _StubPredictor({tail: [[(0, len("Alice Vance")), (she_i, she_i + 3)]]})
    rep = apply_coref_evidence(store, "n", predictor=pred)
    assert rep.added == 1
    added = next(m for m in store.get_mentions("n", 1.0) if m.detector == "fcoref")
    assert added.block_index == 1
    assert added.offset == she_i


def test_precision_guards_reject_possessive_anchors_1sg_mixed_gender_and_far_spans() -> None:
    store = _setup_store()
    # 1. Possessive modifier "Alice's brother" must NOT match anchor "Alice Vance"
    # 2. Mixed-gender cluster ("Mrs. Vance", "she", "he") must be declined
    # 3. 1sg pronouns ("I", "my") are excluded by default allow_modes
    # 4. Far spans beyond max_anchor_distance must be skipped
    b0 = "Alice Vance's brother paused. Mrs. Alice Vance said I think he and she met."
    b1 = ("Words drifted softly. " * 90) + "She nodded."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[
                Block(index=0, block_type=BlockType.PROSE, text=b0),
                Block(index=1, block_type=BlockType.PROSE, text=b1),
            ],
        )
    )
    store.add_segments(
        [
            NarrativeSegment(
                id="seg0",
                novel_id="n",
                chapter_from=1.0,
                offset_from=0,
                chapter_to=1.0,
                offset_to=1,
                timeline_id=MAIN_TIMELINE,
                story_seq_from=1.0,
                story_seq_to=2.0,
                segment_type=SegmentType.MAIN,
                canonicity=Canonicity.CANONICAL,
            )
        ]
    )
    alice_off = b0.index("Mrs. Alice Vance")
    store.add_mentions(
        [
            Mention(
                id="m0",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=0,
                block_index=0,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            ),
            Mention(
                id="m1",
                novel_id="n",
                segment_id="seg0",
                chapter=1.0,
                offset=alice_off,
                block_index=0,
                text="Mrs. Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            ),
        ]
    )
    store.conn.commit()
    full = f"{b0}\n\n{b1}"
    poss_hi = b0.index("'s brother") + len("'s brother")
    i_off = b0.index(" I ") + 1
    he_off = b0.index(" he ") + 1
    she_off = b0.index(" she ") + 1
    far_she = len(b0) + 2 + b1.index("She")
    pred = _StubPredictor(
        {
            full: [
                # Cluster 1: possessive NP anchored only via modifier + pronoun
                [(0, poss_hi), (he_off, he_off + 2)],
                # Cluster 2: mixed-gender / honorific mismatch + 1sg + far span
                [
                    (alice_off, alice_off + len("Mrs. Alice Vance")),
                    (i_off, i_off + 1),
                    (he_off, he_off + 2),
                    (she_off, she_off + 3),
                ],
                # Cluster 3: valid anchor + 1sg (excluded by default) + far "She" (>1500 chars)
                [
                    (alice_off, alice_off + len("Mrs. Alice Vance")),
                    (i_off, i_off + 1),
                    (far_she, far_she + 3),
                ],
            ]
        }
    )
    rep = apply_coref_evidence(store, "n", predictor=pred, max_anchor_distance=100)
    assert rep.added == 0
    assert rep.declined_unanchored == 1
    assert rep.declined_conflicts == 1


def test_apply_coref_resolves_existing_unresolved_mentions_inplace() -> None:
    """Multichannel unresolved pronouns/nominals must be linked in place by E1 rather than skipped as occupied."""
    store = _setup_store()
    text = "Alice Vance opened the door. She smiled warmly."
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch 1",
            source_href="ch1.xhtml",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)],
        )
    )
    store.add_segments(
        [
            NarrativeSegment(
                id="seg1",
                novel_id="n",
                chapter_from=1.0,
                offset_from=0,
                chapter_to=1.0,
                offset_to=1,
                timeline_id=MAIN_TIMELINE,
                story_seq_from=1.0,
                story_seq_to=2.0,
                segment_type=SegmentType.MAIN,
                canonicity=Canonicity.CANONICAL,
            )
        ]
    )
    alice_off = text.index("Alice Vance")
    she_off = text.index("She")
    store.add_mentions(
        [
            Mention(
                id="n:1:m0",
                novel_id="n",
                segment_id="seg1",
                chapter=1.0,
                offset=alice_off,
                text="Alice Vance",
                alias_type=AliasType.RIGID_NAME,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:alice",
                local_group_id="g0",
                method=ResolutionMethod.GAZETTEER_EXACT,
            ),
            Mention(
                id="n:1:m_unres",
                novel_id="n",
                segment_id="seg1",
                chapter=1.0,
                offset=she_off,
                text="She",
                alias_type=AliasType.GENERIC_DESCRIPTOR,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_id=None,
                detector="pronoun",
            ),
        ]
    )
    store.conn.commit()
    pred = _StubPredictor({text: [[(alice_off, alice_off + len("Alice Vance")), (she_off, she_off + 3)]]})
    rep = apply_coref_evidence(store, "n", predictor=pred)
    assert rep.added == 1
    ms = store.get_mentions("n", 1.0)
    assert len(ms) == 2
    by_id = {m.id: m for m in ms}
    assert by_id["n:1:m_unres"].target_id == "n:self:alice"
    assert not by_id["n:1:m_unres"].alias_type.enters_graph


def test_fcoref_skips_relational_deictic_as_sole_anchor() -> None:
    store = Store(":memory:")
    text = "His wife smiled softly. She paused."
    store.add_novel("n", "N", "n.epub", "generic")
    store.add_chapter(
        Chapter(
            novel_id="n",
            number=1.0,
            title="Ch1",
            source_href="c1.xhtml",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)],
        )
    )
    rel_off = text.index("His wife")
    she_off = text.index("She")
    store.add_mentions(
        [
            Mention(
                id="n:1:m0",
                novel_id="n",
                segment_id="seg1",
                chapter=1.0,
                offset=rel_off,
                text="His wife",
                alias_type=AliasType.RELATIONAL_DEICTIC,
                span_type=SpanType.NARRATION_ACTION,
                reference_mode=ReferenceMode.PRESENT,
                target_kind=TargetKind.SELF,
                target_id="n:self:someone",
                method=ResolutionMethod.RELATIONAL_COPRESENCE,
            ),
        ]
    )
    store.conn.commit()
    pred = _StubPredictor({text: [[(rel_off, rel_off + len("His wife")), (she_off, she_off + 3)]]})
    rep = apply_coref_evidence(store, "n", predictor=pred)
    assert rep.added == 0
    assert rep.declined_unanchored == 1
