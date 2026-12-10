"""V7 prep: consumer-side contract validation and wire form, on real store fixtures (no image model)."""

from __future__ import annotations

import json
from dataclasses import replace

from echotales.core.enums import (
    AssertedBy,
    AttributeCertainty,
    EntityStatus,
    TargetKind,
    TruthStatus,
)
from echotales.core.interval import FuzzyInterval
from echotales.core.models import Attribute, DiscoursePosition, Persona, Self
from echotales.core.store import Store
from echotales.pipeline.knowledge.contract_check import contract_payload, validate_contract
from echotales.pipeline.knowledge.dossier import SceneSpatialConstraint, build_scene_graph_contract


def _store() -> Store:
    st = Store(":memory:")
    st.add_novel("n", "N", "en", "fantasy")
    st.add_self(Self(id="s1", novel_id="n", canonical_label="Elena", first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_self(Self(id="s2", novel_id="n", canonical_label="the masked man", first_attested_pos=DiscoursePosition(chapter=1), status=EntityStatus.PROVISIONAL))
    st.add_persona(Persona(id="p1", novel_id="n", body_label="Elena", first_attested_pos=DiscoursePosition(chapter=1)))
    st.add_attribute(
        "n",
        Attribute(
            target_kind=TargetKind.SELF, target_id="s1", key="hair_color", value="silver",
            interval=FuzzyInterval.open_ended(1.0), learned_at_pos=DiscoursePosition(chapter=1), observer_id="reader",
            asserted_by=AssertedBy.INFERENCE, truth_status=TruthStatus.TRUE, evidence='"silver hair" [ch1 #0 m]',
            attribute_certainty=AttributeCertainty.ESTABLISHED, provenance_tag="text",
        ),
    )
    st.conn.commit()
    return st


def test_clean_contract_passes_and_unknown_is_null_on_the_wire() -> None:
    c = build_scene_graph_contract(_store(), "n", 1.0, ["s1", "s2"])
    codes = [(i.severity, i.code) for i in validate_contract(c)]
    assert not [x for x in codes if x[0] == "error"]
    assert ("warning", "provisional_identity") in codes  # the masked man must not get a named face
    p = contract_payload(c)
    json.dumps(p)  # JSON-safe
    assert p["wire_version"] == 1 and p["characters"]["s2"]["provisional"] is True
    eye = p["characters"]["s1"]["traits"]["eye_color"]
    assert eye["value"] is None and eye["certainty"] == "unknown"  # not a default string
    assert p["characters"]["s1"]["traits"]["hair_color"]["value"] == "silver"


def test_contract_that_breaks_the_guarantees_is_rejected() -> None:
    c = build_scene_graph_contract(_store(), "n", 1.0, ["s1"])
    c.canonical_constraints.append(SceneSpatialConstraint("s1", "clothing", "red cloak", AttributeCertainty.DESIGNED, "creative_staging"))
    c.uncertain_placeholders.append(SceneSpatialConstraint("s1", "pose", "standing", AttributeCertainty.ESTABLISHED, "canonical_text"))
    c.dossiers["ghost"] = c.dossiers["s1"]
    fact = c.dossiers["s1"].appearance["hair_color"][0]
    c.dossiers["s1"].appearance["hair_color"][0] = replace(fact, source_chapter=9.0, extrapolated=False)
    codes = {i.code for i in validate_contract(c) if i.severity == "error"}
    assert {"canonical_constraint_not_from_text", "canonical_constraint_not_established", "placeholder_claims_knowledge",
            "dossier_for_non_participant", "future_fact_not_flagged"} <= codes
