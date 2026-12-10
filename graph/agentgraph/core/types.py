from __future__ import annotations

import threading
import time
from collections.abc import Callable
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
    inbox: list[dict]  # messages being handled now (sender, content)
    artifacts: dict[str, str]  # shared board for this run
    can_message: list[str]
    can_finish: bool
    retry_error: str = ""  # why the previous attempt at these messages was rejected, if it was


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
    # the run's GPU-hours, shared by every call of the run in this process (runner hardening 5.3)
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
    """The GPU-hours a run may still spend, shared by all its calls in this process. Each call charges
    what it uses while it runs, so two parallel jobs cannot each spend the whole remainder."""

    def __init__(self, left: float):
        self._left = left
        self._lock = threading.Lock()

    def charge(self, hours: float) -> bool:
        """Spend `hours`; True while some remain."""
        with self._lock:
            self._left -= hours
            return self._left > 0

    @property
    def left(self) -> float:
        with self._lock:
            return self._left


@dataclass
class RunResult:
    action: Any
    meta: dict[str, Any] = field(default_factory=dict)


class Runner(Protocol):
    name: str

    @property
    def vendor(self) -> str | None:
        """The vendor of the model that answers; None when it cannot be told (the vendor gate then refuses an
        implementer or checker). Read-only here, so a runner may declare it `str` or `str | None`."""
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
    max_attempts: int = 5  # per message before dead-letter
    retry_base: float = 2.0  # seconds; doubles each attempt (capped at lease_seconds)
    lease_seconds: float = 120  # renewed by the heartbeat every lease/3 while a runner works
    poll_seconds: float = 1.0  # fallback poll for cross-process senders
    stall_seconds: float = 5.0  # idle time before a run is declared stalled
    allow_same_vendor: bool = False  # vendor-gate override (design D9)
    allow_full: bool = False  # permits permission="full" nodes
    allow_unprobed: bool = False  # permits edit/full on a CLI whose flags have no probe evidence
    clock: Callable[[], float] = time.time  # injectable for tests
