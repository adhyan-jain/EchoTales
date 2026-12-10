"""Phase K: the OpenToM converter on an invented story in the dataset's plot grammar (no dataset text)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from echotales.core.state import StateResolver
from echotales.core.store import Store

_spec = importlib.util.spec_from_file_location("opentom_eval", Path(__file__).resolve().parents[3] / "scripts/eval/opentom_eval.py")
ot = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ot)  # type: ignore[union-attr]

PLOT = "\n".join([
    "Orlen entered the study.", "Vessa entered the study.",
    "Both Orlen and Vessa noticed that the lamp is in the crate in the study.",
    "Orlen exited the study.",
    "Vessa moved the lamp to the cellar shelf and Orlen did not witness the event.",
])


def test_unwitnessing_agent_keeps_the_old_belief_and_second_order_follows() -> None:
    ev = ot.parse(PLOT)
    assert ev is not None
    s = Store(":memory:")
    s.add_novel("n", "t", "x", "generic")
    ot.build_epistemics(s, "n", ev)
    sr = StateResolver(s, "n")
    end = ot.pos(1000)
    assert ot.believed_loc(sr, "Vessa", end) == "cellar shelf"
    assert ot.believed_loc(sr, "Orlen", end) == "crate"  # left before the move
    assert ot.believed_loc(sr, "Vessa", end, "Orlen") == "crate"  # mover knows Orlen did not see it
    assert ot.believed_loc(sr, "Orlen", end, "Vessa") == "crate"  # Orlen assumes nothing changed
    assert ot.believed_loc(sr, "Vessa", ot.pos(2)) == "crate"  # before the move is a position, not a rewrite


def test_line_outside_the_grammar_is_rejected_not_guessed() -> None:
    assert ot.parse("Orlen whistled a tune.") is None
