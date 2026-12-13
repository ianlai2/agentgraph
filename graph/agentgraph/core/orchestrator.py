from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

from .control import ACCEPTED, AWAITING, HUMAN, Control, _enqueue, missing_inputs
from .records import RunRecords
from .redaction import TOKEN_FILE, cut, redact, register_secret_file
from .store import Store
from .types import (
    HANDOFF,
    AgentInput,
    BudgetExceeded,
    EdgeViolation,
    GpuPool,
    InvalidAction,
    Limits,
    Node,
    PreconditionMissing,
    RunContext,
    RunnerFailure,
    RunResult,
    parse_commit,
)

HOP_LIMIT = "hop_limit"  # the action would have passed max_hops, so none of it was applied
# How much of a refusal the retry prompt repeats. Every refusal starts with its reason (the orchestrator's own
# words, or the CLI's error); what may follow is quoted agent output, up to the runner's output cap, which
# would grow every retry prompt by its size. 500 is runner hardening 4.1's bound, not a measured one. The run
# record keeps the whole refusal, redacted (steering, after the template's fourth live attempt).
PROMPT_ERROR_CHARS = 500
LIVE = ("running", "paused")  # run states in which an in-flight action may still be applied
# Every status a run can end with. notify and the console read this list, so a new one is never missed (C66).
# A finisher's `fail`: the run is over and its goal was not met (steering, after the template's fourth live attempt)
GOAL_FAILED = "goal_failed"
RUN_ENDS = (
    "done",
    "failed",
    "stalled",
    "inconclusive",
    "ungated",
    ACCEPTED,
    "timed_out",
    "dead_lettered",
    GOAL_FAILED,
)


class _LeaseLost(Exception):
    """Raised inside the apply transaction when the fencing token no longer matches."""


class _OverHops(Exception):
    """Raised inside the apply transaction when the action would pass the run's hop limit."""


NO_GATE = "_ended_without_a_test_gate"  # set by _validate on an accepted `final`; read when it is applied
# A verdict's gate: `pass`, `fail`, or `inconclusive` when no test gate ran (`none` in records made before
# runner hardening). Only `fail` and NULL block `final`; a run that ends inconclusive says so in its result.
NO_GATE_RAN = ("inconclusive", "none")
INCONCLUSIVE = "[inconclusive: no test gate ran]"
# A graph with no verifier: nothing checked the final, so it ends ungated, never done (codex, PR 5 row 1.2)
NO_VERIFIER = "[inconclusive: no verifier in the graph]"
# A checker (verifier, judge or auditor) from the same vendor as an implementer gives at most this, with or
# without --allow-same-vendor (the amendment of 2026-12-09); a run that ends on it ends `inconclusive`.
CHECKERS = ("verifier", "judge", "auditor")
SAME_VENDOR_VERDICT = "inconclusive (same vendor)"
SAME_VENDOR_END = "[inconclusive: same vendor]"
# Item E, the owner's rule: a test gate gives pass or fail only when it is isolated (it cannot write the
# trusted tree, registry, evidence or scoring code; no user credentials, no network), proven by a probe with
# canaries. A verifier reports, for each run, the identity its gate ran under (`gate_isolation` in its
# result); it counts only when that identity is an entry recorded here (gate isolation D4, 3.2), and none is
# until an entry lands in its own PR with the probe's evidence and the owner's review. Any other passing
# gate is "inconclusive (gate not isolated)" and the human gate decides, except under the operator's
# `--dogfood` (behind --allow-full), where it is accepted as such and never called a pass.


@dataclasses.dataclass(frozen=True)
class GateEntry:
    """D4: the backend's identity (as `agentgraph.runners.sandbox.Identity` names it, one format: core
    cannot import the runners) and the evidence the entry rests on: the probe's version, the CI run and
    the commit it ran at, and the kernel releases its clean probes ran on. The release is evidence, not
    identity (the kernel rule): on a release outside `kernels`, the gate counts only if the short probe ran
    first in the same job and was clean."""

    backend: str
    version: str
    os: str
    image: str
    flags: str
    probe: str
    ci_run: str
    commit: str
    kernels: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return " | ".join((self.backend, self.version, self.os, self.image, self.flags))


# The cached entry, for the owner's review (steering does not approve it): the rootless podman gate with the
# dependency cache mounted read-only at /deps. Its evidence is the `gate-probe` run named here, a run of the
# base's probe at the head of the branch this entry's PR targets (D4 point 6): clean, nothing reached, the write
# canary on the cache among the attempts; the same probe on a writable mount reached `write:cache`. The
# identity does not hold the lockfile: whether a cache covers a checkout is its own check (`covers`), so a
# checkout whose lockfile differs from the one the cache was built from is not isolated.
ISOLATED_GATES: frozenset[GateEntry] = frozenset(
    {
        GateEntry(
            backend="podman-rootless",
            version="5.7.0",
            os="Linux",
            image="mirror.gcr.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
            flags="b19c969620634a97",
            probe="cce2f0e7a606e9e534897c38072bfcb403a7488a",  # kernel_probe.py's blob id at `commit`
            ci_run="48757011328",
            commit="67bd12e2566ad224b6326e21ca245036343575d0",
            kernels=("7.0.0-1020-azure",),
        )
    }
)
KERNEL_PROBE_CLEAN = "clean"


def _entry(key: object) -> GateEntry | None:
    return next((e for e in ISOLATED_GATES if e.key == key), None)


def kernel_unseen(key: object, kernel: object) -> bool:
    """The kernel rule: the identity is an entry's, but no clean probe of that entry ran on this kernel
    release, so the verifier must run the short probe first, in the same job."""
    entry = _entry(key)
    return entry is not None and not (isinstance(kernel, str) and kernel and kernel in entry.kernels)


def gate_isolated(key: object, kernel: object, probe: object) -> bool:
    """A gate is isolated only when its identity is an entry's and its kernel release is one the entry's
    evidence covers or the short probe, run first in the same job, found clean. Nothing else stands in."""
    if _entry(key) is None:
        return False
    return not kernel_unseen(key, kernel) or probe == KERNEL_PROBE_CLEAN


