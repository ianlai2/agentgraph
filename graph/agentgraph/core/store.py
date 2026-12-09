from __future__ import annotations

import sqlite3
import time

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs(
  id TEXT PRIMARY KEY, goal TEXT, status TEXT, result TEXT,
  hops INT DEFAULT 0, calls INT DEFAULT 0, updated REAL);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, sender TEXT, recipient TEXT,
  content TEXT, status TEXT, attempts INT DEFAULT 0, lease_until REAL DEFAULT 0,
  error TEXT, idem TEXT UNIQUE, created REAL);
CREATE INDEX IF NOT EXISTS ix_inbox ON messages(recipient, status, id);
CREATE TABLE IF NOT EXISTS artifacts(
  run_id TEXT, key TEXT, content TEXT, author TEXT, updated REAL,
  PRIMARY KEY(run_id, key));
CREATE TABLE IF NOT EXISTS nodes(
  name TEXT PRIMARY KEY, can_message TEXT, can_finish INT, updated REAL);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, ts REAL, agent TEXT, kind TEXT, detail TEXT);
"""


class Store:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript(SCHEMA_SQL)

    def tx(self):
        return _Tx(self.db)

    def log(self, run_id, agent, kind, detail=""):
        self.db.execute(
            "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
            (run_id, time.time(), agent, kind, detail),
        )


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, exc_type, *_):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")
