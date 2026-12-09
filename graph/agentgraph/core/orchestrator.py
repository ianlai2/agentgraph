from __future__ import annotations

import asyncio
import json
import sqlite3
import time

from .control import HUMAN, Control, _enqueue
from .store import Store
from .types import AgentInput, Limits, Node


class Orchestrator:
    def __init__(self, nodes: list[Node], db_path: str = "agentgraph.db", limits: Limits | None = None):
        self.nodes = {n.name: n for n in nodes}
        for n in nodes:
            bad = [t for t in n.can_message if t not in self.nodes and t != HUMAN]
            if bad:
                raise ValueError(f"{n.name} has edges to unknown nodes {bad}")
        self.store = Store(db_path)
        self.control = Control(self.store)
        with self.store.tx() as db:
            for n in nodes:
                db.execute(
                    "INSERT OR REPLACE INTO nodes VALUES(?,?,?,?)",
                    (n.name, json.dumps(n.can_message), int(n.can_finish), time.time()),
                )
        self.limits = limits or Limits()
        self._wake = {name: asyncio.Event() for name in self.nodes}
        self._done: dict[str, asyncio.Event] = {}
        self._tasks: list[asyncio.Task] = []

    # ---- public API -------------------------------------------------------
    def start_run(self, goal: str, entry: str) -> str:
        run_id = self.control.start_run(goal, entry)
        self._done[run_id] = asyncio.Event()
        self._wake[entry].set()
        return run_id

    def ping(self, run_id: str, to: str, content: str, sender: str = HUMAN):
        self.control.ping(run_id, to, content, sender)
        if to in self._wake:
            self._wake[to].set()

    async def wait(self, run_id: str, timeout: float | None = None) -> sqlite3.Row:
        """Wait until the run ends (done, failed, stalled or cancelled)."""
        ev = self._done.setdefault(run_id, asyncio.Event())
        await asyncio.wait_for(ev.wait(), timeout)
        return self.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()

    def start(self):
        for node in self.nodes.values():
            for i in range(node.concurrency):
                self._tasks.append(asyncio.create_task(self._worker(node), name=f"{node.name}#{i}"))
        self._tasks.append(asyncio.create_task(self._watchdog(), name="watchdog"))

    async def stop(self):
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # ---- internals --------------------------------------------------------
    def _claim(self, agent: str) -> list[sqlite3.Row]:
        """Lease every ready message for the oldest pending run in this agent's inbox."""
        now = time.time()
        with self.store.tx() as db:
            row = db.execute(
                "SELECT m.run_id FROM messages m JOIN runs r ON r.id=m.run_id"
                " WHERE m.recipient=? AND r.status='running' AND"
                " (m.status='queued' OR (m.status='leased' AND m.lease_until<?))"
                " ORDER BY m.id LIMIT 1",
                (agent, now),
            ).fetchone()
            if not row:
                return []
            return db.execute(
                "UPDATE messages SET status='leased', lease_until=?, attempts=attempts+1"
                " WHERE recipient=? AND run_id=? AND"
                " (status='queued' OR (status='leased' AND lease_until<?))"
                " RETURNING *",
                (now + self.limits.lease_seconds, agent, row["run_id"], now),
            ).fetchall()

    async def _worker(self, node: Node):
        while True:
            batch = self._claim(node.name)
            if not batch:
                self._wake[node.name].clear()
                try:
                    await asyncio.wait_for(self._wake[node.name].wait(), self.limits.poll_seconds)
                except TimeoutError:
                    pass
                continue
            await self._handle(node, sorted(batch, key=lambda r: r["id"]))

    async def _handle(self, node: Node, batch: list[sqlite3.Row]):
        run_id = batch[0]["run_id"]
        ids = [m["id"] for m in batch]
        run = self.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if run["calls"] >= self.limits.max_calls:
            return self._finish(run_id, "failed", f"call budget ({self.limits.max_calls}) exhausted")
        self.store.db.execute("UPDATE runs SET calls=calls+1 WHERE id=?", (run_id,))
        arts = {
            r["key"]: r["content"]
            for r in self.store.db.execute("SELECT key, content FROM artifacts WHERE run_id=?", (run_id,))
        }
        inp = AgentInput(
            run_id,
            run["goal"],
            node.name,
            node.system,
            [{"from": m["sender"], "content": m["content"]} for m in batch],
            arts,
            node.can_message,
            node.can_finish,
        )
        self.store.log(run_id, node.name, "invoke", json.dumps([m["sender"] for m in batch]))
        try:
            action = await node.provider.act(inp)
            self._validate(node, action)
        except Exception as e:  # noqa: BLE001 - any provider failure is retryable
            return self._fail_batch(node, run_id, batch, repr(e))

        woken = set()
        with self.store.tx() as db:
            st = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
            if st not in ("running", "paused"):
                return  # cancelled remotely mid-call: discard the action
            for a in action.get("artifacts", []):
                db.execute(
                    "INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?,?)",
                    (run_id, a["key"], a["content"], node.name, time.time()),
                )
            for s in action.get("send", []):
                if (
                    s["to"] == HUMAN
                    and db.execute(  # don't ask the human the same open question twice
                        "SELECT 1 FROM messages WHERE run_id=? AND recipient=? AND status='queued' AND content=?",
                        (run_id, HUMAN, s["content"]),
                    ).fetchone()
                ):
                    continue
                _enqueue(db, run_id, node.name, s["to"], s["content"], parent=ids[-1])
                if s["to"] in self._wake:
                    woken.add(s["to"])
            db.execute(f"UPDATE messages SET status='done' WHERE id IN ({','.join('?' * len(ids))})", ids)
            hops = db.execute("SELECT hops FROM runs WHERE id=?", (run_id,)).fetchone()["hops"]
        self.store.log(
            run_id,
            node.name,
            "act",
            json.dumps(
                {
                    "notes": action.get("notes"),
                    "send": [s["to"] for s in action.get("send", [])],
                    "artifacts": [a["key"] for a in action.get("artifacts", [])],
                }
            ),
        )
        if action.get("final"):
            return self._finish(run_id, "done", action["final"])
        if hops > self.limits.max_hops:
            return self._finish(run_id, "failed", f"hop limit ({self.limits.max_hops}) exceeded")
        for t in woken:
            self._wake[t].set()

    def _validate(self, node: Node, action: dict):
        if not isinstance(action, dict):
            raise ValueError("action is not an object")
        for s in action.get("send", []):
            if s.get("to") not in node.can_message:
                raise ValueError(f"{node.name} may not message {s.get('to')!r}; allowed: {node.can_message}")
        if action.get("final") and not node.can_finish:
            raise ValueError(f"{node.name} is not allowed to finish the run")

    def _fail_batch(self, node, run_id, batch, err):
        self.store.log(run_id, node.name, "error", err)
        now = time.time()
        with self.store.tx() as db:
            for m in batch:
                if m["attempts"] >= self.limits.max_attempts:
                    db.execute("UPDATE messages SET status='dead', error=? WHERE id=?", (err, m["id"]))
                else:  # exponential backoff: hold the lease, the claim query retries it once it expires
                    delay = min(self.limits.lease_seconds, self.limits.retry_base * 2 ** (m["attempts"] - 1))
                    db.execute("UPDATE messages SET lease_until=?, error=? WHERE id=?", (now + delay, err, m["id"]))

    def _finish(self, run_id, status, result):
        with self.store.tx() as db:
            cur = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
            if cur not in ("running", "paused"):
                return
            db.execute(
                "UPDATE runs SET status=?, result=?, updated=? WHERE id=?", (status, result, time.time(), run_id)
            )
            db.execute(
                "UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')", (run_id,)
            )
        self.store.log(run_id, "orchestrator", status, result)
        self._done.setdefault(run_id, asyncio.Event()).set()

    async def _watchdog(self):
        """Wake agents with expired leases; fail runs that went quiet without finishing."""
        while True:
            await asyncio.sleep(self.limits.poll_seconds)
            now = time.time()
            for r in self.store.db.execute(
                "SELECT DISTINCT recipient FROM messages WHERE status='leased' AND lease_until<?", (now,)
            ):
                if r["recipient"] in self._wake:
                    self._wake[r["recipient"]].set()
            for rid, ev in self._done.items():
                st = self.store.db.execute("SELECT status FROM runs WHERE id=?", (rid,)).fetchone()
                if st and st["status"] in ("done", "failed", "cancelled"):
                    ev.set()
            for run in self.store.db.execute("SELECT id, updated FROM runs WHERE status='running'").fetchall():
                live = self.store.db.execute(
                    "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')", (run["id"],)
                ).fetchone()["c"]
                if not live and now - run["updated"] > self.limits.stall_seconds:
                    dead = self.store.db.execute(
                        "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status='dead'", (run["id"],)
                    ).fetchone()["c"]
                    self._finish(
                        run["id"],
                        "stalled",
                        f"no pending messages and no final answer ({dead} dead-lettered);"
                        " send an instruction from the console to revive it",
                    )
