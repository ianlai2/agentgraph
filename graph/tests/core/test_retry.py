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


def test_an_expired_lease_on_the_last_attempt_is_dead_lettered_not_reclaimed(tmp_path):
    """Steering's review of mailbox-invariants, finding 1: `_claim` re-leased an expired lease with no cap,
    so a message whose worker died without reporting (a crash mid-call) was reclaimed on every restart and
    never dead-lettered. The cap is in the claim now: at `max_attempts`, an expired lease is dead."""
    from agentgraph.core import Orchestrator

    from .conftest import StepClock, fast_limits

    clock = StepClock()
    limits = fast_limits(clock=clock, max_attempts=3, lease_seconds=10.0)
    orc = Orchestrator([Node("a", FnRunner(lambda i, c: act()), "")], str(tmp_path / "m.db"), limits)
    try:
        orc.start_run("g", "a")
        for attempt in (1, 2, 3):  # each worker dies holding the lease: no failure is ever reported
            (m,) = orc._claim("a")
            assert m["attempts"] == attempt
            clock.advance(11.0)
        assert orc._claim("a") == []
        (row,) = orc.store.db.execute("SELECT status, attempts, error FROM messages").fetchall()
        assert (row["status"], row["attempts"]) == ("dead", 3)
        assert "attempt" in row["error"]
        kinds = [r["kind"] for r in orc.store.db.execute("SELECT kind FROM events")]
        assert "dead_letter" in kinds  # the dead worker's failure is recorded on the run
    finally:
        orc.store.close()
        orc.records.close()
