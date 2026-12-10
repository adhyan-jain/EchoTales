"""Phase J: dependency index over hypotheses and projection support."""

from __future__ import annotations

from echotales.core.dependency import DependencyIndex
from echotales.core.representation import Hypothesis


def _h(hid: str, *, support: list[str] | None = None, dep: list[str] | None = None) -> Hypothesis:
    return Hypothesis(id=hid, novel_id="n", kind="k", subject_id=hid, candidate_id="c", score=0.5,
                      support=support or [], dependency=dep or [])


def test_descendants_follow_dependency_support_and_projection() -> None:
    idx = DependencyIndex([_h("a", support=["ev1"]), _h("b", dep=["a"]), _h("c", dep=["b"]), _h("z")],
                          [("attr:1", "c", ""), ("attr:2", "z", "")])
    d = idx.descendants(["a"])
    assert d.hypotheses == {"a", "b", "c"}
    assert d.canonical_refs == {"attr:1"}
    assert idx.descendants(["ev1"]).hypotheses == {"a", "b", "c"}
    assert idx.descendants(["z"]).canonical_refs == {"attr:2"}


def test_cycles_terminate() -> None:
    idx = DependencyIndex([_h("a", dep=["b"]), _h("b", dep=["a"])], [("rel:1", "a", "")])
    d = idx.descendants(["a"])
    assert d.hypotheses == {"a", "b"} and d.canonical_refs == {"rel:1"}


def test_supporters_and_unrelated_rows_excluded() -> None:
    idx = DependencyIndex([_h("a"), _h("b")], [("attr:1", "a", ""), ("attr:1", "b", ""), ("attr:9", "b", "")])
    assert idx.supporters_of("attr:1") == {"a", "b"}
    assert "attr:9" not in idx.descendants(["a"]).canonical_refs
