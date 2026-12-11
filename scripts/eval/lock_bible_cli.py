"""Lock the bible for one novel and print the lock row.

Why: non-stub renders refuse an unlocked bible (`review_gate.unlocked_reason`), and the 2026-12-11 baseline needs a
scripted way to freeze the facts after extraction. This only calls `review_gate.lock_bible`; it adds no pipeline logic.
A stale build is reported (exit 2) rather than forced.

Usage:  python scripts/eval/lock_bible_cli.py --db data/scratch/e2e_baseline_20261211/reverend-insanity.db --novel reverend-insanity
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--novel", required=True)
    ap.add_argument("--note", default="e2e baseline lock")
    a = ap.parse_args()
    from echotales.core.store import Store
    from echotales.pipeline import review_gate

    store = Store(a.db)
    try:
        row = review_gate.lock_bible(store, a.novel, a.note)
    except review_gate.StaleBuild as e:
        print(json.dumps({"locked": False, "stale_build": str(e)}))
        return 2
    print(json.dumps({"locked": True, **row}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
