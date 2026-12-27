"""Opening a `Store` builds the schema in one transaction."""

from __future__ import annotations

import sqlite3

import pytest

from echotales.core.store import Store


def test_failed_setup_leaves_no_half_built_database(tmp_path, monkeypatch):  # type: ignore[no-untyped-def]
    def fail(self):  # type: ignore[no-untyped-def]
        self.conn.rollback()
        raise RuntimeError("migration failed")

    path = tmp_path / "novel.db"
    with monkeypatch.context() as mp:
        mp.setattr(Store, "_migrate", fail)
        with pytest.raises(RuntimeError):
            Store(path)

    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0
    with Store(path) as store:
        assert store.conn.execute("SELECT count(*) FROM novel").fetchone()[0] == 0


def test_open_store_has_wal_foreign_keys_and_no_open_transaction(tmp_path):  # type: ignore[no-untyped-def]
    with Store(tmp_path / "novel.db") as store:
        assert store.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert store.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert not store.conn.in_transaction
