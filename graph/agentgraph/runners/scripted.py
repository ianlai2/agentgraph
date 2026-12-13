"""Scripted runner: a Python function stands in for an agent. Used by tests and the offline demo."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

from agentgraph.core.types import AgentInput, RunContext, RunnerTimeout, RunResult


class ScriptedRunner:
    name = "scripted"
    unprobed = False  # no CLI and no permission flags: it runs only `fn`
    runs_agent_code = False

    def __init__(
        self,
        fn: Callable[[AgentInput], dict],
        flaky: float = 0.0,
        latency: tuple[float, float] = (0.05, 0.3),
        vendor: str = "scripted",
        fail_first_attempts: int = 0,
    ):
        """`flaky`: chance each call times out (random). `fail_first_attempts`: the first N attempts at
        each message time out (deterministic: shows retries without ever dead-lettering)."""
        self.fn, self.flaky, self.latency, self.vendor = fn, flaky, latency, vendor
        self.fail_first_attempts = fail_first_attempts

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        time.sleep(random.uniform(*self.latency))
        if ctx.attempt <= self.fail_first_attempts or random.random() < self.flaky:
            raise RunnerTimeout("simulated agent timeout")
        out = {"notes": "", "send": [], "artifacts": [], "final": "", "fail": ""}
        out.update(self.fn(inp))
        return RunResult(out, {"vendor": self.vendor, "model": "scripted"})
