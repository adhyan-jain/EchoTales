"""Studio adapter: read-only, stable unknown ids, retrospective reveals, validation, legacy layout."""

from __future__ import annotations

import json
from pathlib import Path

from echotales.pipeline.eval.studio_adapter import (
    derive,
    identity_view,
    load_workspace,
    parse_note_tags,
    split_of,
    unknown_id,
    validate,
    version_of,
)


def _ws(tmp: Path, mentions, events=(), version=1) -> Path:
    data = {
        "schema_version": version, "novel_id": "n", "annotator": "a", "updated_at": 1,
        "characters": [{"id": "c1", "name": "Fang Yuan", "aliases": []}],
        "mentions": mentions, "cannot_link": [], "offices": [], "events": list(events),
        "claims": [], "probes": [],
    }
    (tmp / "n-workspace.json").write_text(json.dumps(data))
    return tmp


def _m(i, off, surface="the elder", identity="", unresolved=False, note="", cat="nominal", ch=15):
    return {"id": i, "chapter": ch, "offset": off, "surface": surface, "mention_category": cat,
            "kind": "character", "alias_type": "GENERIC_DESCRIPTOR", "is_address": False,
            "is_unresolved": unresolved, "identity": identity, "possessor": "", "speaker": "", "note": note}


def test_unknown_ids_stable_and_order_independent(tmp_path: Path) -> None:
    ms = [_m("m1", 1, unresolved=True, note="provisional_elder_ch15"),
          _m("m2", 50, unresolved=True, note="provisional_elder_ch15"),
          _m("m3", 90, unresolved=True)]
    a = identity_view(load_workspace(_ws(tmp_path, ms), "n"))
    b = identity_view(load_workspace(_ws(tmp_path, list(reversed(ms))), "n"))
    ids = {r["id"]: r["unknown_id"] for r in a}
    assert ids == {r["id"]: r["unknown_id"] for r in b}
    assert ids["m1"] == ids["m2"] == unknown_id("n", "provisional_elder_ch15")
    assert ids["m3"] == "unk:n:m:m3"  # unlabelled unknowns stay singletons


def test_retrospective_reveal_views(tmp_path: Path) -> None:
    ms = [_m("m1", 1, unresolved=True, note="provisional_elder_ch15"), _m("m2", 5, "Gu Yue Bo", "Fang Yuan", cat="proper", ch=30)]
    ev = [{"id": "e1", "event_type": "IDENTITY_REVEAL", "story_chapter": 30, "learned_chapter": 30,
           "self_identity": "Fang Yuan", "persona": "provisional_elder_ch15", "observers": ["READER"]}]
    ws = load_workspace(_ws(tmp_path, ms, ev), "n")
    final = {r["id"]: r for r in identity_view(ws, "final")}
    early = {r["id"]: r for r in identity_view(ws, "as_of", as_of=20)}
    assert final["m1"]["status"] == "revealed" and final["m1"]["identity"] == "Fang Yuan"
    assert early["m1"]["status"] == "unknown"  # the reader had not learned it at ch20


def test_validation_flags_contradictions_and_future_schema(tmp_path: Path) -> None:
    ms = [_m("m1", 1, identity="Fang Yuan", unresolved=True), _m("m2", 1, identity="Nobody")]
    issues = validate(load_workspace(_ws(tmp_path, ms, version=3), "n"))
    checks = {(i.severity, i.check) for i in issues}
    assert ("error", "schema") in checks and ("error", "duplicate_key") in checks
    assert ("error", "unresolved_with_identity") in checks
    assert ("warning", "identity_not_in_characters") in checks


def test_offset_check_uses_story_text(tmp_path: Path) -> None:
    ws = load_workspace(_ws(tmp_path, [_m("m1", 4, "elder")]), "n")
    assert any(i.check == "offset_surface" for i in validate(ws, {15.0: "the zzzzz spoke"}))
    assert not any(i.check == "offset_surface" for i in validate(ws, {15.0: "the elder spoke"}))


def test_legacy_jsonl_layout_and_note_tags(tmp_path: Path) -> None:
    row = {"chapter": 1.0, "offset": 3, "surface": "his uncle", "identity": "", "kind": "character",
           "alias_type": "RELATIONAL", "note": "[cat:relational] [unresolved:true] [possessor:Fang Yuan] [speaker:Unknown1] [vocative:true] hi"}
    (tmp_path / "n-mentions.jsonl").write_text(json.dumps(row) + "\n")
    ws = load_workspace(tmp_path, "n")
    m = ws.mentions[0]
    assert ws.source == "legacy_jsonl" and m.is_unresolved and m.is_address
    assert m.possessor == "Fang Yuan" and m.speaker == "Unknown1" and m.note == "hi"
    assert parse_note_tags("[cat:proper]")["category"] == "proper"


def test_derive_never_touches_source_and_version_is_content_based(tmp_path: Path) -> None:
    src = _ws(tmp_path, [_m("m1", 1, identity="Fang Yuan", cat="proper")])
    before = (src / "n-workspace.json").read_bytes()
    ws = load_workspace(src, "n")
    man = derive(ws, tmp_path / "out")
    assert (src / "n-workspace.json").read_bytes() == before
    assert man["version"] == version_of(load_workspace(src, "n"))
    assert split_of(1) == "dev" and split_of(15) == "test" and split_of(2) == "unassigned"


