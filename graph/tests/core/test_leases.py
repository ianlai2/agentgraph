"""3.2 Leases are renewed by a heartbeat while work continues, and fenced."""

import asyncio
import threading
import time

from agentgraph.core import Node

from .conftest import FakeClock, FnRunner, act, drive, records


def test_long_run_keeps_its_lease_and_runs_once(make_orc):
    def slow(inp, ctx):
        time.sleep(3.0)  # well past the 1.2 s lease (0.3 s flaked on a loaded CI runner, C37; 0.6 s too, C77)
        return act(final="ok")

    r = FnRunner(slow)
    # each renewal must answer before the lease runs out (item E), which leaves 2/3 of a lease: 0.4 s at a
    # 0.6 s lease was too little on a loaded runner (CI run 48528345327 on 717615e)
    orc = make_orc([Node("a", r, "", can_finish=True, concurrency=2)], lease_seconds=1.2)
    row = drive(orc, "g", "a")
    assert row["status"] == "done"
    assert len(r.calls) == 1


def test_crashed_workers_messages_are_retried(make_orc):
    clock = FakeClock()
    r = FnRunner(lambda i, c: act(final="ok"))
    orc = make_orc([Node("a", r, "", can_finish=True)], clock=clock)
    run_id = orc.start_run("g", "a")
    crashed = orc._claim("a")  # a worker leases the message, then dies without finishing
    assert crashed and r.calls == []
    clock.advance(orc.limits.lease_seconds + 1)  # its lease expires

    async def go():
        orc.start()
        try:
            return await orc.wait(run_id, timeout=10)
        finally:
            await orc.stop()

    assert asyncio.run(go())["status"] == "done"
    assert len(r.calls) == 1


def test_stale_worker_cannot_complete_reclaimed_work(make_orc):
    clock = FakeClock()
    r = FnRunner(lambda i, c: act(send=[("b", f"from attempt {c.attempt}")], artifacts={"k": f"v{c.attempt}"}))
    b = FnRunner(lambda i, c: act())
    orc = make_orc([Node("a", r, "", ["b"]), Node("b", b, "")], clock=clock)
    run_id = orc.start_run("g", "a")
    stale = orc._claim("a")
    clock.advance(orc.limits.lease_seconds + 1)
    fresh = orc._claim("a")  # another worker reclaims after expiry
    node = orc.nodes["a"]

    async def go():
        await orc._handle(node, fresh)  # the new owner completes
        await orc._handle(node, stale)  # the old owner comes back late

    asyncio.run(go())
    sent = orc.store.db.execute("SELECT content FROM messages WHERE run_id=? AND recipient='b'", (run_id,)).fetchall()
    assert [m["content"] for m in sent] == ["from attempt 2"]
    art = orc.store.db.execute("SELECT content FROM artifacts WHERE run_id=? AND key='k'", (run_id,)).fetchone()
    assert art["content"] == "v2"
    assert [x["outcome"] for x in records(orc, run_id)] == ["ok", "lease_lost"]


def test_lost_lease_cancels_the_runner(make_orc):
    from .conftest import StepClock

    seen = {}
    running = threading.Event()  # set once the worker holds the lease: the steal must come after it
    clock = StepClock()  # moves only when the test moves it, so the heartbeat cannot renew past the steal

    noticed = threading.Event()  # set once the worker has seen the cancel

    def waits(inp, ctx):
        running.set()
        seen["cancelled"] = ctx.cancel.wait(10)  # the cancel is an event: wait on it, not on a clock
        noticed.set()
        return act(final="too late")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.3, max_attempts=2, clock=clock)

    async def steal(orc, run_id):
        # [flaky-test] C41: a fixed sleep raced the claim on slow CI; the steal then bumped a queued message.
        assert await asyncio.to_thread(running.wait, 5), "the worker never started"
        # Another worker reclaims through the real claim path once the lease has expired (verification of
        # 153ff60, item 8). No await between the two lines, so no heartbeat can run in between.
        clock.advance(orc.limits.lease_seconds + 1)
        stolen = orc._claim("a")
        assert len(stolen) == 1 and stolen[0]["attempts"] == 2
        # The thief's clock ran ahead (orchestrators sharing a mailbox need not agree to the second); this
        # worker's still has lease left, so only the renewal's count can tell it that it lost the lease (the
        # renewal's deadline, item E, would otherwise answer first: CI run 48519835156 on d29ae32).
        clock.advance(-(orc.limits.lease_seconds + 1))

    async def go():
        orc.start()
        try:
            run_id = orc.start_run("g", "a")
            await steal(orc, run_id)
            # must notice within ~1.5 s, long before shutdown would cancel it anyway
            seen["noticed_before_shutdown"] = await asyncio.to_thread(noticed.wait, 1.5)
            return run_id
        finally:
            await orc.stop()

    run_id = asyncio.run(go())
    assert seen["noticed_before_shutdown"] and seen["cancelled"] is True
    assert records(orc, run_id)[-1]["outcome"] == "lease_lost"
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"] != "done"


def test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost(make_orc):
    """Steering's review of mailbox-invariants, finding 2: an exception in the heartbeat (a locked database)
    was swallowed by `gather(..., return_exceptions=True)`. The runner kept working with no lease being
    renewed, so another worker could reclaim while it worked. Now it is cancelled, as a lost lease."""
    import sqlite3

    seen = {}

    def waits(inp, ctx):
        real = orc.store.own_tx

        def locked():
            raise sqlite3.OperationalError("database is locked")

        orc.store.own_tx = locked  # every heartbeat from now on fails
        try:
            deadline = time.time() + 5
            while not ctx.cancelled() and time.time() < deadline:
                time.sleep(0.02)
            seen["cancelled"] = ctx.cancelled()
        finally:
            orc.store.own_tx = real
        return act(final="too late")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.3, max_attempts=1)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    assert row["status"] != "done"


