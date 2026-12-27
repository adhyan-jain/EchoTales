"""Test databases are thrown away, so they never need to survive a power cut.

SQLite waits for the disk on every commit. On a real disk that wait, not the tests, was most of the suite's run time.
"""

from __future__ import annotations

import sqlite3

import pytest


class _NoSyncConnection(sqlite3.Connection):
    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.execute("PRAGMA synchronous = OFF")


@pytest.fixture(autouse=True, scope="session")
def _sqlite_does_not_wait_for_the_disk():  # type: ignore[no-untyped-def]
    connect = sqlite3.connect

    def connect_without_sync(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs.setdefault("factory", _NoSyncConnection)
        return connect(*args, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sqlite3, "connect", connect_without_sync)
        yield
