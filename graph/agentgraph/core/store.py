from __future__ import annotations

import contextlib
import sqlite3
import time
from collections.abc import Callable

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, goal TEXT, status TEXT, result TEXT,
  hops INT DEFAULT 0, calls INT DEFAULT 0, updated REAL,
  tokens INT DEFAULT 0, gpu_hours REAL DEFAULT 0, started REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, sender TEXT, recipient TEXT,
  content TEXT, status TEXT, attempts INT DEFAULT 0, lease_until REAL DEFAULT 0,
  error TEXT, idem TEXT UNIQUE, created REAL, dead_at REAL);
CREATE INDEX IF NOT EXISTS ix_inbox ON messages(recipient, status, id);
CREATE TABLE IF NOT EXISTS artifacts(
  run_id TEXT, key TEXT, content TEXT, author TEXT, updated REAL,
  PRIMARY KEY(run_id, key));
CREATE TABLE IF NOT EXISTS nodes(
  name TEXT PRIMARY KEY, can_message TEXT, can_finish INT, updated REAL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts REAL, agent TEXT, kind TEXT, detail TEXT);
"""

# Columns added after the first release; ALTERed into older databases on open.
_ADDED_COLUMNS = {
    "runs": {"tokens": "INT DEFAULT 0", "gpu_hours": "REAL DEFAULT 0", "started": "REAL"},
    "nodes": {"requires": "TEXT DEFAULT '{}'"},  # the inputs a node declares, for steers from any process
    "messages": {"dead_at": "REAL"},  # when it died: a dead run's last error is the latest (codex round 10, row 4)
}


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=5000")
    return db


class Store:
    """The mailbox database: runs, messages, artifacts, events. Disposable."""

    def __init__(self, path: str, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.db = connect(path)
        self.db.executescript(SCHEMA_SQL)
        for table, cols in _ADDED_COLUMNS.items():
            have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
            for name, decl in cols.items():
                if name not in have:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")

    def tx(self):
        return _Tx(self.db)

    @contextlib.contextmanager
    def own_tx(self):
        """A transaction on a connection of its own, for use from another thread: the shared connection's
        transactions would interleave with the event loop's statements (heartbeat renewals)."""
        db = connect(self.path)
        try:
            with _Tx(db):
                yield db
        finally:
            db.close()

    def log(self, run_id, agent, kind, detail=""):
        self.db.execute(
            "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
            (run_id, self.clock(), agent, kind, detail),
        )

    def close(self):
        """Close the connection, so the file (and its WAL) can be deleted, also on Windows."""
        try:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        self.db.close()


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, exc_type, *_):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")
