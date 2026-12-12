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
    assert row["status"] == "ungated"
    assert [r["outcome"] for r in records(orc, row["id"])] == ["runner_error", "runner_error", "ok"]
    assert [r["attempt"] for r in records(orc, row["id"])] == [1, 2, 3]


def test_retry_waits_with_exponential_backoff(make_orc):
    stamps: list[float] = []
    orc = make_orc([Node("a", FnRunner(flaky(2, stamps)), "", can_finish=True)], retry_base=0.2)
    assert drive(orc, "g", "a")["status"] == "ungated"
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
        orc.close()


def test_a_paused_runs_expired_last_lease_waits_for_the_resume(tmp_path):
    """Steering's verification of 153ff60, item 5: the claim's dead-letter UPDATE was not limited to running
    runs, though its SELECT is. A paused run's last lease was dead-lettered by another run's claim. Now it
    waits: once the run is resumed, the next claim dead-letters it.

    A run whose last message is dead-lettered here ends `dead_lettered`, like one dead-lettered by `_fail_batch`
    (item 6): the watchdog reports it, and an instruction from the console revives it."""
    from agentgraph.core import Orchestrator

    from .conftest import StepClock, fast_limits

    clock = StepClock()
    limits = fast_limits(clock=clock, max_attempts=1, lease_seconds=10.0)
    orc = Orchestrator([Node("a", FnRunner(lambda i, c: act()), "")], str(tmp_path / "m.db"), limits)
    try:
        run = orc.start_run("g", "a")
        (m,) = orc._claim("a")  # its worker dies holding the last attempt
        orc.control.set_status(run, "paused")
        clock.advance(11.0)
        orc.start_run("other", "a")
        orc._claim("a")  # a claim for another run must leave the paused run alone
        status = orc.store.db.execute("SELECT status FROM messages WHERE id=?", (m["id"],)).fetchone()[0]
        assert status == "leased"
        orc.control.set_status(run, "running")
        orc._claim("a")
        status = orc.store.db.execute("SELECT status FROM messages WHERE id=?", (m["id"],)).fetchone()[0]
        assert status == "dead"
    finally:
        orc.close()


def test_a_run_dead_lettered_on_the_claim_path_ends_dead_lettered(tmp_path):
    """Steering's re-verification of 9c7b703, item 4: the choice recorded for item 6, as a test. A run whose only
    message the claim dead-letters ends `dead_lettered` (run-ends 2.1), the same as one dead-lettered by `_fail_batch`."""
    import asyncio

    from agentgraph.core import Orchestrator

    from .conftest import StepClock, fast_limits

    clock = StepClock()
    limits = fast_limits(clock=clock, max_attempts=1, lease_seconds=10.0)
    orc = Orchestrator([Node("a", FnRunner(lambda i, c: act()), "")], str(tmp_path / "m.db"), limits)
    try:
        run = orc.start_run("g", "a")
        orc._claim("a")  # its worker dies holding the only attempt
        clock.advance(11.0 + limits.stall_seconds)
        assert orc._claim("a") == []  # dead-lettered here

        async def go():
            orc.start()
            try:
                return await orc.wait(run, timeout=10)
            finally:
                await orc.stop()

        row = asyncio.run(go())
        assert row["status"] == "dead_lettered" and "1 message(s) dead-lettered, at a;" in row["result"]
    finally:
        orc.close()


def test_the_record_keeps_a_refusal_whole_and_the_retry_prompt_its_first_500_characters(make_orc):
    """Steering, after the template's fourth live attempt: a refusal was cut to 500 characters for the retry
    prompt and the run record alike, so whoever read the record afterwards lost its reason. The record keeps
    the whole refusal, still redacted; the retry prompt keeps the cut (`PROMPT_ERROR_CHARS`)."""
    secret = "ghp_" + "A" * 30
    far = "why " * 225 + f"{secret} the-reason-at-the-end"  # spaced: a long word would read as base64

    def fn(inp, ctx):
        return act(final="ok") if inp.retry_error else act(send=[(far, "hi")])

    runner = FnRunner(fn)
    orc = make_orc(
        [Node("a", runner, "", can_message=["b"], can_finish=True), Node("b", FnRunner(lambda i, c: act()), "")]
    )
    row = drive(orc, "g", "a")
    assert row["status"] == "ungated"
    refused = records(orc, row["id"])[0]["detail"]
    assert "the-reason-at-the-end" in refused and "allowed: ['b']" in refused, refused[-200:]
    assert secret not in refused and "[redacted]" in refused
    told = runner.calls[1].retry_error
    assert told.startswith(refused[:500]) and told.endswith(f"...[{len(refused) - 500} more chars]"), told[-80:]
    assert secret not in told
