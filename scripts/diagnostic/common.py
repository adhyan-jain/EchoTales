"""Shared paths and loaders for the Part A glass box (read-only: sqlite opened mode=ro, no GPU, no ollama)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "diagnostic"
CEIL = ROOT / "data" / "scratch" / "ceiling"

# Why per-novel config lives here and not in the loaders: the artifacts (suite run, breakdown set) were produced
# by hand-chosen runs, so the choice of "latest run" is data, not logic.
NOVELS: dict[str, dict[str, Any]] = {
    "ri": {
        "novel_id": "reverend-insanity",
        "db": ROOT / "data/db/reverend-insanity.db",
        "novel_dir": ROOT / "data/novels/RI",
        "breakdowns": [ROOT / f"data/gold/breakdowns/ri_ch01_s{i}.json" for i in (1, 2, 3)],
        "breakdown_origin": "gold (manual_gold_draft)",
        "suite": CEIL / "auto_suite_m17",
        "suite_name": "ri_ch01_full",
        # planner output of the local director is not persisted; these plan files are the only stored RI plans
        # that were rendered through the current code (exp_directors/REPORT.md, commit d98c0137).
        "plans": CEIL / "exp_directors/sonnet",
        "plans_suite": CEIL / "exp_directors/frozen_sonnet",
    },
    "lotm": {
        "novel_id": "lord-of-the-mysteries",
        "db": ROOT / "data/db/lord-of-the-mysteries.db",
        "novel_dir": ROOT / "data/novels/LOTM",
        "breakdowns": [CEIL / f"chapter_bd/lotm_ch01/w0{i}.json" for i in range(1, 7)],
        "breakdown_origin": "model (ministral-3:8b windows w01-w06; gold lotm_ch01_s1.json also exists)",
        "suite": CEIL / "auto_suite_m13",
        "suite_name": "lotm_ch01_full",
        "plans": None,
        "plans_suite": None,
    },
}


def connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def load_blocks(key: str) -> list[dict[str, Any]]:
    c = connect(NOVELS[key]["db"])
    try:
        row = c.execute("select blocks_json from chapter where number=1").fetchone()
    finally:
        c.close()
    return json.loads(row[0]) if row else []


def load_json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def load_breakdowns(key: str) -> list[dict[str, Any]]:
    return [load_json(p) for p in NOVELS[key]["breakdowns"] if p.exists()]


def load_facts(key: str) -> list[dict[str, Any]]:
    p = NOVELS[key]["suite"] / NOVELS[key]["suite_name"] / "world_facts.json"
    return load_json(p) if p.exists() else []


def load_suite_entry(key: str) -> dict[str, Any] | None:
    p = NOVELS[key]["suite"] / "autonomous_suite_report.json"
    if not p.exists():
        return None
    for e in load_json(p):
        if e.get("name") == NOVELS[key]["suite_name"]:
            return e
    return None


def load_storyboard(key: str) -> dict[str, Any] | None:
    p = NOVELS[key]["novel_dir"] / "storyboard/ch1.json"
    return load_json(p) if p.exists() else None


def load_manifest(key: str) -> list[dict[str, Any]]:
    p = NOVELS[key]["novel_dir"] / "audio/manifest.jsonl"
    if not p.exists():
        return []
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [r for r in rows if int(r.get("chapter", 0)) == 1]


def not_produced(why: str) -> str:
    return f"NOT PRODUCED: {why}\n"
