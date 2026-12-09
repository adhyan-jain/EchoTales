"""Tests for Priority 5 unknown-aware canonical dossiers and temporary visual designs."""

from __future__ import annotations

from echotales.core.enums import (
    OBSERVER_READER,
    AssertedBy,
    AttributeCertainty,
    BlockType,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import (
    Attribute,
    Block,
    Chapter,
    DiscoursePosition,
    Persona,
    Self,
    SelfPersonaBinding,
)
from echotales.core.store import Store
from echotales.pipeline.knowledge.dossier import (
    build_temporary_design,
    dossier_at,
)
from echotales.pipeline.persona.build import build_personas


def test_dossier_separates_established_later_canon_unknown_and_temporary_design() -> None:
    store = Store(":memory:")
    nid = "p5-dossier"
    store.add_novel(nid, "Dossier P5", "en", "fantasy")
    store.add_self(Self(id="s1", novel_id=nid, canonical_label="Elena", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_persona(Persona(id="p1", novel_id=nid, body_label="Elena", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="s1",
            persona_id="p1",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id=OBSERVER_READER,
        )
    )
    # Hair color stated in ch1, eye color stated later in ch5; height/build never stated (UNKNOWN)
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id="p1",
            key="hair_color",
            value="silver",
            interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader",
            asserted_by=AssertedBy.INFERENCE,
            truth_status=TruthStatus.TRUE,
            evidence='"Elena had silver hair." [ch1 #0 qwen3]',
            attribute_certainty=AttributeCertainty.ESTABLISHED,
            provenance_tag="text",
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.PERSONA,
            target_id="p1",
            key="eye_color",
            value="amber",
            interval=FuzzyInterval.open_ended(5.0),
            learned_at_pos=DiscoursePosition(chapter=5),
            observer_id="reader",
            asserted_by=AssertedBy.INFERENCE,
            truth_status=TruthStatus.TRUE,
            evidence='"amber eyes flashed" [ch5 #0 qwen3]',
            attribute_certainty=AttributeCertainty.ESTABLISHED,
            provenance_tag="text",
        ),
    )
    store.conn.commit()

    # Query at ch1 WITHOUT later extrapolation: hair_color is ESTABLISHED, eye_color is UNKNOWN
    dos1 = dossier_at(store, nid, "s1", 1.0, extrapolate=False)
    canon1 = dos1.to_canon(("hair_color", "eye_color", "height_build"))
    assert canon1.traits["hair_color"].value == "silver"
    assert canon1.traits["hair_color"].certainty is AttributeCertainty.ESTABLISHED
    assert canon1.traits["hair_color"].provenance == "text"
    assert canon1.traits["eye_color"].certainty is AttributeCertainty.UNKNOWN
    assert canon1.traits["height_build"].certainty is AttributeCertainty.UNKNOWN

    # Temporary visual design fills ONLY unknown slots with DESIGNED and leaves canon unmutated
    temp_design = build_temporary_design(
        canon1, {"hair_color": "brown", "eye_color": "blue"}
    )
    assert temp_design.design_status == "temporary"
    assert temp_design.resolved_traits["hair_color"].value == "silver"
    assert temp_design.resolved_traits["hair_color"].certainty is AttributeCertainty.ESTABLISHED
    assert temp_design.resolved_traits["eye_color"].value == "blue"
    assert temp_design.resolved_traits["eye_color"].certainty is AttributeCertainty.DESIGNED
    assert temp_design.resolved_traits["eye_color"].provenance == "designed"
    assert temp_design.overridden_by_canon == ("hair_color",)
    # Canon object itself remains UNKNOWN for eye_color
    assert canon1.traits["eye_color"].certainty is AttributeCertainty.UNKNOWN

    # At ch1 WITH extrapolate=True: eye_color comes from ch5 as INFERRED / later_canon
    dos1_lat = dossier_at(store, nid, "s1", 1.0, extrapolate=True)
    canon1_lat = dos1_lat.to_canon(("hair_color", "eye_color"))
    assert canon1_lat.traits["eye_color"].value == "amber"
    assert canon1_lat.traits["eye_color"].certainty is AttributeCertainty.INFERRED
    assert canon1_lat.traits["eye_color"].provenance == "later_canon"

    # At ch5: eye_color is directly ESTABLISHED and overrides previous temporary default automatically
    dos5 = dossier_at(store, nid, "s1", 5.0, extrapolate=False)
    canon5 = dos5.to_canon(("hair_color", "eye_color"))
    final_design = build_temporary_design(canon5, {"hair_color": "brown", "eye_color": "blue"})
    assert final_design.design_status == "canonical"
    assert final_design.resolved_traits["eye_color"].value == "amber"
    assert final_design.resolved_traits["eye_color"].certainty is AttributeCertainty.ESTABLISHED
    assert set(final_design.overridden_by_canon) == {"hair_color", "eye_color"}


def test_build_personas_stamps_certainty_on_traits() -> None:
    store = Store(":memory:")
    nid = "p5-build"
    store.add_novel(nid, "Build P5", "en", "fantasy")
    store.add_chapter(
        Chapter(
            novel_id=nid,
            number=1.0,
            title="Ch1",
            source_href="c1.html",
            blocks=[Block(index=0, block_type=BlockType.PROSE, text="Torin checked the ledger.")],
        )
    )
    store.add_self(Self(id="s1", novel_id=nid, canonical_label="Torin", first_attested_pos=DiscoursePosition(chapter=1)))
    store.conn.commit()
    rep = build_personas(nid, store)
    assert rep.personas == 1
    p_id = store.get_self_persona_bindings(self_id="s1")[0].persona_id
    attrs = store.get_attributes(TargetKind.PERSONA, p_id)
    assert attrs
    # Deterministic ungrounded heuristic fallback must not masquerade as ESTABLISHED text truth
    assert all(a.attribute_certainty is not AttributeCertainty.ESTABLISHED for a in attrs if a.key != "gender")


def test_scene_graph_contract_and_uncertainty_repair_budget() -> None:
    from echotales.core.enums import EntityStatus
    from echotales.pipeline.knowledge.dossier import (
        build_scene_graph_contract,
        build_uncertainty_repair_budget,
    )

    store = Store(":memory:")
    nid = "p5-contract"
    store.add_novel(nid, "Contract P5", "en", "fantasy")
    store.add_self(
        Self(
            id="s_prov",
            novel_id=nid,
            canonical_label="Masked Stranger",
            first_attested_pos=DiscoursePosition(chapter=1),
            status=EntityStatus.PROVISIONAL,
        )
    )
    store.add_persona(Persona(id="p_prov", novel_id=nid, body_label="Masked Stranger", first_attested_pos=DiscoursePosition(chapter=1)))
    store.add_self_persona_binding(
        SelfPersonaBinding(
            self_id="s_prov", persona_id="p_prov", interval=FuzzyInterval.open_ended(1.0),
            learned_at_pos=DiscoursePosition(chapter=1), observer_id=OBSERVER_READER,
        )
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.SELF, target_id="s_prov", key="clothing", value="dark cloak",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1),
            observer_id="reader", asserted_by=AssertedBy.NARRATOR, truth_status=TruthStatus.TRUE,
            evidence="wore a dark cloak [ch1 #0]", attribute_certainty=AttributeCertainty.ESTABLISHED,
        ),
    )
    store.add_attribute(
        nid,
        Attribute(
            target_kind=TargetKind.PERSONA, target_id="p_prov", key="hair_color", value="white",
            interval=FuzzyInterval.open_ended(12.0), learned_at_pos=DiscoursePosition(chapter=12),
            observer_id="reader", asserted_by=AssertedBy.NARRATOR, truth_status=TruthStatus.TRUE,
            evidence="white hair revealed [ch12 #0]", attribute_certainty=AttributeCertainty.ESTABLISHED,
        ),
    )
    store.conn.commit()

    contract = build_scene_graph_contract(store, nid, 1.0, ["s_prov"], whole_novel=False)
    assert contract.provisional_participants == ["s_prov"]
    assert any(c.relation == "clothing" and c.value == "dark cloak" for c in contract.canonical_constraints)
    # Missing location stays explicit unknown placeholder rather than fabricated coordinates
    assert any(u.relation == "relative_position" and u.certainty is AttributeCertainty.UNKNOWN for u in contract.uncertain_placeholders)
    # Future ch12 hair_color must not leak into ch1 spoiler-free contract
    assert "hair_color" not in contract.dossiers["s_prov"].appearance

    budget = build_uncertainty_repair_budget(contract)
    assert budget.provisional_entities == 1
    assert budget.unknown_trait_fraction > 0.5
    assert budget.recommended_rerolls >= 2
    assert budget.needs_human_review is True
