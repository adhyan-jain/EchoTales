"""Step 5 generic fallback ladder: when a panel still fails its gate at the retry cap, step to a more reliable shot type.

Why a ladder and not per-failure rules: D3 measured the renderer per shot type (single close-up 8/8, single medium 7/8,
over-the-shoulder 7/8, two-shot 0/8, crowd 1/8, establishing 0/8; `data/diagnostic/D_renderer_limits.md`). The weak
shots fail for the renderer's reasons (a second unanchored face, "empty of people" ignored at guidance 0), not for
anything a novel-specific rule could fix, so the only lever that generalises is "ask for a shot it can draw".
The step must keep what the beat needs (how many named people, a visible setting, a body-level action); dropping one
to get a pass would trade a gate failure for a silent story failure, so a beat with no safe step is logged and left.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

DEFAULT_TABLE_PATH = Path("data/diagnostic/D_renderer_limits.md")

# Canonical order is the tie-break, so the ladder is deterministic when two shot types measured the same.
SHOT_ORDER = ("single_cu", "single_ms", "ots", "two_shot", "crowd_wide", "establishing")

# (named people shown, setting visible, body-level action visible). A close-up shows a face, not a room or a gesture;
# an over-the-shoulder shows two people (one from behind), so it is a two-person shot for requirement matching.
CAPABILITY: dict[str, tuple[int, bool, bool]] = {
    "single_cu": (1, False, False),
    "single_ms": (1, True, True),
    "ots": (2, True, True),
    "two_shot": (2, True, True),
    "crowd_wide": (0, True, True),
    "establishing": (0, True, True),
}

# Wording handed back to the director prompt; classify_shot() must map each phrase to its own shot type.
FRAMING_PHRASE = {
    "single_cu": "Extreme close-up on one person",
    "single_ms": "Medium shot of one person",
    "ots": "Over-the-shoulder shot",
    "two_shot": "Two-shot of both people",
    "crowd_wide": "Wide shot of a crowd seen from behind",
    "establishing": "Wide establishing shot",
}

_QA_CODES = ("prop_error", "setting_error", "collage_error", "scale_error", "border_or_white_fill", "baked_text", "extra_faces")

ShotTable = dict[str, tuple[int, int]]


def ladder_enabled() -> bool:
    # Off until measured: a fallback changes the picture the owner approved the beat for.
    return os.environ.get("ECHOTALES_FALLBACK_LADDER", "0").strip().lower() in ("1", "true", "on", "yes")


def parse_shot_table(md_text: str) -> ShotTable:
    """Read `shot type | ... | pass` rows (passes, n) from the D3 section of the renderer-limits write-up."""
    start = re.search(r"^##\s+D3 shot reliability", md_text, re.M)
    if not start:
        raise ValueError("no 'D3 shot reliability' section in table text")
    rest = md_text[start.end():]
    nxt = re.search(r"^##\s", rest, re.M)
    body = rest[: nxt.start()] if nxt else rest
    table: ShotTable = {}
    for line in body.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 2 or cells[0] not in CAPABILITY:
            continue
        m = re.fullmatch(r"(\d+)/(\d+)", cells[-1])
        if m:
            table[cells[0]] = (int(m.group(1)), int(m.group(2)))
    if not table:
        raise ValueError("D3 section has no parsable shot rows")
    return table


def load_shot_table(path: str | Path | None = None) -> ShotTable:
    p = Path(path or os.environ.get("ECHOTALES_FALLBACK_TABLE") or DEFAULT_TABLE_PATH)
    return parse_shot_table(p.read_text(encoding="utf-8"))


def reliability(table: ShotTable, shot: str) -> float:
    # n == 0 is "never measured", which must rank below every measured shot, not crash or read as perfect.
    passes, n = table.get(shot, (0, 0))
    return passes / n if n else 0.0


def classify_shot(shot_framing: str, subject_ref: str, is_extreme_closeup: bool) -> str:
    text = (shot_framing or "").lower()
    ref = (subject_ref or "none").strip()
    if ref.startswith("GROUP:"):
        return "crowd_wide"
    if ref in ("", "none"):
        return "single_cu" if is_extreme_closeup else "establishing"
    if re.search(r"two[- ]shot|2[- ]shot", text):
        return "two_shot"
    if re.search(r"over[- ]the[- ]shoulder|\bots\b", text):
        return "ots"
    if is_extreme_closeup or "close" in text:
        return "single_cu"
    return "single_ms"


def _required(panel: Any, shot: str) -> tuple[int, bool, bool]:
    """What the beat needs, read off the shot it was planned as (the planner's choice is the only record of it)."""
    ref = (getattr(panel, "subject_ref", "") or "none").strip()
    cast, sees_setting, sees_action = CAPABILITY[shot]
    named = 0 if ref in ("", "none") or ref.startswith("GROUP:") else cast
    needs_setting = sees_setting and bool((getattr(panel, "setting_anchor", "") or "").strip())
    needs_action = sees_action and bool((getattr(panel, "subject_action_and_emotion", "") or "").strip())
    return named, needs_setting, needs_action


def next_shot(panel: Any, current: str, table: ShotTable, tried: tuple[str, ...] | list[str]) -> str | None:
    """Most reliable untried shot type that is no less reliable than `current` and keeps the beat's elements."""
    named, needs_setting, needs_action = _required(panel, current)
    floor = reliability(table, current)
    skip = {current, *tried}
    best: tuple[float, int, str] | None = None
    for i, cand in enumerate(SHOT_ORDER):
        if cand in skip:
            continue
        cast, sees_setting, sees_action = CAPABILITY[cand]
        if cast != named or (needs_setting and not sees_setting) or (needs_action and not sees_action):
            continue
        r = reliability(table, cand)
        if r < floor:
            continue
        key = (-r, i, cand)
        if best is None or key < best:
            best = key
    return best[2] if best else None


def failure_reasons(qa: dict[str, Any]) -> list[str]:
    return [c for c in _QA_CODES if qa.get(c) is True or qa.get(c) == "FAIL"]


def fallback_panel(
    panel: Any,
    qa: dict[str, Any],
    table: ShotTable,
    *,
    tried: tuple[str, ...] | list[str],
    log_path: str | Path | None,
) -> tuple[Any | None, dict[str, Any]]:
    """Return (rewritten panel or None when no safe step exists, the event that was logged)."""
    current = classify_shot(panel.shot_framing, panel.subject_ref, panel.is_extreme_closeup)
    target = next_shot(panel, current, table, tried)
    event = {
        "panel_id": panel.panel_id,
        "from_shot": current,
        "to_shot": target,
        "reason": failure_reasons(qa),
        "from_reliability": round(reliability(table, current), 3),
        "to_reliability": round(reliability(table, target), 3) if target else None,
    }
    if log_path is not None:
        lp = Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        with lp.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event) + "\n")
    if target is None:
        return None, event
    return replace(panel, shot_framing=FRAMING_PHRASE[target], is_extreme_closeup=target == "single_cu"), event
