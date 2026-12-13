"""Audit an existing store without modifying it."""
import argparse
import json
import sqlite3
from pathlib import Path

from echotales.core.continuity import audit_continuity
from echotales.core.store import Store


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('db_path')
    parser.add_argument('novel_id')
    parser.add_argument('--through-chapter', type=int)
    args = parser.parse_args()
    # Store's constructor migrates and writes; an existing read-only connection must bypass it.
    store = Store.__new__(Store)
    store.path = args.db_path
    store.conn = sqlite3.connect(Path(args.db_path).resolve().as_uri() + '?mode=ro', uri=True)
    store.conn.row_factory = sqlite3.Row
    try:
        print(json.dumps(audit_continuity(store, args.novel_id, args.through_chapter), indent=2))
    finally:
        store.conn.close()


if __name__ == '__main__':
    main()
