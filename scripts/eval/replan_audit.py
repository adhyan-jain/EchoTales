"""Render the replan audit table from the traceability file.

The owner asked that every requirement of NARRATIVE_INTELLIGENCE_REPLAN.md be
covered, not a condensed plan of it; the audit is generated from one row per
requirement so nothing can drop out silently.

    python scripts/eval/replan_audit.py            # markdown to stdout
    python scripts/eval/replan_audit.py --check    # exit 1 if any row is still todo
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

TRACE = Path("data/eval/replan/REPLAN_TRACEABILITY.json")


def render(data: dict) -> str:
    rows = data["requirements"]
    counts = Counter(r["status"] for r in rows)
    out = ["| Status | Count |", "|---|---|"]
    out += [f"| {s} | {counts.get(s, 0)} |" for s in data["statuses"]]
    out += ["", "| Id | Section | Requirement | Status | Evidence | Notes |", "|---|---|---|---|---|---|"]
    for r in rows:
        ev = "; ".join(r["evidence"]) or "-"
        req = r["requirement"].replace("|", "/")
        out.append(f"| {r['id']} | {r['section']} | {req} | {r['status']} | {ev} | {r['notes'] or '-'} |")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    data = json.loads(TRACE.read_text())
    if a.check:
        todo = [r["id"] for r in data["requirements"] if r["status"] in ("todo", "in_progress")]
        print(f"{len(todo)} open: {', '.join(todo)}" if todo else "all rows closed")
        return 1 if todo else 0
    print(render(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
