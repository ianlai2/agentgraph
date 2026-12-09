from __future__ import annotations

import hashlib
import time
import uuid

from .store import Store

HUMAN = "human"  # special mailbox: agents may ask the operator; replies come from the console


def _enqueue(db, run_id, sender, recipient, content, parent=None):
    idem = hashlib.sha256(
        f"{run_id}|{parent}|{sender}|{recipient}|{content}|{parent or time.time()}".encode()
    ).hexdigest()
    db.execute(
        "INSERT OR IGNORE INTO messages(run_id,sender,recipient,content,status,idem,created)"
        " VALUES(?,?,?,?,'queued',?,?)",
        (run_id, sender, recipient, content, idem, time.time()),
    )
    db.execute("UPDATE runs SET hops=hops+1, updated=? WHERE id=?", (time.time(), run_id))


class Control:
    """Steering operations. Pure DB writes, so they work from any process or device;
    workers pick them up on their next wake or poll."""

    def __init__(self, store: Store):
        self.store = store

    def start_run(self, goal: str, entry: str) -> str:
        run_id = uuid.uuid4().hex[:12]
        with self.store.tx() as db:
            db.execute(
                "INSERT INTO runs(id,goal,status,updated) VALUES(?,?,?,?)", (run_id, goal, "running", time.time())
            )
            _enqueue(db, run_id, "user", entry, goal)
        self.store.log(run_id, "user", "start", f"-> {entry}: {goal}")
        return run_id

    def ping(self, run_id: str, to: str, content: str, sender: str = HUMAN):
        """Steer a live run: send an instruction to any agent. Also answers
        any open questions agents asked the human."""
        with self.store.tx() as db:
            st = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not st or st["status"] not in ("running", "paused", "stalled"):
                raise ValueError(f"run {run_id} has ended")
            if st["status"] == "stalled":  # a new instruction revives a stalled run
                db.execute("UPDATE runs SET status='running' WHERE id=?", (run_id,))
            _enqueue(db, run_id, sender, to, content)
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
            db.execute("UPDATE runs SET status=?, updated=? WHERE id=?", (status, time.time(), run_id))
            if status == "cancelled":
                db.execute(
                    "UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')", (run_id,)
                )
        self.store.log(run_id, HUMAN, status)