NO_ENTRY = "no entry for this identity"
GATE_NOT_ISOLATED_EVENT = "gate_not_isolated"  # its detail: the verifier's one fixed reason (D3)
_KEY_FIELDS = ("backend", "version", "OS", "image", "flags")  # an entry's key, in order
NO_PROBE = "not run (no probe)"  # what `gate_facts` records when no probe is wired


def gate_reason(key: object, kernel: object, probe: object, probe_wired: bool) -> str | None:
    """Gate wiring D3: why a gate is not isolated, in fixed words, from what `gate_isolated` reads: its
    identity's key, its kernel release and its probe's result (None: not run yet). None exactly when the
    gate counts as isolated, a wired probe not yet run counting as clean (the dry run's view). The
    machine's own reasons (host sandbox, not Linux, podman missing or rootful, a cache that does not cover
    the checkout) are the sandbox's to give (`sandbox.gate_readiness`)."""
    if _entry(key) is None:
        if not ISOLATED_GATES:
            return f"{NO_ENTRY}: none is recorded"
        parts = str(key).split(" | ")

        def differs(e: GateEntry) -> list[str]:
            return [f for f, a, b in zip(_KEY_FIELDS, parts, e.key.split(" | "), strict=False) if a != b]

        nearest = min(sorted(ISOLATED_GATES, key=lambda e: e.key), key=lambda e: len(differs(e)))
        return f"{NO_ENTRY} (the nearest entry differs in {', '.join(differs(nearest)) or 'a substituted engine'})"
    if not kernel_unseen(key, kernel):
        return None
    release = kernel if isinstance(kernel, str) and kernel else "unknown"
    if probe == NO_PROBE or (probe is None and not probe_wired):
        return f"kernel {release} not covered and no probe wired"
    if probe is None or probe == KERNEL_PROBE_CLEAN:
        return None
    return f"kernel {release} not covered: its probe was {probe}"


GATE_ISOLATED_PASS = "pass (isolated)"
GATE_NOT_ISOLATED = "inconclusive (gate not isolated)"
GATE_DOGFOOD = "inconclusive (gate not isolated), accepted for dogfood"
# Gate wiring D2: the kernel probe reached a canary, so the test command never ran in the leaking sandbox; the
# human gate decides, as for any gate not isolated, and dogfood never accepts it (nothing was tested)
GATE_PROBE_FAILED = "inconclusive (gate not isolated: kernel probe reached a canary, test command not run)"
# Gate isolation 3.5: a job node runs agent-written code as a gate does. Its run record names the identity
# its backend reported only when that identity is a recorded entry; any other job, a failed or local one
# included, is "job not isolated". A record only: it changes neither what a job needs (--allow-full) nor
# how a run ends.
JOB_NOT_ISOLATED = "job not isolated"
DOGFOOD_END = f"[{GATE_DOGFOOD}]"
PASSABLE = (
    "pass",
    GATE_ISOLATED_PASS,
    GATE_NOT_ISOLATED,
    GATE_DOGFOOD,
    GATE_PROBE_FAILED,
    *NO_GATE_RAN,
)  # gates a final may follow
PASSING = ("pass", GATE_ISOLATED_PASS, GATE_NOT_ISOLATED, GATE_DOGFOOD)  # a runner's report of any is a plain pass


def check_graph(nodes: list[Node], limits: Limits) -> None:
    """Load-time validation: unique names, known edges, and the vendor gate (design D9)."""
    if limits.dogfood and not limits.allow_full:
        raise ValueError(
            "dogfood (accepting a gate that is not isolated) is only for agentgraph's own dogfood behind --allow-full"
        )
    names = [n.name for n in nodes]
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate node names in {names}")
    if HUMAN in names:
        raise ValueError(f"no agent may be named {HUMAN!r}: that mailbox belongs to the operator")
    for n in nodes:
        bad = [t for t in n.can_message if t not in names and t != HUMAN]
        if bad:
            raise ValueError(f"{n.name} has edges to unknown nodes {bad}")
    for n in nodes:
        if why := getattr(n.runner, "refused_why", None):  # no flag lifts it (codex on Windows, 2026-12-10)
            raise ValueError(f"agent {n.name!r} runs {n.runner.name}, and {why}")
        # A runner that does not declare these gets the unsafe answer (verification of 67c5697, item 2).
        if getattr(n.runner, "unprobed", True) and not limits.allow_unprobed:
            raise ValueError(
                f"agent {n.name!r} runs {n.runner.name}, and "
                f"{getattr(n.runner, 'unprobed_why', 'it does not declare `unprobed`')}; enable it explicitly with --allow-unprobed "
                "(Limits.allow_unprobed=True)"
            )
        levels = {n.permission, getattr(n.runner, "permission", None)}
        if "full" in levels and not limits.allow_full:
            raise ValueError(
                f"agent {n.name!r} asks for full permission (no sandbox, no approvals); "
                "enable it explicitly with --allow-full (Limits.allow_full=True)"
            )
        if getattr(n.runner, "runs_agent_code", True) and not limits.allow_full:
            raise ValueError(
                f"agent {n.name!r} runs code an agent wrote (a test command or test gate), as you and with "
                "no sandbox, or it does not declare `runs_agent_code`, so it counts as full permission; enable it explicitly with --allow-full "
                "(Limits.allow_full=True)"
            )
    for n in nodes:  # the vendor is the pinned model's; unknown is refused, with or without the override
        if _role(n) in ("implementer", *CHECKERS) and not getattr(n.runner, "vendor", None):
            raise ValueError(
                f"agent {n.name!r} ({_role(n)}) has no known vendor: "
                f"{getattr(n.runner, 'vendor_why', 'its runner names no vendor')}; the vendor gate needs it"
            )
    if limits.allow_same_vendor:
        return
    for c, i in same_vendor_pairs(nodes):
        raise ValueError(
            f"{_role(c)} {c.name!r} and implementer {i.name!r} both use vendor {c.runner.vendor!r}; "
            f"a {_role(c)} must use a different vendor. To accept this knowingly, pass "
            "--allow-same-vendor or set AGENTGRAPH_ALLOW_SAME_VENDOR=1 (recorded in every run record); "
            f"its passing verdict then counts only as {SAME_VENDOR_VERDICT!r}."
        )