def test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner(make_orc, capsys):
    """Steering's verification of 153ff60, item 1: the heartbeat logged before it cancelled, and `store.log`
    writes outside a transaction. With the database locked the log raised too, `gather` swallowed it, and
    the runner kept working with no lease. Now it cancels first and logs in its own `try`."""
    import sqlite3

    seen = {}

    def waits(inp, ctx):
        real_tx, real_log = orc.store.own_tx, orc.store.log

        def locked(*a, **k):
            raise sqlite3.OperationalError("database is locked")

        orc.store.own_tx = orc.store.log = locked  # the renewal and the error log both fail
        try:
            deadline = time.time() + 3
            while not ctx.cancelled() and time.time() < deadline:
                time.sleep(0.02)
            seen["cancelled"] = ctx.cancelled()
        finally:
            orc.store.own_tx, orc.store.log = real_tx, real_log
        return act(final="too late")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.3, max_attempts=1)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    # the lost log line is not silent (re-verification of 9c7b703, item 4): one line on stderr, no event
    assert "could not log heartbeat_error" in capsys.readouterr().err


def test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel(make_orc):
    """Steering's verification of 153ff60, item 2: one failed renewal cancelled a runner whose lease was still
    valid, and spent an attempt. Now a renewal that raises is retried while the next one can still land
    before the lease expires."""
    import sqlite3

    seen = {}

    def waits(inp, ctx):
        real = orc.store.own_tx
        failed = []

        def once():
            if not failed:
                failed.append(1)
                raise sqlite3.OperationalError("database is locked")
            return real()

        orc.store.own_tx = once  # the next renewal fails, the ones after it work
        try:
            deadline = time.time() + 1.5  # several renewals of a 0.9 s lease
            while not ctx.cancelled() and time.time() < deadline:
                time.sleep(0.02)
            seen["cancelled"] = ctx.cancelled()
            seen["failed"] = bool(failed)
        finally:
            orc.store.own_tx = real
        return act(final="done")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.9, max_attempts=1)
    row = drive(orc, "g", "a")
    assert seen == {"cancelled": False, "failed": True}
    assert row["status"] == "done"
    assert [r["outcome"] for r in records(orc, row["id"])] == ["ok"]  # one call, no attempt spent on a retry


def test_a_renewal_that_blocks_past_the_lease_and_then_fails_cancels(make_orc):
    """Steering's re-verification of 9c7b703, item 1: the heartbeat read the clock before the renewal, which can
    block for SQLite's 5 s busy timeout. A renewal that failed after the lease ran out was then retried, on the
    stale time, and the runner worked on with no lease. The clock is read after the renewal returns now."""
    import sqlite3

    from .conftest import StepClock

    clock = StepClock()
    seen = {}

    def waits(inp, ctx):
        real = orc.store.own_tx
        failed = []

        def blocks_then_fails():
            if not failed:
                failed.append(1)
                clock.advance(orc.limits.lease_seconds + 1)  # blocked on the lock past the lease, then failed
                raise sqlite3.OperationalError("database is locked")
            return real()

        orc.store.own_tx = blocks_then_fails
        try:
            deadline = time.time() + 2
            while not ctx.cancelled() and time.time() < deadline:
                time.sleep(0.02)
            seen["cancelled"] = ctx.cancelled()
        finally:
            orc.store.own_tx = real
        return act(final="too late")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.9, max_attempts=1, clock=clock)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    # cancelled at that failure, not retried once more on the stale time (the renewal's deadline, item E,
    # would catch the retry, which hid this check: CI run 48519835156 on d29ae32)
    details = [r["detail"] for r in orc.store.db.execute("SELECT detail FROM events WHERE kind='heartbeat_error'")]
    assert not any("retrying" in (d or "") for d in details), details


def test_the_renewal_runs_off_the_event_loop(make_orc):
    """Steering's re-verification of 9c7b703, item 2: the renewal is synchronous SQLite, which can block for the
    busy timeout; on the event loop it stalled every other worker. It runs in a thread now."""
    threads = []

    def waits(inp, ctx):
        real = orc.store.own_tx

        def spy():
            threads.append(threading.current_thread() is threading.main_thread())
            return real()

        orc.store.own_tx = spy
        try:
            deadline = time.time() + 1
            while not threads and time.time() < deadline:
                time.sleep(0.02)
        finally:
            orc.store.own_tx = real
        return act(final="ok")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.3)
    assert drive(orc, "g", "a")["status"] == "done"
    assert threads and not any(threads), "a renewal ran on the event loop's thread"


def test_a_renewal_that_never_returns_cancels_the_runner_when_the_lease_runs_out(make_orc):
    """Item E, lease renewal without a deadline: the heartbeat awaited its renewal however long it took, so a
    renewal stuck on the database kept the runner working past its lease, beside the worker that reclaimed
    the message. The renewal now has the lease's remaining time; past it, the runner stops as lease_lost.
    Cannot observe: the stuck renewal's thread, which ends only when the database answers."""
    import threading

    release = threading.Event()
    seen = {}

    def waits(inp, ctx):
        real = orc.store.own_tx

        def hangs():
            release.wait()  # the database never answers while the runner works
            return real()

        orc.store.own_tx = hangs
        try:
            seen["cancelled"] = ctx.cancel.wait()  # set by the heartbeat, or by stop() if it never is
        finally:
            orc.store.own_tx = real
            release.set()
        return act(final="too late")

    orc = make_orc([Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.9, max_attempts=1)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
