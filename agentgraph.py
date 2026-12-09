"""
agentgraph: asynchronous, durable, multi-provider agent graph orchestration.

Model
-----
* A Graph is a set of nodes (agents). Each node lists the nodes it may message
  (its edges). Edges are permissions, not a fixed pipeline: agents decide at
  runtime whom to ping, so the actual flow can branch, loop and fan in.
* Every message is a row in a durable mailbox (SQLite here; swap in Postgres,
  Redis Streams or NATS for multi-host). Workers lease messages, so a crashed
  worker's message is retried after its lease expires.
* A worker drains *all* queued messages for one (agent, run) at once, which
  coalesces bursts of pings and gives natural fan-in.
* Agents answer with a structured Action (JSON schema): messages to send,
  artifacts to write to the shared board, and an optional final answer.
  Large content lives in artifacts; messages reference artifacts by key.
* Guards: edge validation, hop limit per run, call budget per run, retry
  limit with dead-lettering, stall detection, idempotent sends.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

# --------------------------------------------------------------------------- #
# Action contract every agent (any provider) must return
# --------------------------------------------------------------------------- #
ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "notes": {"type": "string", "description": "One-line summary of what you did."},
        "send": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["to", "content"],
                "additionalProperties": False,
            },
        },
        "artifacts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["key", "content"],
                "additionalProperties": False,
            },
        },
        "final": {"type": "string", "description": "Final answer for the run, or empty string."},
    },
    "required": ["notes", "send", "artifacts", "final"],
    "additionalProperties": False,
}


@dataclass
class AgentInput:
    run_id: str
    goal: str
    agent: str
    system: str
    inbox: list[dict]           # messages being handled now (sender, content)
    artifacts: dict[str, str]   # shared board for this run
    can_message: list[str]
    can_finish: bool


class Provider(Protocol):
    async def act(self, inp: AgentInput) -> dict: ...


@dataclass
class Node:
    name: str
    provider: Provider
    system: str
    can_message: list[str] = field(default_factory=list)
    can_finish: bool = False
    concurrency: int = 1


@dataclass
class Limits:
    max_hops: int = 50          # total messages per run
    max_calls: int = 40         # total agent invocations per run
    max_attempts: int = 5       # per message before dead-letter
    retry_base: float = 2.0     # seconds; doubles each attempt (capped at lease_seconds)
    lease_seconds: float = 120  # must exceed the slowest model call
    poll_seconds: float = 1.0   # fallback poll for cross-process senders
    stall_seconds: float = 5.0  # idle time before a run is declared stalled


# --------------------------------------------------------------------------- #
# Durable store
# --------------------------------------------------------------------------- #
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


HUMAN = "human"  # special mailbox: agents may ask the operator; replies come from the console


def _enqueue(db, run_id, sender, recipient, content, parent=None):
    idem = hashlib.sha256(f"{run_id}|{parent}|{sender}|{recipient}|{content}|{parent or time.time()}".encode()).hexdigest()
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
            db.execute("INSERT INTO runs(id,goal,status,updated) VALUES(?,?,?,?)",
                       (run_id, goal, "running", time.time()))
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
                db.execute("UPDATE messages SET status='done' WHERE run_id=? AND recipient=? AND status='queued'",
                           (run_id, HUMAN))
        self.store.log(run_id, sender, "steer", f"-> {to}: {content}")

    def set_status(self, run_id: str, status: str):
        allowed = {"paused": ("running",), "running": ("paused", "stalled"), "cancelled": ("running", "paused", "stalled")}
        if status not in allowed:
            raise ValueError(f"bad status {status}")
        with self.store.tx() as db:
            cur = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not cur or cur["status"] not in allowed[status]:
                raise ValueError(f"cannot go from {cur and cur['status']} to {status}")
            db.execute("UPDATE runs SET status=?, updated=? WHERE id=?", (status, time.time(), run_id))
            if status == "cancelled":
                db.execute("UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')",
                           (run_id,))
        self.store.log(run_id, HUMAN, status)


class _Tx:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, exc_type, *_):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")


# --------------------------------------------------------------------------- #
# Orchestrator
# --------------------------------------------------------------------------- #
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
                db.execute("INSERT OR REPLACE INTO nodes VALUES(?,?,?,?)",
                           (n.name, json.dumps(n.can_message), int(n.can_finish), time.time()))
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
                " ORDER BY m.id LIMIT 1", (agent, now)).fetchone()
            if not row:
                return []
            return db.execute(
                "UPDATE messages SET status='leased', lease_until=?, attempts=attempts+1"
                " WHERE recipient=? AND run_id=? AND"
                " (status='queued' OR (status='leased' AND lease_until<?))"
                " RETURNING *", (now + self.limits.lease_seconds, agent, row["run_id"], now)).fetchall()

    async def _worker(self, node: Node):
        while True:
            batch = self._claim(node.name)
            if not batch:
                self._wake[node.name].clear()
                try:
                    await asyncio.wait_for(self._wake[node.name].wait(), self.limits.poll_seconds)
                except asyncio.TimeoutError:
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
        arts = {r["key"]: r["content"] for r in self.store.db.execute(
            "SELECT key, content FROM artifacts WHERE run_id=?", (run_id,))}
        inp = AgentInput(run_id, run["goal"], node.name, node.system,
                         [{"from": m["sender"], "content": m["content"]} for m in batch],
                         arts, node.can_message, node.can_finish)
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
                db.execute("INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?,?)",
                           (run_id, a["key"], a["content"], node.name, time.time()))
            for s in action.get("send", []):
                if s["to"] == HUMAN and db.execute(  # don't ask the human the same open question twice
                        "SELECT 1 FROM messages WHERE run_id=? AND recipient=? AND status='queued' AND content=?",
                        (run_id, HUMAN, s["content"])).fetchone():
                    continue
                _enqueue(db, run_id, node.name, s["to"], s["content"], parent=ids[-1])
                if s["to"] in self._wake:
                    woken.add(s["to"])
            db.execute(f"UPDATE messages SET status='done' WHERE id IN ({','.join('?' * len(ids))})", ids)
            hops = db.execute("SELECT hops FROM runs WHERE id=?", (run_id,)).fetchone()["hops"]
        self.store.log(run_id, node.name, "act", json.dumps(
            {"notes": action.get("notes"), "send": [s["to"] for s in action.get("send", [])],
             "artifacts": [a["key"] for a in action.get("artifacts", [])]}))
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
            db.execute("UPDATE runs SET status=?, result=?, updated=? WHERE id=?",
                       (status, result, time.time(), run_id))
            db.execute("UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')",
                       (run_id,))
        self.store.log(run_id, "orchestrator", status, result)
        self._done.setdefault(run_id, asyncio.Event()).set()

    async def _watchdog(self):
        """Wake agents with expired leases; fail runs that went quiet without finishing."""
        while True:
            await asyncio.sleep(self.limits.poll_seconds)
            now = time.time()
            for r in self.store.db.execute(
                    "SELECT DISTINCT recipient FROM messages WHERE status='leased' AND lease_until<?", (now,)):
                if r["recipient"] in self._wake:
                    self._wake[r["recipient"]].set()
            for rid, ev in self._done.items():
                st = self.store.db.execute("SELECT status FROM runs WHERE id=?", (rid,)).fetchone()
                if st and st["status"] in ("done", "failed", "cancelled"):
                    ev.set()
            for run in self.store.db.execute("SELECT id, updated FROM runs WHERE status='running'").fetchall():
                live = self.store.db.execute(
                    "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')",
                    (run["id"],)).fetchone()["c"]
                if not live and now - run["updated"] > self.limits.stall_seconds:
                    dead = self.store.db.execute(
                        "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status='dead'",
                        (run["id"],)).fetchone()["c"]
                    self._finish(run["id"], "stalled",
                                 f"no pending messages and no final answer ({dead} dead-lettered);"
                                 " send an instruction from the console to revive it")


# --------------------------------------------------------------------------- #
# Prompt shared by every LLM provider
# --------------------------------------------------------------------------- #
def render_prompt(inp: AgentInput, inline_limit: int = 12000) -> str:
    """Progressive disclosure: every agent sees an index of the board, but only
    artifacts referenced as `key` in its new messages are inlined in full."""
    inbox = "\n".join(f"[from {m['from']}] {m['content']}" for m in inp.inbox)
    wanted = {k for k in inp.artifacts if f"`{k}`" in inbox}
    index = "\n".join(f"- `{k}` ({len(v)} chars): {v[:80].splitlines()[0] if v else ''}"
                      for k, v in inp.artifacts.items()) or "(none)"
    full = "\n".join(f"--- artifact `{k}` ---\n{inp.artifacts[k][:inline_limit]}" for k in sorted(wanted))
    arts = index + (f"\n\nReferenced artifacts:\n{full}" if full else
                    "\n(Ask the author to reference an artifact as `key` if you need its full content.)")
    return (
        f"You are agent `{inp.agent}` in a multi-agent team working asynchronously.\n"
        f"Run goal: {inp.goal}\n\n"
        f"Shared artifacts:\n{arts}\n\n"
        f"New messages for you:\n{inbox}\n\n"
        f"Agents you may message: {inp.can_message or 'none'}.\n"
        + ("Messages from `human` are operator instructions: they override earlier plans.\n")
        + (f"Message `{HUMAN}` only if you are blocked on a decision only they can make.\n"
           if HUMAN in inp.can_message else "")
        + ("You may end the run by setting `final` to the complete answer.\n" if inp.can_finish
           else "You cannot end the run; leave `final` empty.\n")
        + "Put large content in `artifacts` and refer to it as `key` (in backticks) in messages; "
          "the recipient sees full content only for keys you reference. "
          "Send a message only when the recipient needs to act. "
          "Reply with JSON matching the schema."
    )


# --------------------------------------------------------------------------- #
# Provider adapters
# --------------------------------------------------------------------------- #
class ClaudeProvider:
    """Anthropic SDK (pip install anthropic)."""

    def __init__(self, model: str = "claude-opus-5-5", effort: str = "medium"):
        import anthropic
        self.client = anthropic.AsyncAnthropic()
        self.model, self.effort = model, effort

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.beta.messages.create(
            model=self.model,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # re-run on a fallback model if a safety classifier declines
            system=inp.system,
            messages=[{"role": "user", "content": render_prompt(inp)}],
            output_config={"effort": self.effort,
                           "format": {"type": "json_schema", "schema": ACTION_SCHEMA}},
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"refused: {resp.stop_details}")
        text = next(b.text for b in resp.content if b.type == "text")
        return json.loads(text)


class OpenAIProvider:
    """OpenAI SDK (pip install openai). Not exercised here: verify against your SDK version."""

    def __init__(self, model: str):
        from openai import AsyncOpenAI
        self.client, self.model = AsyncOpenAI(), model

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": inp.system},
                      {"role": "user", "content": render_prompt(inp)}],
            response_format={"type": "json_schema",
                             "json_schema": {"name": "action", "strict": True, "schema": ACTION_SCHEMA}},
        )
        return json.loads(resp.choices[0].message.content)


class GeminiProvider:
    """Google Gen AI SDK (pip install google-genai). Not exercised here: verify against your SDK version."""

    def __init__(self, model: str):
        from google import genai
        self.client, self.model = genai.Client(), model

    async def act(self, inp: AgentInput) -> dict:
        resp = await self.client.aio.models.generate_content(
            model=self.model,
            contents=render_prompt(inp),
            config={"system_instruction": inp.system, "response_mime_type": "application/json"},
        )
        return json.loads(resp.text)


def provider_from_spec(spec: str) -> Provider:
    """'claude:claude-opus-5-5@high', 'openai:<model>', 'gemini:<model>'."""
    kind, _, rest = spec.partition(":")
    model, _, effort = rest.partition("@")
    if kind == "claude":
        return ClaudeProvider(model or "claude-opus-5-5", effort or "medium")
    if not model:
        raise ValueError(f"{spec!r}: give a model id, e.g. {kind}:<model>")
    if kind == "openai":
        return OpenAIProvider(model)
    if kind == "gemini":
        return GeminiProvider(model)
    raise ValueError(f"unknown provider in {spec!r}; use claude, openai or gemini")
