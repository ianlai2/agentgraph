from __future__ import annotations

import hashlib
import json
import time
import uuid

from .store import Store

HUMAN = "human"  # special mailbox: agents may ask the operator; replies come from the console
DEAD_LETTERED = "dead_lettered"  # went quiet because a message was dead-lettered (run-ends 2.1)
# A run that went quiet, which an operator can revive, resume or cancel
QUIET = ("stalled", DEAD_LETTERED)
AWAITING = "awaiting_acceptance"  # a run whose gate was not isolated, stopped until the human decides
ACCEPTED = "accepted"  # how such a run ends when the human accepts it: never `done`, never a pass
ACCEPTED_END = "[accepted by the human gate (test gate inconclusive)]"
REJECTED_END = "[rejected by the human gate]"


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


def missing_inputs(name: str, requires: dict[str, list[str]], board: dict[str, str]) -> str:
    """Describe what node `name` needs (`requires`) that the board lacks; empty when nothing is missing."""
    problems = []
    for key, fields in requires.items():
        if key not in board:
            problems.append(f"artifact {key!r} is missing")
            continue
        try:
            doc = json.loads(board[key])
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            problems.append(f"artifact {key!r} is not a JSON object with fields {fields}")
            continue
        if absent := [f for f in fields if not (isinstance(doc.get(f), str) and doc[f])]:
            problems.append(f"artifact {key!r} lacks {', '.join(map(repr, absent))}")
    if not problems:
        return ""
    return f"{name} needs {'; '.join(problems)}"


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
                "INSERT INTO runs(id,goal,status,updated,started) VALUES(?,?,?,?,?)",
                (run_id, goal, "running", self.store.clock(), self.store.clock()),
            )
            _enqueue(db, run_id, "user", entry, goal, now=self.store.clock())
        self.store.log(run_id, "user", "start", f"-> {entry}: {goal}")
        return run_id

    def ping(self, run_id: str, to: str, content: str, sender: str = HUMAN):
        """Steer a live run: send an instruction to any agent whose declared inputs are present. Also
        answers the open questions that agent asked the human."""
        with self.store.tx() as db:
            st = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not st or st["status"] not in ("running", "paused", *QUIET):
                raise ValueError(f"run {run_id} has ended")
            self._check_agent(db, to)
            row = db.execute("SELECT requires FROM nodes WHERE name=?", (to,)).fetchone()
            requires = json.loads(row["requires"] or "{}") if row else {}
            if requires:
                board = {
                    r["key"]: r["content"]
                    for r in db.execute("SELECT key, content FROM artifacts WHERE run_id=?", (run_id,))
                }
                if missing := missing_inputs(to, requires, board):
                    raise ValueError(f"message to {to!r} refused: {missing}")
            if st["status"] in QUIET:  # a new instruction revives a run that went quiet
                db.execute("UPDATE runs SET status='running', updated=? WHERE id=?", (self.store.clock(), run_id))
            _enqueue(db, run_id, sender, to, content, now=self.store.clock())
            if sender == HUMAN:  # answers the questions the recipient asked you, and no one else's
                db.execute(
                    "UPDATE messages SET status='done' WHERE run_id=? AND recipient=? AND sender=? AND status='queued'",
                    (run_id, HUMAN, to),
                )
        self.store.log(run_id, sender, "steer", f"-> {to}: {content}")

    def accept(self, run_id: str) -> None:
        """The human gate accepts a run whose test gate was not isolated. It ends `accepted`, its result saying
        so; refused unless the run waits for exactly this, and void if what was verified changed since."""
        with self.store.tx() as db:
            asked = self._asked(db, run_id)
            db.execute(
                "UPDATE runs SET status=?, result=?, updated=? WHERE id=?",
                (ACCEPTED, f"{ACCEPTED_END} {asked['final']}", self.store.clock(), run_id),
            )
            self._answered(db, run_id)
            self.store.log(run_id, HUMAN, ACCEPTED, ACCEPTED_END)  # one commit with the end: notify reads it

    def reject(self, run_id: str, why: str = "") -> None:
        """The human gate rejects such a run: it ends failed."""
        with self.store.tx() as db:
            self._asked(db, run_id, check_unchanged=False)
            db.execute(
                "UPDATE runs SET status='failed', result=?, updated=? WHERE id=?",
                (f"{REJECTED_END} {why}".strip(), self.store.clock(), run_id),
            )
            self._answered(db, run_id)
            self.store.log(run_id, HUMAN, "failed", f"{REJECTED_END} {why}".strip())  # one commit with the end

    @staticmethod
    def _asked(db, run_id: str, check_unchanged: bool = True) -> dict:
        cur = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        if not cur or cur["status"] != AWAITING:
            raise ValueError(f"run {run_id} is {cur and cur['status']}, not {AWAITING}")
        ev = db.execute(
            "SELECT detail FROM events WHERE run_id=? AND kind=? ORDER BY id DESC LIMIT 1", (run_id, AWAITING)
        ).fetchone()
        asked = json.loads(ev["detail"])
        if check_unchanged:
            board = {
                r["key"]: r["content"]
                for r in db.execute("SELECT key, content FROM artifacts WHERE run_id=?", (run_id,))
            }
            if moved := [k for k, v in asked["artifacts"].items() if board.get(k) != v]:
                raise ValueError(
                    f"the {', '.join(map(repr, moved))} artifact changed since the question; an acceptance now "
                    "would not be for what was verified"
                )
        return asked

    @staticmethod
    def _answered(db, run_id: str) -> None:
        db.execute(
            "UPDATE messages SET status='done' WHERE run_id=? AND recipient=? AND status='queued'", (run_id, HUMAN)
        )

    def set_status(self, run_id: str, status: str):
        allowed = {
            "paused": ("running",),
            "running": ("paused", *QUIET),
            "cancelled": ("running", "paused", *QUIET, AWAITING),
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