def same_vendor_pairs(nodes: list[Node]) -> list[tuple[Node, Node]]:
    """(checker, implementer) pairs whose models come from one vendor."""
    impls = [n for n in nodes if _role(n) == "implementer"]
    return [
        (c, i)
        for c in nodes
        if _role(c) in CHECKERS
        for i in impls
        if getattr(c.runner, "vendor", None) and c.runner.vendor == getattr(i.runner, "vendor", None)
    ]


def _check_data_outside_workdirs(nodes: list[Node], paths: list[str]) -> None:
    """The mailbox, the run records and the console token beside them hold every message and the key to
    the console. A contained agent reads its whole working directory, so they must be outside it (7.2)."""
    for n in nodes:
        if not n.workdir:
            continue
        work = Path(n.workdir).resolve()
        for p in paths:
            data = Path(p).resolve().parent
            if data == work or work in data.parents:
                raise ValueError(
                    f"the mailbox directory {data} is inside agent {n.name!r}'s working directory {work}, "
                    "where the agent could read every message and the console token; put --db outside it"
                )


def _cap_verdict_artifact(action: dict) -> dict:
    """The `verdict` artifact the next agent reads says the pass counted only as inconclusive."""
    arts = [
        {**a, "content": f"{SAME_VENDOR_VERDICT} (a same-vendor checker's verdict, which said: {a['content']})"}
        if a.get("key") == "verdict"
        else a
        for a in action.get("artifacts", [])
    ]
    return {**action, "artifacts": arts}


def _role(node: Node) -> str:
    """A runner that knows its role (the handoff wrappers) decides it; a node label can't hide it."""
    return str(getattr(node.runner, "role", None) or node.role or "")


def _requires(node: Node) -> dict[str, list[str]]:
    """The artifacts (and their JSON fields) a node's runner needs before it can act."""
    return getattr(node.runner, "requires", None) or {}


def _named_commit(content: str | None) -> str | None:
    """The commit a handoff names: its `sha` when that parses as a commit id, else None."""
    try:
        sha = json.loads(content or "").get("sha")
    except (ValueError, AttributeError):
        return None
    return parse_commit(sha)


def _same_commit(have: object, want: object) -> bool:
    """Whether two values name one commit: both parse as commit ids, and the ids are equal."""
    commit = parse_commit(have)
    return commit is not None and commit == parse_commit(want)


def _missing(node: Node, board: dict[str, str]) -> str:
    """Describe what `node` needs that the board lacks; empty when nothing is missing."""
    return missing_inputs(node.name, _requires(node), board)


