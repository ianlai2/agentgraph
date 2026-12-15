from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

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
        "fail": {
            "type": "string",
            "description": "Why the run's goal failed, to end the run as failed; or empty string. Never with final.",
        },
    },
    "required": ["notes", "send", "artifacts", "final", "fail"],
    "additionalProperties": False,
}

HANDOFF = "handoff"  # the one artifact that names the commit a verifier checks; runners.handoff writes it
_COMMIT_ID = re.compile(r"[0-9a-f]{40}")


def parse_commit(value: object) -> str | None:
    """The one reader of a commit id in the gate path: a full 40-character lowercase hex string, else None.
    No prefix, other case, padding or non-string is a commit (codex round 11, rows 2 and 3)."""
    return value if isinstance(value, str) and _COMMIT_ID.fullmatch(value) else None


@dataclass
class AgentInput:
    run_id: str
    goal: str
    agent: str
    system: str
    inbox: list[dict]  # messages being handled now (sender, content)
    artifacts: dict[str, str]  # shared board for this run
    can_message: list[str]
    can_finish: bool
    retry_error: str = ""  # why the previous attempt at these messages was rejected, if it was
    required: tuple[str, ...] = ()  # the artifacts this node requires: its prompt holds each of them whole


# ---- runner contract (design D2) ---------------------------------------------


class RunnerFailure(Exception):
    """Base of the typed runner errors. `outcome` is the run-record outcome class."""

    outcome = "runner_error"


class InvalidAction(RunnerFailure):
    outcome = "invalid_action"


class EdgeViolation(RunnerFailure):
    outcome = "edge_violation"


class RunnerError(RunnerFailure):
    outcome = "runner_error"


class RunnerAuthError(RunnerFailure):
    outcome = "auth_error"


class RunnerRateLimited(RunnerFailure):
    outcome = "rate_limited"


class RunnerTimeout(RunnerFailure):
    outcome = "timeout"


class BudgetExceeded(RunnerFailure):
    outcome = "budget_exceeded"


class PreconditionMissing(RunnerFailure):
    """The input this agent needs does not exist yet. Never retried: the same input would fail again."""

    outcome = "precondition_missing"


@dataclass(eq=False)  # hashable by identity: the orchestrator keeps a set of in-flight contexts
class RunContext:
    """What a runner may know about its invocation besides the prompt input."""

    run_id: str
    agent: str
    attempt: int = 1
    workdir: str | None = None
    gpu_hours_remaining: float | None = None
    env: dict[str, str] | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    # agentgraph's own state beside the mailbox, outside every workdir (7.2): where a job keeps its
    # orphan record, so no agent can forge one (followup 5.1). None outside an orchestrator.
    state_dir: str | None = None
    # the run's GPU-hours, shared by every call of the run on the mailbox (runner hardening 5.3, item E)
    gpu_pool: GpuPool | None = None
    gpu_charged: float = 0.0  # what this call has charged so far, through charge_gpu

    def cancelled(self) -> bool:
        """True once the run is cancelled, the lease is lost, or the orchestrator shuts down."""
        return self.cancel.is_set()

    def charge_gpu(self, hours: float) -> bool:
        """Charge `hours` of GPU use to the run as it happens; False once the run has none left, and the
        caller must stop. Without a pool, the remainder known when the call started is the limit."""
        self.gpu_charged += hours
        if self.gpu_pool is not None:
            return self.gpu_pool.charge(hours)
        return self.gpu_hours_remaining is None or self.gpu_charged < self.gpu_hours_remaining


class GpuPool:
    """The GPU-hours of one run, as the mailbox records them: every call of the run, in every orchestrator
    on the mailbox, charges the run's total in the database as it goes (item E), so neither two parallel
    jobs nor two processes can each spend the whole remainder, and what a call charged stays charged
    however it ends. `add(hours)` writes the charge and returns the run's total after it; `limit` None
    means unlimited (charges are still recorded)."""

    def __init__(self, limit: float | None, used: float, add: Callable[[float], float]):
        self._limit = limit
        self._used = used  # the run's total at the last write that worked
        self._unwritten = 0.0  # charges a write could not record yet (database busy): kept, retried
        self._add = add
        self._lock = threading.Lock()

    def charge(self, hours: float) -> bool:
        """Spend `hours`; True while some remain. A failed write keeps the charge to retry with the next."""
        with self._lock:
            self._unwritten += hours
            try:
                self._used = self._add(self._unwritten)
                self._unwritten = 0.0
            except Exception:  # noqa: BLE001 - counted below and written with the next charge
                pass
            return self._limit is None or self._used + self._unwritten < self._limit

    def take_unwritten(self) -> float:
        """The charges no write has recorded yet, handed over to be written another way (codex round 6, row 4)."""
        with self._lock:
            hours, self._unwritten = self._unwritten, 0.0
            return hours

    @property
    def left(self) -> float | None:
        with self._lock:
            return None if self._limit is None else self._limit - self._used - self._unwritten


@dataclass
class RunResult:
    action: Any
    meta: dict[str, Any] = field(default_factory=dict)


class Runner(Protocol):
    name: str

    @property
    def vendor(self) -> str | None:
        """The vendor of the model that answers; None when it cannot be told. Recorded, and decides nothing
        (proof verification). Read-only here, so a runner may declare it `str` or `str | None`."""
        ...

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult: ...


@dataclass
class Node:
    name: str
    runner: Runner
    system: str
    can_message: list[str] = field(default_factory=list)
    can_finish: bool = False
    concurrency: int = 1
    role: str | None = None  # "implementer" | "verifier" | None (design D9)
    permission: str = "read-only"  # "read-only" | "edit" | "full" (design D3, D12)
    workdir: str | None = None
    gpus: float = 0.0


@dataclass
class Limits:
    max_hops: int = 50  # total messages per run; an action that would pass it is not applied
    max_sends_per_action: int = 20  # messages one call may send
    max_artifacts_per_action: int = 20  # artifacts one call may write
    max_calls: int = 40  # total agent invocations per run
    max_tokens: int | None = None  # reported tokens per run; None = unlimited
    max_gpu_hours: float | None = None  # GPU-hours per run; None = unlimited
    max_run_seconds: float | None = None  # wall clock for the whole run, from its start; None = unlimited
    max_attempts: int = 5  # per message before dead-letter
    retry_base: float = 2.0  # seconds; doubles each attempt (capped at lease_seconds)
    lease_seconds: float = 120  # renewed by the heartbeat every lease/3 while a runner works
    poll_seconds: float = 1.0  # fallback poll for cross-process senders
    stall_seconds: float = 5.0  # idle time before a run is declared stalled
    allow_same_vendor: bool = False  # recorded only: the vendor gate (design D9) is gone, proofs decide
    allow_full: bool = False  # permits permission="full" nodes
    allow_unprobed: bool = False  # permits edit/full on a CLI whose flags have no probe evidence
    dogfood: bool = False  # agentgraph's own dogfood: a gate not isolated is accepted as such (needs allow_full)
    clock: Callable[[], float] = time.time  # injectable for tests
    # How the heartbeat waits between renewals; injectable with `clock`, so a test decides when a renewal is
    # late instead of a loaded machine (C37, C77, C85)
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    # How the heartbeat bounds a renewal by what is left of the lease (item E); injectable with `clock`, so a
    # test scripts whether the deadline passes before the renewal answers, with no real wait
    deadline: Callable[[Awaitable[Any], float | None], Awaitable[Any]] = asyncio.wait_for
