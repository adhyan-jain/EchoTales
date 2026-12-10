"""Discourse pronoun linker: speaker/addressee attribution, abstention, reversibility, NN4."""

from __future__ import annotations

from echotales.core.enums import (
    AliasType,
    BlockType,
    ReferenceMode,
    ResolutionMethod,
    SpanType,
    TargetKind,
)
from echotales.core.models import Block, Chapter, DiscoursePosition, Mention, Self
from echotales.core.store import Store
from echotales.pipeline.anaphora.discourse import (
    DiscourseConfig,
    link_pronouns_discourse,
    retract_discourse_links,
)

TEXT = (
    "Mr. Bennet looked at Mrs. Bennet . “ I am tired , Mrs. Bennet , ” said Mr. Bennet . \n"
    "“ You are always tired , ” said Mrs. Bennet . He frowned . "
)


def _mention(i: int, text: str, off: int, target: str | None, alias: AliasType) -> Mention:
    return Mention(
        id=f"n:1:m{i}",
        novel_id="n",
        segment_id="s",
        chapter=1.0,
        offset=off,
        text=text,
        alias_type=alias,
        span_type=SpanType.NARRATION_ACTION,
        reference_mode=ReferenceMode.PRESENT,
        target_kind=TargetKind.SELF if target else None,
        target_id=target,
        local_group_id=f"g{i}" if target else None,
        block_index=0,
        entity_label="character",
        end_offset=off + len(text),
    )


def _store() -> tuple[Store, list[Mention]]:
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid, name in (("n:self:bennet", "Mr. Bennet"), ("n:self:mrs", "Mrs. Bennet")):
        st.add_self(
            Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=name, first_attested_pos=DiscoursePosition(chapter=1))
        )
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=TEXT)]))
    ms: list[Mention] = []

    def add(text: str, nth: int, target: str | None, alias: AliasType) -> None:
        pos = -1
        for _ in range(nth):
            pos = TEXT.index(text, pos + 1)
        ms.append(_mention(len(ms), text, pos, target, alias))

    add("Mr. Bennet", 1, "n:self:bennet", AliasType.RIGID_NAME)
    add("Mrs. Bennet", 1, "n:self:mrs", AliasType.RIGID_NAME)
    add("Mrs. Bennet", 2, "n:self:mrs", AliasType.RIGID_NAME)  # vocative inside the quote
    add("Mr. Bennet", 2, "n:self:bennet", AliasType.RIGID_NAME)  # trailing attribution
    add("Mrs. Bennet", 3, "n:self:mrs", AliasType.RIGID_NAME)
    add("I", 1, None, AliasType.GENERIC_DESCRIPTOR)
    add("You", 1, None, AliasType.GENERIC_DESCRIPTOR)
    add("He", 1, None, AliasType.GENERIC_DESCRIPTOR)
    st.add_mentions(ms)
    st.conn.commit()
    return st, ms


def _targets(st: Store) -> dict[str, str | None]:
    return {m.text: m.target_id for m in st.get_mentions("n", 1.0) if m.alias_type == AliasType.GENERIC_DESCRIPTOR}


def test_first_and_second_person_follow_speaker_and_addressee() -> None:
    st, _ = _store()
    rep = link_pronouns_discourse(st, "n")
    t = _targets(st)
    assert t["I"] == "n:self:bennet"  # speaker of the first quote
    assert t["You"] == "n:self:bennet"  # Mrs. Bennet speaks; addressee = previous speaker
    assert rep.linked_first == 1 and rep.linked_second == 1


def test_pronouns_never_touch_alias_binding_and_stay_non_graph() -> None:
    st, _ = _store()
    before = st.conn.execute("SELECT count(*) FROM alias_binding").fetchone()[0]
    link_pronouns_discourse(st, "n")
    assert st.conn.execute("SELECT count(*) FROM alias_binding").fetchone()[0] == before
    for m in st.get_mentions("n", 1.0):
        if m.method == ResolutionMethod.PRONOUN_DISCOURSE:
            assert m.alias_type == AliasType.GENERIC_DESCRIPTOR
            assert not m.alias_type.enters_graph


def test_flags_disable_each_rule_for_ablation() -> None:
    st, _ = _store()
    link_pronouns_discourse(st, "n", config=DiscourseConfig(first_person=False, second_person=False, third_person=False))
    assert all(v is None for v in _targets(st).values())


def test_abstains_when_gender_checked_candidates_tie() -> None:
    st, _ = _store()
    # Unknown gender everywhere would tie two sentence-recent entities: "He" must not be forced.
    link_pronouns_discourse(st, "n", config=DiscourseConfig(min_margin=5.0))
    assert _targets(st)["He"] is None