class Orchestrator:
    def __init__(
        self,
        nodes: list[Node],
        db_path: str = "agentgraph.db",
        limits: Limits | None = None,
        runs_db: str | None = None,
    ):
        limits = limits or Limits()
        if os.environ.get("AGENTGRAPH_ALLOW_SAME_VENDOR") == "1" and not limits.allow_same_vendor:
            limits = dataclasses.replace(limits, allow_same_vendor=True)
        self.limits = limits
        check_graph(nodes, limits)
        self.nodes = {n.name: n for n in nodes}
        self.same_vendor = {c.name for c, _ in same_vendor_pairs(nodes)}  # loaded only with the override
        # Reserved artifact keys and the nodes allowed to write each (review defect 6): a runner
        # declares `produces`, just as it declares `requires`; no other node may write those keys.
        self.producers: dict[str, list[str]] = {}
        for n in nodes:
            for key in sorted(getattr(n.runner, "produces", None) or ()):
                self.producers.setdefault(key, []).append(n.name)
        self.clock = limits.clock
        runs_db = runs_db or os.path.join(os.path.dirname(os.path.abspath(db_path)), "runs.db")
        _check_data_outside_workdirs(nodes, [db_path, runs_db])
        self.state_dir = os.path.join(os.path.dirname(os.path.abspath(db_path)), "state")
        register_secret_file(os.path.join(os.path.dirname(os.path.abspath(db_path)), TOKEN_FILE))
        self.store = Store(db_path, self.clock)
        self.records = RunRecords(runs_db, self.clock)
        self.control = Control(self.store)
        with self.store.tx() as db:
            for n in nodes:
                db.execute(
                    "INSERT OR REPLACE INTO nodes(name,can_message,can_finish,updated,requires) VALUES(?,?,?,?,?)",
                    (n.name, json.dumps(n.can_message), int(n.can_finish), self.clock(), json.dumps(_requires(n))),
                )
        self._wake = {name: asyncio.Event() for name in self.nodes}
        self._done: dict[str, asyncio.Event] = {}
        self._tasks: list[asyncio.Task] = []
        self._inflight: set[RunContext] = set()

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
        ev.clear() if self._status(run_id) in LIVE else ev.set()
        await asyncio.wait_for(ev.wait(), timeout)
        return self.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()

    def start(self):
        # Fresh events per event loop, so an orchestrator can be started again under a new loop.
        self._wake = {name: asyncio.Event() for name in self.nodes}
        self._done = {rid: asyncio.Event() for rid in self._done}
        for node in self.nodes.values():
            for i in range(node.concurrency):
                self._tasks.append(asyncio.create_task(self._worker(node), name=f"{node.name}#{i}"))
        self._tasks.append(asyncio.create_task(self._watchdog(), name="watchdog"))

    def workers(self) -> int:
        """How many worker tasks are running (the watchdog not counted)."""
        return sum(1 for t in self._tasks if t.get_name() != "watchdog" and not t.done())

    def close(self) -> None:
        """Close both databases, mailbox and run records, so their files can be deleted, also on Windows.
        Call it after stop()."""
        try:
            self.store.close()
        finally:
            self.records.close()

    async def stop(self):
        for ctx in list(self._inflight):  # shutdown: tell every runner to stop and kill its process tree
            ctx.cancel.set()
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    # ---- internals --------------------------------------------------------
    def _status(self, run_id: str) -> str | None:
        row = self.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        return row["status"] if row else None

    def _claim(self, agent: str) -> list[sqlite3.Row]:
        """Lease every ready message for the oldest pending run in this agent's inbox.
        Each claim bumps `attempts`, which is the batch's fencing token (design D4)."""
        now = self.clock()
        cap = self.limits.max_attempts
        with self.store.tx() as db:
            # An expired lease on the last attempt is dead, not reclaimed: its worker died without reporting
            # (a crash mid-call), and reclaiming it on every restart would never end (mailbox review, 1).
            why = f"lease expired on attempt {cap} of {cap}: the worker stopped without reporting"
            dead = db.execute(
                "UPDATE messages SET status='dead', error=?, dead_at=? WHERE recipient=? AND status='leased'"
                " AND lease_until<? AND attempts>=? AND run_id IN (SELECT id FROM runs WHERE status='running')"
                " RETURNING id, run_id",
                (why, now, agent, now, cap),
            ).fetchall()
            for d in dead:  # a dead worker ends in a recorded failure, not silence (steering: stop the line)
                db.execute(
                    "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
                    (d["run_id"], now, agent, "dead_letter", f"message {d['id']}: {why}"),
                )
            row = db.execute(
                "SELECT m.run_id FROM messages m JOIN runs r ON r.id=m.run_id"
                " WHERE m.recipient=? AND r.status='running' AND"
                " (m.status='queued' OR (m.status='leased' AND m.lease_until<?)) AND m.attempts<?"
                " ORDER BY m.id LIMIT 1",
                (agent, now, cap),
            ).fetchone()
            if not row:
                return []
            return db.execute(
                "UPDATE messages SET status='leased', lease_until=?, attempts=attempts+1"
                " WHERE recipient=? AND run_id=? AND"
                " (status='queued' OR (status='leased' AND lease_until<?)) AND attempts<?"
                " RETURNING *",
                (now + self.limits.lease_seconds, agent, row["run_id"], now, cap),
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
            try:
                await self._handle(node, sorted(batch, key=lambda r: r["id"]))
            except Exception as e:  # noqa: BLE001 - a bug in one batch must not kill the worker for good
                self.store.log(batch[0]["run_id"], node.name, "worker_error", repr(e)[:500])

    def _log_quietly(self, run_id: str, agent: str, kind: str, detail: str) -> None:
        """Log an event, or say on stderr that it could not: for paths that must go on even when the database
        is locked (re-verification of 9c7b703, item 4)."""
        try:
            self.store.log(run_id, agent, kind, detail)
        except Exception as e:  # noqa: BLE001 - the caller's work must go on
            print(f"agentgraph: could not log {kind} for run {run_id} ({agent}): {e!r}"[:300], file=sys.stderr)

    async def _heartbeat(self, run_id: str, fence: list[tuple[int, int]], ctx: RunContext, why: dict, until: float):
        """Extend the lease every lease/3 while the runner works; stop the runner if the run
        ended or the lease was reclaimed by someone else."""
        every = self.limits.lease_seconds / 3
        valid_until = until  # when the lease from the claim, or the last renewal that worked, runs out
        while True:
            await self.limits.sleep(every)
            started = self.clock()
            try:  # in a thread: SQLite can block for its busy timeout (re-verification of 9c7b703, item 2)
                renewed, ended = await self.limits.deadline(  # never past the lease it renews (item E)
                    asyncio.to_thread(self._renew, run_id, fence), max(0.0, valid_until - started)
                )
            except Exception as e:  # noqa: BLE001 - a lease we cannot renew is a lease we may have lost (review, 2)
                t = self.clock()  # after the call, which may have blocked past the lease (re-verification, item 1)
                if t + every < valid_until:  # the next try still lands before it runs out (verification, item 2)
                    self._log_quietly(run_id, ctx.agent, "heartbeat_error", f"{e!r}; retrying"[:500])
                    continue
                why["reason"] = "lease_lost"  # cancel before logging: the log can fail too (verification, item 1)
                ctx.cancel.set()
                self._log_quietly(run_id, ctx.agent, "heartbeat_error", repr(e)[:500])
                return
            valid_until = started + self.limits.lease_seconds  # the renewal set at least this
            if ended:
                why["reason"] = "cancelled"
                ctx.cancel.set()
                return
            if renewed < len(fence):
                why["reason"] = "lease_lost"
                ctx.cancel.set()
                return

    def _renew(self, run_id: str, fence: list[tuple[int, int]]) -> tuple[int, bool]:
        """Extend the batch's leases; returns (messages renewed, whether the run has ended)."""
        now = self.clock()
        with self.store.own_tx() as db:
            st = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
            if st not in LIVE:
                return 0, True
            renewed = sum(
                db.execute(
                    "UPDATE messages SET lease_until=? WHERE id=? AND status='leased' AND attempts=?",
                    (now + self.limits.lease_seconds, mid, token),
                ).rowcount
                for mid, token in fence
            )
        return renewed, False

    async def _handle(self, node: Node, batch: list[sqlite3.Row]):
        run_id = batch[0]["run_id"]
        fence = [(m["id"], m["attempts"]) for m in batch]
        run = self.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        arts = self._artifacts(run_id)
        if missing := _missing(node, arts):  # never invoke an agent without its input, nor spend a call on it
            err = f"{PreconditionMissing.__name__}: not invoked: {missing}"
            return self._fail_batch(node, run_id, fence, err, retry=False)
        if over := self._over_wall(run):  # the whole run's wall clock, before the call as the budgets are
            return self._finish(run_id, "timed_out", over)
        if run["calls"] >= self.limits.max_calls:
            return self._finish(run_id, "failed", f"call budget ({self.limits.max_calls}) exhausted")
        if over := self._over_budget(run_id):  # before the spend, so failing calls can't keep spending
            return self._finish(run_id, "failed", over)
        self.store.db.execute("UPDATE runs SET calls=calls+1 WHERE id=?", (run_id,))
        inp = AgentInput(
            run_id,
            run["goal"],
            node.name,
            node.system,
            [{"from": m["sender"], "content": m["content"]} for m in batch],
            arts,
            node.can_message,
            node.can_finish,
            "\n".join(dict.fromkeys(m["error"] for m in batch if m["error"])),
            tuple(sorted(_requires(node))),
        )
        pool = self._gpu_pool(run_id)
        ctx = RunContext(
            run_id,
            node.name,
            max(t for _, t in fence),
            node.workdir,
            pool.left,
            state_dir=self.state_dir,
            gpu_pool=pool,
        )
        self.store.log(run_id, node.name, "invoke", json.dumps([m["sender"] for m in batch]))

        why: dict[str, str] = {}
        self._inflight.add(ctx)
        hb = asyncio.create_task(self._heartbeat(run_id, fence, ctx, why, min(m["lease_until"] for m in batch)))
        t0 = time.monotonic()
        meta: dict = {}
        action: dict = {}
        err = ""
        stopping = False
        try:
            res = await asyncio.to_thread(node.runner.run, inp, ctx)
            if not isinstance(res, RunResult):
                raise InvalidAction(f"runner returned {type(res).__name__}, not a RunResult")
            meta = dict(res.meta or {})
            capped = node.name in self.same_vendor and meta.get("verdict") == "pass"
            if capped:  # at most inconclusive: in the record, the final gate and the verdict artifact
                meta["verdict"] = SAME_VENDOR_VERDICT
            if meta.get("gate_result") in PASSING:  # what it counts as, in the record and the final gate: a
                meta["gate_result"] = self._gate_pass(meta, meta["gate_result"])  # passing label is the
                # orchestrator's (row 1.4), never stronger than the runner reported
            action = self._validate(node, res.action, run_id, meta)
            if capped:
                action = _cap_verdict_artifact(action)
            outcome = "ok"
        except RunnerFailure as e:  # redacted: a CLI may echo a token in its error (runner hardening 4.1)
            outcome, err = e.outcome, f"{type(e).__name__}: {redact(str(e), limit=None)}"
        except Exception as e:  # noqa: BLE001 - an unexpected runner crash is a retryable runner error
            outcome, err = "runner_error", redact(repr(e), limit=None)
        except asyncio.CancelledError:  # workers stopping: record the call, then let the task end
            outcome, err, stopping = "cancelled", "workers stopped while the runner was working", True
        finally:
            hb.cancel()
            try:
                await asyncio.gather(hb, return_exceptions=True)
            except asyncio.CancelledError:  # stopped while winding down: still record the call (C26)
                stopping = True
            self._inflight.discard(ctx)
        wall = time.monotonic() - t0
        meta.setdefault("vendor", getattr(node.runner, "vendor", None))
        if getattr(node.runner, "reports_job_isolation", False):  # what a job's isolation counts as (3.5)
            meta["job_isolation"] = self._job_isolation(meta)
        else:  # only a job's is recorded
            meta.pop("job_isolation", None)

        woken: set[str] = set()
        hops = run["hops"]
        if why.get("reason"):  # we stopped this runner (run ended, lease lost or unrenewable): never apply
            outcome = why["reason"]
        elif outcome == "ok":
            outcome, woken, hops = self._apply(node, run_id, fence, action)
        self._account(run_id, meta, ctx)
        self.records.append(
            run_id=run_id,
            agent=node.name,
            attempt=ctx.attempt,
            runner=getattr(node.runner, "name", type(node.runner).__name__),
            outcome=outcome,
            wall_seconds=wall,
            meta=meta,
            detail=err,
            same_vendor_override=self.limits.allow_same_vendor,
        )
        if meta.get("gate_kernel_probe") == "fail":  # gate wiring D2: the sandbox leaks on this kernel
            self.store.log(run_id, node.name, "gate_probe_failed", str(meta.get("gate_probe_reached") or ""))
        if meta.get("gate_result") in (GATE_NOT_ISOLATED, GATE_DOGFOOD) and meta.get("gate_reason"):
            self.store.log(run_id, node.name, GATE_NOT_ISOLATED_EVENT, str(meta["gate_reason"]))  # gate wiring D3
        if stopping and outcome != "ok":  # the messages keep their lease and are retried after a restart
            raise asyncio.CancelledError
        try:
            self._after(node, run_id, fence, outcome, err, action, woken, hops)
        finally:
            if stopping:  # the action was applied: its effects above are complete; now let the task end (C26)
                raise asyncio.CancelledError

    def _after(self, node: Node, run_id: str, fence, outcome: str, err: str, action: dict, woken: set[str], hops: int):
        """Everything that follows a recorded call: retry or dead-letter, or log, finish and wake."""
        if outcome in ("cancelled", "lease_lost"):
            return
        if outcome == HOP_LIMIT:
            return self._finish(
                run_id, "failed", f"hop limit ({self.limits.max_hops}) reached: the last action was not applied"
            )
        if outcome == BudgetExceeded.outcome:  # a budget kill is never retried: a retry spends more (item E)
            self._fail_batch(node, run_id, fence, err, False)
            return self._finish(run_id, "failed", self._over_budget(run_id) or err)
        if outcome != "ok":
            return self._fail_batch(node, run_id, fence, err, retry=outcome != PreconditionMissing.outcome)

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
        if action.get("fail"):  # never a pass, so no gate or verdict is asked of it
            return self._finish(run_id, "goal_failed", action["fail"])
        if action.get("final"):
            mark = action.get(NO_GATE)
            if mark == SAME_VENDOR_END:
                self.store.log(run_id, "orchestrator", "note", "final accepted on a same-vendor checker's verdict")
                return self._finish(run_id, "inconclusive", f"{SAME_VENDOR_END} {action['final']}")
            if mark == NO_VERIFIER:
                self.store.log(run_id, "orchestrator", "note", "final accepted with no verifier in the graph")
                return self._finish(run_id, "ungated", f"{NO_VERIFIER} {action['final']}")
            if mark == INCONCLUSIVE:
                self.store.log(
                    run_id, "orchestrator", "note", "final accepted without a test gate (verifier had no test command)"
                )
                return self._finish(run_id, "ungated", f"{INCONCLUSIVE} {action['final']}")
            if mark == DOGFOOD_END:
                self.store.log(run_id, "orchestrator", "note", "final accepted for dogfood on a gate not isolated")
                return self._finish(run_id, ACCEPTED, f"{DOGFOOD_END} {action['final']}")
            if mark == AWAITING:
                return self._await_acceptance(run_id, action["final"])
            return self._finish(run_id, "done", action["final"])
        if over := self._over_budget(run_id):
            return self._finish(run_id, "failed", over)
        for t in woken:
            self._wake[t].set()

    def _apply(self, node: Node, run_id: str, fence, action: dict) -> tuple[str, set[str], int]:
        """Apply an action atomically, only if the run is live and we still hold every lease."""
        woken: set[str] = set()
        now = self.clock()
        try:
            with self.store.tx() as db:
                st = db.execute("SELECT status, hops FROM runs WHERE id=?", (run_id,)).fetchone()
                if st["status"] not in LIVE:
                    return "cancelled", woken, st["hops"]  # cancelled remotely mid-call: discard the action
                for mid, token in fence:
                    done = db.execute(
                        "UPDATE messages SET status='done' WHERE id=? AND status='leased' AND attempts=?", (mid, token)
                    )
                    if done.rowcount != 1:
                        raise _LeaseLost()  # rolls the whole transaction back
                for a in action.get("artifacts", []):
                    db.execute(
                        "INSERT OR REPLACE INTO artifacts VALUES(?,?,?,?,?)",
                        (run_id, a["key"], a["content"], node.name, now),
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
                    _enqueue(db, run_id, node.name, s["to"], s["content"], parent=fence[-1][0], now=now)
                    if s["to"] in self._wake:
                        woken.add(s["to"])
                hops = db.execute("SELECT hops FROM runs WHERE id=?", (run_id,)).fetchone()["hops"]
                if hops > self.limits.max_hops:  # checked before the commit: none of the action lands
                    raise _OverHops()
        except _LeaseLost:
            return "lease_lost", set(), 0
        except _OverHops:
            return HOP_LIMIT, set(), 0
        return "ok", woken, hops

    def _gpu_pool(self, run_id: str) -> GpuPool:
        """The run's GPU-hours in the database: shared by its parallel calls and by every orchestrator on
        this mailbox, and kept when a call fails (item E). A charge is a write on its own connection, as
        it comes from the runner's thread."""

        def add(hours: float) -> float:
            with self.store.own_tx() as db:
                if hours:
                    db.execute("UPDATE runs SET gpu_hours=gpu_hours+? WHERE id=?", (hours, run_id))
                return float(db.execute("SELECT gpu_hours FROM runs WHERE id=?", (run_id,)).fetchone()["gpu_hours"])

        used = self.store.db.execute("SELECT gpu_hours FROM runs WHERE id=?", (run_id,)).fetchone()["gpu_hours"]
        return GpuPool(self.limits.max_gpu_hours, float(used or 0), add)

    def _account(self, run_id: str, meta: dict, ctx: RunContext | None = None) -> None:
        tokens = int(meta.get("tokens_in") or 0) + int(meta.get("tokens_out") or 0)
        gpu = float(meta.get("gpu_hours") or 0.0)
        if ctx is not None and ctx.gpu_pool is not None:  # what it charged as it ran is in the run already
            if gpu > ctx.gpu_charged:
                ctx.gpu_pool.charge(gpu - ctx.gpu_charged)  # reported but not charged while it ran
            gpu = ctx.gpu_pool.take_unwritten()  # a charge no write recorded goes in with the call's tokens
        if tokens or gpu:
            self.store.db.execute(
                "UPDATE runs SET tokens=tokens+?, gpu_hours=gpu_hours+? WHERE id=?", (tokens, gpu, run_id)
            )

    def _over_wall(self, run: sqlite3.Row) -> str | None:
        """Why the run is past its wall clock, or None (steering: a per-call timeout never bounds a run).
        A run from a mailbox made before runs had a start time has none to measure from."""
        lim, started = self.limits.max_run_seconds, run["started"]
        if lim is None or started is None:
            return None
        spent = self.clock() - started
        return f"run wall clock ({lim:g} s) exhausted: {spent:.0f} s since it started" if spent >= lim else None

    def _over_budget(self, run_id: str) -> str | None:
        run = self.store.db.execute("SELECT tokens, gpu_hours FROM runs WHERE id=?", (run_id,)).fetchone()
        lim = self.limits
        if lim.max_tokens is not None and run["tokens"] >= lim.max_tokens:
            return f"token budget ({lim.max_tokens}) exhausted: {run['tokens']} used"
        if lim.max_gpu_hours is not None and run["gpu_hours"] >= lim.max_gpu_hours:
            return f"GPU-hours budget ({lim.max_gpu_hours}) exhausted: {run['gpu_hours']:.2f} used"
        return None

    def _artifacts(self, run_id: str) -> dict[str, str]:
        rows = self.store.db.execute("SELECT key, content FROM artifacts WHERE run_id=?", (run_id,))
        return {r["key"]: r["content"] for r in rows}

    def _unverified(self, node: Node, run_id: str, meta: dict, board: dict[str, str]) -> tuple[str, str | None]:
        """Why a `final` must wait (review risk 7), or "" when it may go: in a graph with a verifier,
        the latest verdict must be `pass`, its gate `pass` or one that never ran (`inconclusive`, or `none` in old
        records), and its SHA the current handoff's.
        Also returns that verdict's gate, so a run that ends without one can say so. `board` is the board as
        the finishing action leaves it, its own artifacts applied (codex round 9, row 3)."""
        verifiers = [n for n in self.nodes.values() if _role(n) == "verifier"]
        if not verifiers:
            return "", NO_VERIFIER
        if node in verifiers and meta.get("verdict"):  # a verifier finishing on its own verdict
            got = {k: meta.get(k) for k in ("verdict", "gate_result", "sha")}
        else:
            names = [v.name for v in verifiers]
            row = self.records.db.execute(
                f"SELECT verdict, gate_result, sha FROM run_records WHERE run_id=? AND verdict IS NOT NULL "
                f"AND outcome='ok' AND agent IN ({','.join('?' * len(names))}) ORDER BY rowid DESC LIMIT 1",
                (run_id, *names),
            ).fetchone()
            if row is None:
                return "no verifier verdict yet", None
            got = dict(row)
        if got["verdict"] not in ("pass", SAME_VENDOR_VERDICT):
            return f"the latest verdict is {got['verdict']!r}, not 'pass'", None
        if got["gate_result"] not in PASSABLE:  # NULL: the verifier never said whether a gate ran
            return f"the latest verdict's test gate is {got['gate_result']!r}, not a pass or inconclusive", None
        # Only the handoff carries a commit: it is compared always, never only when present, so a handoff that
        # is missing, is not a JSON object or names no full commit id refuses the final (codex round 10, row 1;
        # round 11, row 2). Any other artifact a verifier requires is checked for its declared fields only.
        want = _named_commit(board.get(HANDOFF))
        for v in verifiers:
            if HANDOFF not in _requires(v):  # a verifier that reads no handoff ties its verdict to no commit
                return f"verifier {v.name!r} declares no {HANDOFF!r}, so its verdict is for no handoff", None
            if want is None:
                return f"{HANDOFF!r} names no commit, so no verdict can be for it", None
            if missing := _missing(v, board):
                return missing, None
            if not _same_commit(got["sha"], want):
                have = parse_commit(got["sha"])
                return (
                    f"the latest verdict is for {have[:12] if have else 'no commit'}, but {HANDOFF!r} now names {want[:12]}",
                    None,
                )
        return "", self._final_gate_mark(got["verdict"], got["gate_result"])

    @staticmethod
    def _final_gate_mark(verdict: str, gate: str) -> str | None:
        """How a run whose final passed the gate ends, strongest reason first (a failed gate never gets
        here): a same-vendor verdict ends inconclusive and is never offered to the human; no test gate ends
        ungated; a gate proven isolated ends done; a dogfood gate ends accepted for dogfood; anything else,
        a plain `pass` from a record made before isolation was recorded included, waits for the human."""
        if verdict == SAME_VENDOR_VERDICT:
            return SAME_VENDOR_END
        if gate in NO_GATE_RAN:
            return INCONCLUSIVE
        if gate == GATE_ISOLATED_PASS:
            return None
        if gate == GATE_DOGFOOD:
            return DOGFOOD_END
        return AWAITING

    def _gate_pass(self, meta: dict, reported: str) -> str:
        """What a passing test gate counts as: a pass only when the identity this run's gate ran under is
        a recorded entry's (a substituted engine's key never is: it carries a suffix no entry has), and only
        when its runner reported a pass; a runner that reported its gate not isolated never gets more."""
        proven = gate_isolated(meta.get("gate_isolation"), meta.get("gate_kernel"), meta.get("gate_kernel_probe"))
        if proven and reported in ("pass", GATE_ISOLATED_PASS):
            return GATE_ISOLATED_PASS
        return GATE_DOGFOOD if self.limits.dogfood else GATE_NOT_ISOLATED

    def _job_isolation(self, meta: dict) -> str:
        """Gate isolation 3.5: the identity a job's backend reported, only if it is a recorded entry's; a job
        runs no probe, so only a kernel release the entry's evidence covers counts (the kernel rule)."""
        ident = meta.get("job_isolation")
        return (
            ident if isinstance(ident, str) and gate_isolated(ident, meta.get("job_kernel"), None) else JOB_NOT_ISOLATED
        )

    def _why_not_isolated(self, run_id: str) -> str:
        """The latest reason a verifier gave for its gate not being isolated, as " (<reason>)", or ""."""
        row = self.store.db.execute(
            "SELECT detail FROM events WHERE run_id=? AND kind=? ORDER BY id DESC LIMIT 1",
            (run_id, GATE_NOT_ISOLATED_EVENT),
        ).fetchone()
        return f" ({row['detail']})" if row and row["detail"] else ""

    def _latest_gate(self, run_id: str, verifiers: list[Node]) -> str | None:
        names = [v.name for v in verifiers]
        row = self.records.db.execute(
            f"SELECT gate_result FROM run_records WHERE run_id=? AND verdict IS NOT NULL AND outcome='ok' "
            f"AND agent IN ({','.join('?' * len(names))}) ORDER BY rowid DESC LIMIT 1",  # as the final gate reads it
            (run_id, *names),
        ).fetchone()
        return row[0] if row else None

    def _await_acceptance(self, run_id: str, final: str) -> None:
        """Stop the run and ask the human whether to accept it: nothing is claimed while it waits, and only
        `Control.accept` or `reject` (the operator, never an action) ends it. The question records what was
        verified, so an acceptance is void if it changed."""
        verifiers = [n for n in self.nodes.values() if _role(n) == "verifier"]
        board = self._artifacts(run_id)
        asked = {"final": final, "artifacts": {k: board.get(k) for v in verifiers for k in sorted(_requires(v))}}
        why = (
            "the kernel probe on its test gate's sandbox reached a canary (see the gate_probe_failed event), so the "
            "test command did not run and nothing in this commit was tested"
            if self._latest_gate(run_id, verifiers) == GATE_PROBE_FAILED
            else f"its test gate is not isolated{self._why_not_isolated(run_id)}, so the pass counts only as "
            f"{GATE_NOT_ISOLATED!r}"
        )
        question = (
            f"The verifier's verdict on this run is pass, but {why}. Accept the run (`graph accept {run_id}`) or "
            f"reject it (`graph reject {run_id}`). Its final: {final}"
        )
        with self.store.tx() as db:
            if db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"] not in LIVE:
                return
            db.execute("UPDATE runs SET status=?, updated=? WHERE id=?", (AWAITING, self.clock(), run_id))
            db.execute(
                "UPDATE messages SET status='cancelled' WHERE run_id=? AND status IN ('queued','leased')", (run_id,)
            )
            _enqueue(db, run_id, "orchestrator", HUMAN, question, now=self.clock())
            db.execute(
                "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
                (run_id, self.clock(), "orchestrator", AWAITING, json.dumps(asked)),
            )
        self._done.setdefault(run_id, asyncio.Event()).set()

    def _validate(self, node: Node, action, run_id: str, meta: dict | None = None) -> dict:
        if not isinstance(action, dict):
            raise InvalidAction(f"action is a {type(action).__name__}, not an object")
        for key, kind in (("send", list), ("artifacts", list)):
            if not isinstance(action.get(key, []), kind):
                raise InvalidAction(f"{key!r} must be a list")
        for key, most in (
            ("send", self.limits.max_sends_per_action),
            ("artifacts", self.limits.max_artifacts_per_action),
        ):
            if len(action.get(key, [])) > most:
                raise InvalidAction(f"{key!r} has {len(action[key])} entries; one action may have at most {most}")
        for s in action.get("send", []):
            if not isinstance(s, dict) or not isinstance(s.get("to"), str) or not isinstance(s.get("content"), str):
                raise InvalidAction("each send needs string 'to' and 'content'")
        for a in action.get("artifacts", []):
            if not isinstance(a, dict) or not isinstance(a.get("key"), str) or not isinstance(a.get("content"), str):
                raise InvalidAction("each artifact needs string 'key' and 'content'")
        if not isinstance(action.get("final", ""), str):
            raise InvalidAction("'final' must be a string")
        if not isinstance(action.get("fail", ""), str):
            raise InvalidAction("'fail' must be a string")
        if action.get("final") and action.get("fail"):
            raise InvalidAction("an action may set 'final' or 'fail', not both")
        for s in action.get("send", []):
            if s["to"] not in node.can_message:
                raise EdgeViolation(f"{node.name} may not message {s['to']!r}; allowed: {node.can_message}")
        if action.get("fail") and not node.can_finish:  # ending a run failed is finishing it: no verdict needed
            raise EdgeViolation(f"{node.name} is not allowed to finish the run")
        if action.get("final") and not node.can_finish:
            raise EdgeViolation(f"{node.name} is not allowed to finish the run")
        # What the board will hold once this action is applied: every check reads that, never the board
        # from before the action's own artifacts (codex round 9, row 3)
        board = {**self._artifacts(run_id), **{a["key"]: a["content"] for a in action.get("artifacts", [])}}
        if action.get("final"):
            why, mark = self._unverified(node, run_id, meta or {}, board)
            if why:
                raise InvalidAction(f"{node.name} may not finish the run yet: {why}")
            if mark:
                action = {**action, NO_GATE: mark}
        for a in action.get("artifacts", []):
            owners = self.producers.get(a["key"])
            if owners and node.name not in owners:
                raise InvalidAction(f"{node.name} may not write artifact {a['key']!r}: only {owners} produce it")
        for s in action.get("send", []):
            target = self.nodes.get(s["to"])
            if target is None or not _requires(target):
                continue
            if missing := _missing(target, board):
                raise InvalidAction(f"message to {s['to']!r} rejected: {missing}")
        return action

    def _fail_batch(self, node, run_id, fence, err, retry: bool = True):
        self.store.log(run_id, node.name, "error", err[:500])
        err = cut(err, PROMPT_ERROR_CHARS)  # what the retry prompt repeats; the run record has it whole
        now = self.clock()
        with self.store.tx() as db:
            for mid, token in fence:  # fenced: only touch messages we still hold
                if not retry or token >= self.limits.max_attempts:
                    db.execute(
                        "UPDATE messages SET status='dead', error=?, dead_at=? WHERE id=? AND status='leased'"
                        " AND attempts=?",
                        (err, now, mid, token),
                    )
                else:  # exponential backoff: hold the lease, the claim query retries it once it expires
                    delay = min(self.limits.lease_seconds, self.limits.retry_base * 2 ** (token - 1))
                    db.execute(
                        "UPDATE messages SET lease_until=?, error=? WHERE id=? AND status='leased' AND attempts=?",
                        (now + delay, err, mid, token),
                    )

    def _finish(self, run_id, status, result):
        if status not in RUN_ENDS:
            raise ValueError(f"a run cannot end {status!r}; add it to RUN_ENDS, and to notify and the console")
        with self.store.tx() as db:
            cur = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
            if cur not in LIVE:
                return
            db.execute(
                "UPDATE runs SET status=?, result=?, updated=? WHERE id=?", (status, result, self.clock(), run_id)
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
            self._watch_once()

    def _watch_once(self) -> None:
        """One pass of the watchdog, on the orchestrator's clock: tests call it after moving the clock."""
        now = self.clock()
        for r in self.store.db.execute(
            "SELECT DISTINCT recipient FROM messages WHERE status='leased' AND lease_until<?", (now,)
        ):
            if r["recipient"] in self._wake:
                self._wake[r["recipient"]].set()
        for rid, ev in self._done.items():
            st = self._status(rid)
            if st and st not in LIVE:
                ev.set()
        for run in self.store.db.execute(
            f"SELECT * FROM runs WHERE status IN ({','.join('?' * len(LIVE))})", LIVE
        ).fetchall():
            if over := self._over_wall(run):  # a call in flight is stopped now, not at its next renewal
                self._finish(run["id"], "timed_out", over)
                for ctx in list(self._inflight):
                    if ctx.run_id == run["id"]:
                        ctx.cancel.set()
        for run in self.store.db.execute("SELECT id, updated FROM runs WHERE status='running'").fetchall():
            live = self.store.db.execute(
                "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')", (run["id"],)
            ).fetchone()["c"]
            if not live and now - run["updated"] > self.limits.stall_seconds:
                dead = self.store.db.execute(
                    "SELECT recipient, error FROM messages WHERE run_id=? AND status='dead'"
                    " ORDER BY COALESCE(dead_at, 0), id",  # codex round 10, row 4: the last in time, not by id
                    (run["id"],),
                ).fetchall()
                if dead:  # run-ends 2.1: it went quiet because a node was dead-lettered; say which, and why
                    nodes = ", ".join(dict.fromkeys(m["recipient"] for m in dead))
                    last = dead[-1]
                    self._finish(
                        run["id"],
                        "dead_lettered",
                        f"{len(dead)} message(s) dead-lettered, at {nodes}; last error ({last['recipient']}): "
                        f"{(last['error'] or '')[:300]}; no pending messages and no final answer;"
                        " send an instruction from the console to revive it",
                    )
                    continue
                self._finish(
                    run["id"],
                    "stalled",
                    "no pending messages and no final answer (0 dead-lettered);"
                    " send an instruction from the console to revive it",
                )
