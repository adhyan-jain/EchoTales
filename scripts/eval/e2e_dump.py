"""Dump the knowledge-graph state of one chapter to JSON, read-only on the database.

Why: the 2026-11-22 e2e run kept no machine-readable record of what the graph held when the visuals were drawn, so a
later comparison could only be done by re-running queries against a DB that had moved on. This writes one
`e2e_dump_ch<N>.json` per (novel, chapter) for the 2026-12-11 baseline. Every section is independent: one that needs
an LLM or raises is recorded as `{"skipped": reason}` and the rest still land.

Read-only: the source DB is opened with sqlite `mode=ro` and copied (sqlite backup API) into `<out>/.dump_copy.db`;
`Store()` runs schema migrations on open, which must never touch a database another process is writing. Strings longer
than 300 chars are cut, so no novel text beyond short stored evidence spans reaches the dump.

Usage:  python scripts/eval/e2e_dump.py --db data/db/reverend-insanity.db --novel reverend-insanity --chapter 1 --out data/scratch/e2e_dump
"""

from __future__ import annotations

import argparse
import dataclasses
import enum
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

MAX_STR = 300


def jsonable(o: Any) -> Any:
    if isinstance(o, str):
        return o if len(o) <= MAX_STR else o[:MAX_STR] + "...[cut]"
    if o is None or isinstance(o, (int, float, bool)):
        return o
    if isinstance(o, enum.Enum):
        return o.value if isinstance(o.value, (str, int, float)) else o.name
    if hasattr(o, "model_dump"):
        return jsonable(o.model_dump())
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: jsonable(getattr(o, f.name)) for f in dataclasses.fields(o)}
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set, frozenset)):
        return [jsonable(v) for v in o]
    return jsonable(str(o))


def section(fn: Any) -> Any:
    try:
        return jsonable(fn())
    except Exception as e:  # noqa: BLE001 - a failing section must not lose the others
        return {"skipped": f"{type(e).__name__}: {e}"[:300]}


def _copy_ro(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.unlink(missing_ok=True)
    ro = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    out = sqlite3.connect(dst)
    try:
        ro.backup(out)
    finally:
        out.close()
        ro.close()


def _rows(conn: sqlite3.Connection, table: str, novel: str, chapter: int, limit: int = 5000) -> Any:
    cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
    if not cols:
        return {"skipped": f"no table {table}"}
    where, args = [], []
    if "novel_id" in cols:
        where.append("novel_id=?")
        args.append(novel)
    if "learned_chapter" in cols:
        where.append("learned_chapter<=?")
        args.append(chapter)
    sql = f"SELECT * FROM {table}" + (" WHERE " + " AND ".join(where) if where else "") + f" LIMIT {limit}"
    return [dict(r) for r in conn.execute(sql, args)]


def dump(db: Path, novel: str, chapter: int, out: Path) -> Path:
    from echotales.core.models import DiscoursePosition
    from echotales.core.state import StateResolver
    from echotales.core.store import Store

    out.mkdir(parents=True, exist_ok=True)
    copy = out / ".dump_copy.db"
    _copy_ro(db, copy)
    store = Store(copy)
    store.conn.row_factory = sqlite3.Row
    conn = store.conn
    pos = DiscoursePosition(chapter=int(chapter), offset=10**6)
    resolver = StateResolver(store, novel)
    selves = [s for s in store.all_selves(novel) if s.first_attested_pos.chapter <= chapter]
    cast = [s for s in selves if getattr(s.kind, "is_person", True)]
    result: dict[str, Any] = {"novel": novel, "chapter": chapter, "source_db": str(db)}

    result["entities"] = section(lambda: [
        {"id": s.id, "label": s.canonical_label, "prominence": s.prominence, "first_chapter": s.first_attested_pos.chapter, "kind": s.kind}
        for s in selves
    ])
    result["aliases"] = section(lambda: _rows(conn, "alias_binding", novel, chapter))
    result["attributes"] = section(lambda: _rows(conn, "attribute", novel, chapter))
    result["events_ledger"] = section(lambda: _rows(conn, "ledger_observation", novel, chapter))
    result["ledger_claims"] = section(lambda: _rows(conn, "ledger_claim", novel, chapter))
    result["claims"] = section(lambda: store.list_claims(novel))
    result["state_of"] = section(lambda: {
        s.id: resolver.state_of(s.id, knowledge_pos=pos) for s in cast[:60]
    })
    result["beliefs_of"] = section(lambda: {
        s.id: resolver.beliefs_of(s.id, pos) for s in cast[:60]
    })

    def _scene() -> Any:
        from echotales.pipeline.knowledge.dossier import build_scene_graph_contract

        ids = [s.id for s in cast[:8]]
        return build_scene_graph_contract(store, novel, chapter, ids)

    result["scene_graph"] = section(_scene)

    def _world() -> Any:
        from echotales.pipeline.world.context import story_context

        return story_context(novel, store, chapter, [0])

    result["world_context"] = section(_world)

    def _timings() -> Any:
        runs = [dict(r) for r in conn.execute("SELECT * FROM pipeline_run WHERE novel_id=? ORDER BY created_at", (novel,))]
        for r in runs:
            r.pop("config_json", None)
            r["stages"] = [
                {
                    "stage": s["stage_name"], "status": s["status"], "started_at": s["started_at"],
                    "finished_at": s["finished_at"],
                    "seconds": round(s["finished_at"] - s["started_at"], 2) if s["finished_at"] else None,
                    "error": s["error_summary"],
                }
                for s in conn.execute("SELECT * FROM stage_run WHERE run_id=? ORDER BY started_at", (r["run_id"],))
            ]
        return runs

    result["stage_run"] = section(_timings)
    store.conn.close()
    copy.unlink(missing_ok=True)
    path = out / f"e2e_dump_ch{chapter}.json"
    path.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--novel", required=True)
    ap.add_argument("--chapter", required=True, type=int)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    p = dump(a.db, a.novel, a.chapter, a.out)
    doc = json.loads(p.read_text())
    skipped = [k for k, v in doc.items() if isinstance(v, dict) and "skipped" in v]
    print(json.dumps({"written": str(p), "skipped": {k: doc[k]["skipped"] for k in skipped}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
