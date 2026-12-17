from __future__ import annotations

import hashlib
from pathlib import Path

from echotales.pipeline.adaptation import _klein_scoped_references
from echotales.pipeline.storyboard.schema import CastMember, Layer, Panel, Purpose


def test_klein_scoped_references_handles_multi_actor_and_withheld(tmp_path: Path) -> None:
    ref_a = tmp_path / "a.png"
    ref_b = tmp_path / "b.png"
    ref_c = tmp_path / "c.png"
    ref_a.write_bytes(b"a")
    ref_b.write_bytes(b"b")
    ref_c.write_bytes(b"c")
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (ref_a, ref_b, ref_c)}

    panel = Panel(
        panel_id="p1",
        segment_id="s1",
        layer=Layer.PRESENT,
        purpose=Purpose.DIALOGUE,
        cast=[
            CastMember(entity_id="char_a", name="Alice"),
            CastMember(entity_id="char_b", name="Bob"),
        ],
    )
    info = {
        "references": [str(ref_a), str(ref_b), str(ref_c)],
        "reference_hashes": hashes,
        "provenance": [
            {"self_id": "char_a", "path": str(ref_a), "asset_id": "asset-a"},
            {"self_id": "char_b", "path": str(ref_b), "asset_id": "asset-b"},
            {"self_id": "char_c", "path": str(ref_c), "asset_id": "asset-c"},
        ],
    }
    selected, meta = _klein_scoped_references(panel, info)
    assert selected == [str(ref_a), str(ref_b)]
    assert meta["applied"] is True
    assert meta["conditioning_mode"] == "klein_scoped_character_refs"
    assert [r["self_id"] for r in meta["references"]] == ["char_a", "char_b"]

    withheld_panel = panel.model_copy(update={"withheld": True})
    w_selected, w_meta = _klein_scoped_references(withheld_panel, info)
    assert w_selected == []
    assert w_meta["applied"] is False
    assert w_meta["reason"] == "identity_withheld"


def test_klein_rejects_unprovenanced_and_positional_references() -> None:
    panel = Panel(panel_id="p", segment_id="s", layer=Layer.PRESENT,
                  purpose=Purpose.DIALOGUE,
                  cast=[CastMember(entity_id="alice", name="Alice")])
    info = {"references": ["a.png"], "reference_hashes": {"a.png": "digest"}}
    assert _klein_scoped_references(panel, info)[0] == []
    info["provenance"] = [{"self_id": "alice"}]
    assert _klein_scoped_references(panel, info)[0] == []
    info["provenance"] = [{"self_id": "alice", "path": "other.png"}]
    assert _klein_scoped_references(panel, info)[0] == []