def test_to_goldset_keeps_structure_and_never_invents_identity(tmp_path: Path) -> None:
    ms = [_m("m1", 1, unresolved=True, note="provisional_elder_ch15", ch=15), _m("m2", 9, "Fang Yuan", "Fang Yuan", cat="proper", ch=1), _m("m3", 20, "he", "", cat="pronoun", ch=1)]
    ws = load_workspace(_ws(tmp_path, ms), "n")
    from echotales.pipeline.eval.studio_adapter import to_goldset

    g = {m.surface: m for m in to_goldset(ws).mentions}
    assert g["the elder"].identity == "" and g["the elder"].is_unresolved_gold
    assert g["Fang Yuan"].identity == "Fang Yuan" and g["Fang Yuan"].mention_category == "proper"
    assert g["he"].identity == ""  # unlabelled stays empty
    clustered = {m.surface: m for m in to_goldset(ws, unknown_policy="cluster").mentions}
    assert clustered["the elder"].identity == unknown_id("n", "provisional_elder_ch15")
    assert [m.surface for m in to_goldset(ws, split="dev").mentions] == ["Fang Yuan", "he"]


# ---- Phase N challenge layers (R056, R057, R090) ----------------------------------------------------------------


def _layered(tmp: Path, extra: dict) -> Path:
    _ws(tmp, [])
    p = tmp / "n-workspace.json"
    d = json.loads(p.read_text())
    d.update(extra)
    p.write_text(json.dumps(d))
    return tmp


def test_old_workspace_has_no_challenge_layers_and_validates(tmp_path: Path) -> None:
    from echotales.pipeline.eval.studio_adapter import layer_counts

    ws = load_workspace(_ws(tmp_path, []), "n")
    assert ws.challenge == {} and set(layer_counts(ws).values()) == {0}
    assert not [i for i in validate(ws) if i.severity == "error"]


def test_challenge_layers_validate_vocab_and_required(tmp_path: Path) -> None:
    rows = {
        "challenge_frames": [{"id": "f1", "chapter": 1, "offset": 3, "frame_type": "DREAM"},
                             {"id": "f2", "chapter": 1, "offset": 9, "frame_type": "NOT_A_FRAME"}],
        "challenge_designations": [{"id": "d1", "chapter": 1, "offset": 3, "surface": "x"}],
        "challenge_observer_knowledge": [{"id": "o1", "chapter": 2, "observer": "A", "proposition": "p", "attitude": "KNOWS"}],
    }
    ws = load_workspace(_layered(tmp_path, rows), "n")
    errs = [i for i in validate(ws) if i.severity == "error"]
    assert {i.check for i in errs} == {"challenge_frames", "challenge_designations"}
    assert not any("o1" in i.detail for i in errs)


def test_require_gold_refuses_below_minimum(tmp_path: Path) -> None:
    import pytest
    from echotales.pipeline.eval.studio_adapter import InsufficientGold, require_gold

    ws = load_workspace(_layered(tmp_path, {"challenge_frames": [
        {"id": f"f{i}", "chapter": 1, "offset": i, "frame_type": "PRIMARY"} for i in range(5)]}), "n")
    with pytest.raises(InsufficientGold):
        require_gold(ws, ["challenge_frames"], minimum=6)
    assert require_gold(ws, ["challenge_frames"], minimum=5) == {"challenge_frames": 5}


def test_challenge_eval_never_writes_workspace_dir(tmp_path: Path) -> None:
    from echotales.pipeline.eval.studio_adapter import main

    d = _layered(tmp_path, {})
    before = sorted(p.name for p in d.iterdir())
    assert main(["challenge-eval", "--dir", str(d), "--novel", "n"]) == 2
    assert sorted(p.name for p in d.iterdir()) == before


def test_machine_records_never_become_gold_and_verified_is_labelled(tmp_path: Path) -> None:
    import pytest
    from echotales.pipeline.eval.annotation_records import MachineRecordError
    from echotales.pipeline.eval.gold import GoldMention, GoldSet, read_gold, write_gold
    from echotales.pipeline.eval.studio_adapter import (
        layer_counts,
        require_human_workspace,
        to_goldset,
    )

    only_machine = [{**_m(f"m{i}", i), "status": s} for i, s in enumerate(["machine_candidate", "rejected_machine"])]
    ws = load_workspace(_ws(tmp_path, only_machine), "n")
    gold = to_goldset(ws)
    assert len(gold) == 0 and gold.excluded_machine == 2
    with pytest.raises(MachineRecordError):
        require_human_workspace(ws)

    mixed = [{**_m("a", 1, identity="Fang Yuan"), "status": "human_independent"},
             {**_m("b", 2, identity="Fang Yuan"), "status": "human_verified"},
             {**_m("c", 3), "status": "machine_candidate"}]
    (tmp_path / "x").mkdir()
    gold = to_goldset(load_workspace(_ws(tmp_path / "x", mixed), "n"))
    assert [m.annotation_status for m in gold] == ["human_independent", "human_verified"]
    assert gold.excluded_machine == 1
    assert len(gold.confirmed_only) == 2 and gold.require_human() is gold
    # the label survives a JSONL round trip so an evaluation can choose either population
    out = write_gold(gold, tmp_path / "g.jsonl")
    assert [m.annotation_status for m in read_gold(out)] == ["human_independent", "human_verified"]

    with pytest.raises(MachineRecordError):
        GoldMention("n", 1.0, 0, "x", confirmed=True, confirmed_by="a", annotation_status="machine_candidate")
    unconfirmed = GoldMention("n", 1.0, 0, "x", annotation_status="rejected_machine")
    assert len(GoldSet("n", [unconfirmed]).confirmed_only) == 0
    with pytest.raises(MachineRecordError):
        GoldSet("n", [unconfirmed]).require_human()
    assert sum(layer_counts(ws).values()) == 0
