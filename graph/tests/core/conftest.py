"""Shared helpers for core tests: a fake clock, function runners, and a run driver."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest

from agentgraph.core import AgentInput, Limits, Node, Orchestrator, RunContext, RunResult


class FakeClock:
    """Injectable clock: real time plus a manual offset, so tests can jump past leases."""

    def __init__(self) -> None:
        self.offset = 0.0

    def __call__(self) -> float:
        return time.time() + self.offset

    def advance(self, seconds: float) -> None:
        self.offset += seconds


class StepClock:
    """A clock that only moves when the test advances it: no lease expires because the machine was slow
    (steering's review of mailbox-invariants, risk 4). For tests that call the mailbox directly; async
    tests that sleep need `FakeClock`, which follows real time."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start
        self.tick = 0.0  # how far each read moves it: set once a test's decision is made, to let a run end

    def __call__(self) -> float:
        self.now += self.tick
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Wake:
    """Ends a runner's wait at a point the test scripts (a beat a heartbeat that gave up never asks for, a log
    it should never write first): each call registers its cancel event, and firing sets every one, now or once
    registered. A mutant that never cancels the runner then ends in the test's own assertions on what the run
    recorded, not at a cap on real time (the harness sweep)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[threading.Event] = []
        self.fired = False

    def register(self, event: threading.Event) -> None:
        with self._lock:
            self._events.append(event)
            if self.fired:
                event.set()

    def fire(self) -> None:
        with self._lock:
            self.fired = True
            for event in self._events:
                event.set()


class Beats:
    """The heartbeat's sleep, scripted (C85): each call moves `clock` by the time asked plus the next scripted
    lateness, and records what was asked. After `n` beats it sets `done` and waits until it is cancelled, so
    no renewal is late because a loaded machine was slow, and a test decides how late each one is."""

    def __init__(
        self, clock: StepClock, late: tuple[float, ...] = (), n: int | None = None, wake: Wake | None = None
    ) -> None:
        self.clock, self.late, self.n, self.wake = clock, list(late), n, wake
        self.asked: list[float] = []
        self.done = threading.Event()

    async def __call__(self, seconds: float) -> None:
        if self.n is not None and len(self.asked) >= self.n:
            self.done.set()
            if self.wake is not None:
                self.wake.fire()
            await asyncio.Event().wait()  # never set: the heartbeat is cancelled when the runner ends
        self.asked.append(seconds)
        self.clock.advance(seconds + (self.late.pop(0) if self.late else 0.0))


def act(send: list[tuple[str, str]] | None = None, final: str = "", artifacts: dict[str, str] | None = None) -> dict:
    return {
        "notes": "",
        "send": [{"to": t, "content": c} for t, c in (send or [])],
        "artifacts": [{"key": k, "content": v} for k, v in (artifacts or {}).items()],
        "final": final,
    }


@dataclass
class FnRunner:
    """A runner whose behaviour is a plain function of the input (and context)."""

    fn: Callable[[AgentInput, RunContext], Any]
    vendor: str = "test"
    name: str = "fn"
    unprobed: bool = False  # declared: core treats an undeclared runner as unsafe
    runs_agent_code: bool = False
    calls: list[AgentInput] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        with self.lock:
            self.calls.append(inp)
        out = self.fn(inp, ctx)
        if isinstance(out, RunResult):
            return out
        return RunResult(out, {"vendor": self.vendor, **self.meta})


def fast_limits(**kw) -> Limits:
    base = dict(lease_seconds=2.0, poll_seconds=0.02, retry_base=0.01, stall_seconds=0.3)
    base.update(kw)
    return Limits(**base)  # type: ignore[arg-type]


@pytest.fixture
def make_orc(tmp_path):
    made: list[Orchestrator] = []

    def _make(nodes: list[Node], **limits) -> Orchestrator:
        orc = Orchestrator(nodes, str(tmp_path / "mailbox.db"), fast_limits(**limits))
        made.append(orc)
        return orc

    yield _make
    for orc in made:
        orc.close()


def drive(orc: Orchestrator, goal: str, entry: str, timeout: float = 10.0, during=None):
    """Start workers, start a run, optionally do something while it runs, wait for it to end."""

    async def go():
        orc.start()
        try:
            run_id = orc.start_run(goal, entry)
            if during is not None:
                await during(orc, run_id)
            return await orc.wait(run_id, timeout=timeout)
        finally:
            await orc.stop()

    return asyncio.run(go())


def records(orc: Orchestrator, run_id: str) -> list[dict]:
    return [dict(r) for r in orc.records.db.execute("SELECT * FROM run_records WHERE run_id=? ORDER BY id", (run_id,))]


def messages(orc: Orchestrator, run_id: str) -> list[dict]:
    return [dict(r) for r in orc.store.db.execute("SELECT * FROM messages WHERE run_id=? ORDER BY id", (run_id,))]
