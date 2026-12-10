from __future__ import annotations

import hashlib
import time
import uuid

from .store import Store

HUMAN = "human"  # special mailbox: agents may ask the operator; replies come from the console


def _enqueue(db, run_id, sender, recipient, content, parent=None, now: float | None = None) -> bool:
    """Queue a message. Idempotent per (run, parent, sender, recipient, content) when a parent is given.
    Returns True if a new message was stored; only new messages count as hops."""
    now = time.time() if now is None else now
    idem = hashlib.sha256(f"{run_id}|{parent}|{sender}|{recipient}|{content}|{parent or now}".encode()).hexdigest()
    cur = db.execute(
        "INSERT OR IGNORE INTO messages(run_id,sender,recipient,content,status,idem,created)"
        " VALUES(?,?,?,?,'queued',?,?)",
        (run_id, sender, recipient, content, idem, now),
    )
    if cur.rowcount != 1:
        return False
    db.execute("UPDATE runs SET hops=hops+1, updated=? WHERE id=?", (now, run_id))
    return True


class Control:
    """Steering operations. Pure DB writes, so they work from any process or device;
    workers pick them up on their next wake or poll."""

    def __init__(self, store: Store):
        self.store = store

    @staticmethod
    def _check_agent(db, name: str) -> None:
        """Refuse a recipient no worker serves: it would sit queued forever. Skipped until a graph has
        registered its nodes (an empty table means no orchestrator has opened this database yet)."""
        known = {r[0] for r in db.execute("SELECT name FROM nodes")}
        if known and name not in known and name != HUMAN:
            raise ValueError(f"unknown agent {name!r}; agents: {sorted(known)}")

    def start_run(self, goal: str, entry: str) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self.store.tx() as db:
            self._check_agent(db, entry)
            db.execute(
                "INSERT INTO runs(id,goal,status,updated) VALUES(?,?,?,?)",
                (run_id, goal, "running", self.store.clock()),
            )
            _enqueue(db, run_id, "user", entry, goal, now=self.store.clock())
        self.store.log(run_id, "user", "start", f"-> {entry}: {goal}")
        return run_id

    def ping(self, run_id: str, to: str, content: str, sender: str = HUMAN):
        """Steer a live run: send an instruction to any agent. Also answers
        any open questions agents asked the human."""
        with self.store.tx() as db:
            st = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not st or st["status"] not in ("running", "paused", "stalled"):
                raise ValueError(f"run {run_id} has ended")
            self._check_agent(db, to)
            if st["status"] == "stalled":  # a new instruction revives a stalled run
                db.execute("UPDATE runs SET status='running', updated=? WHERE id=?", (self.store.clock(), run_id))
            _enqueue(db, run_id, sender, to, content, now=self.store.clock())
            if sender == HUMAN:
                db.execute(
                    "UPDATE messages SET status='done' WHERE run_id=? AND recipient=? AND status='queued'",
                    (run_id, HUMAN),
                )
        self.store.log(run_id, sender, "steer", f"-> {to}: {content}")

    def set_status(self, run_id: str, status: str):
        allowed = {
            "paused": ("running",),
            "running": ("paused", "stalled"),
            "cancelled": ("running", "paused", "stalled"),
        }
        if status not in allowed:
            raise ValueError(f"bad status {status}")
        with self.store.tx() as db:
            cur = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not cur or cur["status"] not in allowed[status]:
                raise ValueError(f"cannot go from {cur and cur['status']} to {status}")
            db.execute("UPDATE runs SET status=?, updated=? WHERE id=?", (status, self.store.clock(), run_id))
            if status == "cancelled":
                db.execute(
                    "UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')", (run_id,)
                )
        self.store.log(run_id, HUMAN, status)
