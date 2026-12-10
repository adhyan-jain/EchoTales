"""Entity registry: ids never reused, merges keep a pointer, reveals reuse the adapter's event shape."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from echotales.pipeline.eval.entity_registry import EntityRegistry, RegistryError
from echotales.pipeline.eval.studio_adapter import load_workspace, reveal_map


def test_ids_are_monotonic_and_survive_merge_and_reload(tmp_path: Path) -> None:
    r = EntityRegistry("n")
    a = r.add("Fang Yuan", 1.0, ["Yuan"])
    b = r.add("Gu Yue Fang Yuan", 3.0)
    u = r.new_unresolved(2.0)
    assert (a, b, u) == ("ent:n:1", "ent:n:2", "unresolved:1")
    r.merge(b, a)
    assert r.entities[b]["merged_into"] == a and r.resolve(b) == a
    assert "Gu Yue Fang Yuan" in r.entities[a]["aliases"] and r.entities[a]["first_chapter"] == 1.0
    assert r.find("gu yue fang yuan") == [a]  # merged id is no longer a live match
    r.save(tmp_path)
    again = EntityRegistry.load(tmp_path, "n")
    assert again.add("Someone", 9.0) == "ent:n:3"  # counter persisted: no id reused after a merge
    assert again.new_unresolved(9.0) == "unresolved:2"


def test_merge_cycle_and_unknown_ids_rejected() -> None:
    r = EntityRegistry("n")
    a, b = r.add("A", 1.0), r.add("B", 1.0)
    r.merge(a, b)
    r.merge(b, a)  # resolves to the same survivor: no-op, not a cycle
    assert r.resolve(a) == b
    with pytest.raises(RegistryError):
        r.resolve("ent:n:99")


def test_reveal_link_feeds_the_adapter_reveal_map(tmp_path: Path) -> None:
    r = EntityRegistry("n")
    elder = r.add("provisional_elder_ch15", 15.0)
    real = r.add("Gu Yue Bo", 30.0)
    link = r.reveal_link(elder, real, 30, "the elder was Gu Yue Bo")
    with pytest.raises(RegistryError):
        r.reveal_link(elder, real, 30, "  ")
    ev = r.to_reveal_event(link, "e1")
    (tmp_path / "n-workspace.json").write_text(json.dumps({
        "schema_version": 2, "novel_id": "n", "annotator": "a", "events": [ev], "mentions": [],
    }))
    got = reveal_map(load_workspace(tmp_path, "n"))
    assert list(got.values()) == [("Gu Yue Bo", 30.0)]
    assert EntityRegistry.mark_uncertain({"id": "m"})["identity_uncertain"] is True
