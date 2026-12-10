"""Consumer-side checks and a versioned wire form for `SceneGraphContract` (V7 integration prep).

Why: the contract was built and unit-tested on the graph side, but nothing stood between it and a visual
consumer to refuse a contract that breaks the guarantees the graph claims: (1) a designed (invented) look must
never read as canon, (2) nothing may come from after the scene unless it is flagged as later canon,
(3) an unknown stays unknown instead of a default value, (4) a provisional (not yet identified) character is
surfaced, so a renderer does not give an unidentified person a named face. It reads only the contract (no image
model, no store write) so a V7 consumer can call it before spending any generation budget.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from echotales.core.enums import AttributeCertainty

from .dossier import SceneGraphContract, build_uncertainty_repair_budget

CONTRACT_WIRE_VERSION = 1


@dataclass(frozen=True, slots=True)
class ContractIssue:
    severity: str  # error | warning
    code: str
    detail: str


def validate_contract(contract: SceneGraphContract) -> list[ContractIssue]:
    out: list[ContractIssue] = []
    parts = set(contract.participants)
    for pid in contract.dossiers:
        if pid not in parts:
            out.append(ContractIssue("error", "dossier_for_non_participant", pid))
    for pid in contract.provisional_participants:
        if pid not in parts:
            out.append(ContractIssue("error", "provisional_not_participant", pid))
        else:
            out.append(ContractIssue("warning", "provisional_identity", f"{pid}: not yet a confirmed identity; do not render a named face"))
    for c in (*contract.canonical_constraints, *contract.uncertain_placeholders):
        if c.subject_id not in parts:
            out.append(ContractIssue("error", "constraint_for_non_participant", f"{c.subject_id}/{c.relation}"))
    for c in contract.canonical_constraints:
        if c.source_type != "canonical_text":
            out.append(ContractIssue("error", "canonical_constraint_not_from_text", f"{c.subject_id}/{c.relation}: {c.source_type}"))
        if c.certainty in (AttributeCertainty.DESIGNED, AttributeCertainty.UNKNOWN):
            out.append(ContractIssue("error", "canonical_constraint_not_established", f"{c.subject_id}/{c.relation}: {c.certainty.value}"))
    for c in contract.uncertain_placeholders:
        if c.certainty is not AttributeCertainty.UNKNOWN or c.source_type == "canonical_text":
            out.append(ContractIssue("error", "placeholder_claims_knowledge", f"{c.subject_id}/{c.relation}"))
    for pid, dos in contract.dossiers.items():
        for f in dos.facts():
            if f.source_chapter > contract.chapter and not f.extrapolated:
                out.append(ContractIssue("error", "future_fact_not_flagged", f"{pid}/{f.key} from ch{f.source_chapter:g}"))
            if f.provenance == "designed" and f.certainty is not AttributeCertainty.DESIGNED:
                out.append(ContractIssue("error", "designed_fact_labelled_canon", f"{pid}/{f.key}"))
            if f.extrapolated and f.provenance != "later_canon":
                out.append(ContractIssue("error", "extrapolated_without_provenance", f"{pid}/{f.key}"))
    return out


def contract_payload(contract: SceneGraphContract, *, required_traits: tuple[str, ...] = ("hair_color", "eye_color", "clothing", "age")) -> dict[str, Any]:
    """JSON-safe wire form. Unknown traits are `null` with certainty `unknown`, never a default string."""
    budget = build_uncertainty_repair_budget(contract, required_traits=required_traits)
    chars = {}
    for pid in contract.participants:
        dos = contract.dossiers.get(pid)
        canon = dos.to_canon(required_traits) if dos else None
        chars[pid] = {
            "provisional": pid in contract.provisional_participants,
            "traits": {
                k: {"value": (t.value if t.certainty is not AttributeCertainty.UNKNOWN else None), "certainty": t.certainty.value, "provenance": t.provenance}
                for k, t in (canon.traits.items() if canon else ())
            },
        }
    cons = lambda cs: [{"subject": c.subject_id, "relation": c.relation, "value": c.value, "certainty": c.certainty.value, "source": c.source_type} for c in cs]  # noqa: E731
    return {
        "wire_version": CONTRACT_WIRE_VERSION,
        "novel_id": contract.novel_id,
        "chapter": contract.chapter,
        "characters": chars,
        "canonical_constraints": cons(contract.canonical_constraints),
        "uncertain_placeholders": cons(contract.uncertain_placeholders),
        "repair_budget": {"priority": budget.repair_priority, "recommended_rerolls": budget.recommended_rerolls, "needs_human_review": budget.needs_human_review},
    }