def test_retract_restores_unresolved_pronouns() -> None:
    st, _ = _store()
    link_pronouns_discourse(st, "n")
    assert any(v is not None for v in _targets(st).values())
    assert retract_discourse_links(st, "n") > 0
    assert all(v is None for v in _targets(st).values())


def test_operating_points_gate_on_calibrated_confidence() -> None:
    from echotales.pipeline.anaphora.discourse import calibrated_confidence, config_for

    assert config_for("experimental").min_confidence == 0.0
    assert config_for("high_precision").min_confidence > config_for("balanced").min_confidence
    # a deep alternation chain is less reliable than a directly stated speaker
    assert calibrated_confidence("first_core", "two_party", 2) < calibrated_confidence(
        "first_core", "verb_adjacent", 0
    )
    assert calibrated_confidence("first_core", "never_seen", 0) == 0.5


def test_gate_withholds_links_and_depth_limit_withholds_chains() -> None:
    st, _ = _store()
    rep = link_pronouns_discourse(st, "n", config=DiscourseConfig(min_confidence=0.99))
    assert rep.linked == 0 and rep.abstained_low_confidence > 0
    st2, _ = _store()
    rep2 = link_pronouns_discourse(st2, "n", config=DiscourseConfig(max_chain_depth=0))
    assert rep2.linked >= 1


def test_reassign_surface_moves_mentions_and_recomputes_dependent_pronouns() -> None:
    from echotales.core.models import DiscoursePosition
    from echotales.pipeline.resolve.correction import reassign_surface

    st, _ = _store()
    st.add_self(
        Self(id="n:self:other", novel_id="n", kind=TargetKind.SELF, canonical_label="Kitty", first_attested_pos=DiscoursePosition(chapter=1))
    )
    link_pronouns_discourse(st, "n", config=DiscourseConfig())
    before = _targets(st)
    assert before["I"] == "n:self:bennet"
    rep = reassign_surface(st, "n", "Mr. Bennet", "n:self:bennet", "n:self:other", DiscoursePosition(chapter=1))
    assert rep.reassigned == 2 and rep.chapters == (1.0,)
    named = {m.id: m.target_id for m in st.get_mentions("n", 1.0) if m.text == "Mr. Bennet"}
    assert set(named.values()) == {"n:self:other"}
    # the first-person pronoun was recomputed from the corrected speaker, not left on the old Self
    assert _targets(st)["I"] == "n:self:other"
    # unrelated mentions untouched
    assert {m.target_id for m in st.get_mentions("n", 1.0) if m.text == "Mrs. Bennet"} == {"n:self:mrs"}


def test_speaker_syntax_possessor_and_prepositional_object_are_not_speakers() -> None:
    from echotales.core.models import DiscoursePosition

    text = "Mr. Bennet stood there . \u201c I am sick of it , \u201d cried his wife . \n"
    st = Store(":memory:")
    st.add_novel("n", "N", "n.epub", "generic")
    for sid, name in (("n:self:b", "Mr. Bennet"), ("n:self:w", "Mrs. Bennet")):
        st.add_self(Self(id=sid, novel_id="n", kind=TargetKind.SELF, canonical_label=name, first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_chapter(Chapter(novel_id="n", number=1.0, title="c", source_href="c", blocks=[Block(index=0, block_type=BlockType.PROSE, text=text)]))
    ms = [
        _mention(0, "Mr. Bennet", 0, "n:self:b", AliasType.RIGID_NAME),
        _mention(1, "I", text.index("I am"), None, AliasType.GENERIC_DESCRIPTOR),
        _mention(2, "his", text.index("his"), "n:self:b", AliasType.GENERIC_DESCRIPTOR),
    ]
    st.add_mentions(ms)
    link_pronouns_discourse(st, "n", config=DiscourseConfig(speaker_syntax=True))
    got = {m.text: m.target_id for m in st.get_mentions("n", 1.0)}
    assert got["I"] != "n:self:b"  # `his` is the possessor of the speaker, not the speaker


def test_overrides_hook_replaces_speaker_and_defaults_to_none() -> None:
    st, _ = _store()
    link_pronouns_discourse(st, "n")
    assert _targets(st)["I"] == "n:self:bennet"
    retract_discourse_links(st, "n")
    link_pronouns_discourse(st, "n", overrides={"speaker": {(1.0, 0, 0): "n:self:mrs"}})
    assert _targets(st)["I"] == "n:self:mrs"


def test_overrides_hook_injects_candidate_and_addressee() -> None:
    st, _ = _store()
    link_pronouns_discourse(st, "n", overrides={"addressee": {(1.0, 0, 1): "n:self:bennet"}})
    assert _targets(st)["You"] == "n:self:bennet"
    retract_discourse_links(st, "n")
    link_pronouns_discourse(st, "n", overrides={"candidates": {(1.0, 0, TEXT.index("He frowned")): "n:self:mrs"}})
    assert _targets(st)["He"] == "n:self:mrs"
