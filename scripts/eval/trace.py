"""Update one or more rows of the replan traceability file.

    python scripts/eval/trace.py R001 R002 --status verified --evidence data/eval/replan/x.json --note "..."
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

TRACE = Path("data/eval/replan/REPLAN_TRACEABILITY.json")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--status", required=True)
    ap.add_argument("--evidence", action="append", default=[])
    ap.add_argument("--test", action="append", default=[])
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    data = json.loads(TRACE.read_text())
    if a.status not in data["statuses"]:
        raise SystemExit(f"unknown status {a.status}")
    by_id = {r["id"]: r for r in data["requirements"]}
    for i in a.ids:
        r = by_id[i]
        r["status"] = a.status
        r["evidence"] = sorted(set(r["evidence"]) | set(a.evidence))
        r["tests"] = sorted(set(r["tests"]) | set(a.test))
        if a.note:
            r["notes"] = a.note
    TRACE.write_text(json.dumps(data, indent=1))


if __name__ == "__main__":
    main()
