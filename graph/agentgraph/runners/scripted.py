"""Scripted runner: a Python function stands in for an agent. Used by tests and the offline demo."""

from __future__ import annotations

import random
import time
from collections.abc import Callable

from agentgraph.core.types import AgentInput, RunContext, RunnerTimeout, RunResult


class ScriptedRunner:
    name = "scripted"

    def __init__(
        self,
        fn: Callable[[AgentInput], dict],
        flaky: float = 0.0,
        latency: tuple[float, float] = (0.05, 0.3),
        vendor: str = "scripted",
    ):
        self.fn, self.flaky, self.latency, self.vendor = fn, flaky, latency, vendor

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        time.sleep(random.uniform(*self.latency))
        if random.random() < self.flaky:
            raise RunnerTimeout("simulated agent timeout")
        out = {"notes": "", "send": [], "artifacts": [], "final": ""}
        out.update(self.fn(inp))
        return RunResult(out, {"vendor": self.vendor, "model": "scripted"})
