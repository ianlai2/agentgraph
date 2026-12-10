"""3.3 Failed work is retried with backoff, then dead-lettered."""

import time

from agentgraph.core import Node, RunnerError

from .conftest import FnRunner, act, drive, messages, records


def flaky(fail_times: int, stamps: list[float]):
    def fn(inp, ctx):
        stamps.append(time.monotonic())
        if len(stamps) <= fail_times:
            raise RunnerError("boom")
        return act(final="ok")

    return fn


def test_retry_succeeds(make_orc):
    stamps: list[float] = []
    orc = make_orc([Node("a", FnRunner(flaky(2, stamps)), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert row["status"] == "done"
    assert [r["outcome"] for r in records(orc, row["id"])] == ["runner_error", "runner_error", "ok"]
    assert [r["attempt"] for r in records(orc, row["id"])] == [1, 2, 3]


def test_retry_waits_with_exponential_backoff(make_orc):
    stamps: list[float] = []
    orc = make_orc([Node("a", FnRunner(flaky(2, stamps)), "", can_finish=True)], retry_base=0.2)
    assert drive(orc, "g", "a")["status"] == "done"
    gaps = [b - a for a, b in zip(stamps, stamps[1:], strict=False)]
    assert gaps[0] >= 0.2 and gaps[1] >= 0.4, gaps


def test_retries_exhausted_dead_letters(make_orc):
    stamps: list[float] = []
    orc = make_orc([Node("a", FnRunner(flaky(99, stamps)), "", can_finish=True)], max_attempts=3)
    row = drive(orc, "g", "a")
    assert len(stamps) == 3
    (m,) = messages(orc, row["id"])
    assert m["status"] == "dead" and "boom" in m["error"]
