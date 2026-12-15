"""3.2 Leases are renewed by a heartbeat while work continues, and fenced."""

import asyncio
import threading

import pytest

from agentgraph.core import Node, control

from .conftest import Beats, Deadline, FakeClock, FnRunner, StepClock, Wake, act, drive, records


def _until(event: threading.Event) -> bool:
    """Wait for an event that a heartbeat, a runner or a scripted beat sets. The 10 s cap only bounds a
    mutant's run: no test here decides anything by how long a wait took (C85)."""
    return event.wait(10)


def test_long_run_keeps_its_lease_and_runs_once(make_orc):
    """The heartbeat renews the lease while the runner works, so a second worker never reclaims it. The
    heartbeat's sleep is scripted on a step clock (C85): six renewals move the clock twice past the lease, and
    no real time decides whether one was late (C37, C77 flaked on loaded runners)."""
    clock = StepClock()
    wake = Wake()
    beats = Beats(clock, n=6, wake=wake)

    def slow(inp, ctx):
        wake.register(ctx.cancel)
        _until(ctx.cancel)  # six renewals: 240 s on the clock, twice the 120 s lease; the seventh beat ends it
        return act(final="ok")

    r = FnRunner(slow)
    orc = make_orc([Node("a", r, "", can_finish=True, concurrency=2)], lease_seconds=120.0, clock=clock, sleep=beats)
    row = drive(orc, "g", "a")
    assert row["status"] == "ungated"
    assert len(r.calls) == 1
    assert beats.asked == [40.0] * 6


def test_crashed_workers_messages_are_retried(make_orc):
    clock = FakeClock()
    r = FnRunner(lambda i, c: act(final="ok"))
    orc = make_orc([Node("a", r, "", can_finish=True)], clock=clock)
    run_id = orc.start_run("g", "a")
    crashed = orc._claim("a")  # a worker leases the message, then dies without finishing
    assert crashed and r.calls == []
    clock.advance(orc.limits.lease_seconds + 1)  # its lease expires
    again = orc._claim("a")  # the next worker to look
    assert [m["id"] for m in again] == [m["id"] for m in crashed]  # reclaimed
    asyncio.run(orc._handle(orc.nodes["a"], again))
    status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
    assert status == "ungated"
    assert len(r.calls) == 1


def test_a_claimed_batch_reaches_the_agent_in_send_order(make_orc):
    """P-mbx-4 (MailboxNoFailures.tla): with no failure, one channel's messages are delivered in send order.
    A claim leases its batch with UPDATE ... RETURNING, whose row order SQLite leaves unspecified, and the
    agent reads the batch in the order the claim gives; the claim gives it by id, which is send order."""
    clock = FakeClock()
    orc = make_orc([Node("a", FnRunner(lambda i, c: act()), "")], clock=clock)
    run_id = orc.start_run("g", "a")
    with orc.store.tx() as db:
        for k in range(4):
            assert control._enqueue(db, run_id, "b", "a", f"m{k}", now=clock())
    batch = orc._claim("a")
    ids = [m["id"] for m in batch]
    assert ids == sorted(ids) and [m["content"] for m in batch][1:] == ["m0", "m1", "m2", "m3"]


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
    seen = {}
    running = threading.Event()  # set once the worker holds the lease: the steal must come after it
    clock = StepClock()  # moves only when the test moves it, so the heartbeat cannot renew past the steal

    noticed = threading.Event()  # set once the worker has seen the cancel
    wake = Wake()
    beats: dict = {"n": 0}

    async def beat(seconds):
        # The heartbeat's sleep, scripted (audit, 1): the first renewal comes once the lease is stolen, and a
        # heartbeat that renews on after it fires the wake, so a mutant ends at the assertions, not a 10 s cap.
        beats["n"] += 1
        if beats["n"] == 1:
            await beats["stolen"].wait()
            return
        wake.fire()
        await asyncio.Event().wait()  # never set: the heartbeat is cancelled when the runner ends

    def waits(inp, ctx):
        wake.register(ctx.cancel)
        running.set()
        seen["cancelled"] = _until(ctx.cancel)  # the cancel is an event: wait on it, not on a clock
        noticed.set()
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=0.3, max_attempts=2, clock=clock, sleep=beat
    )

    async def steal(orc, run_id):
        # [flaky-test] C41: a fixed sleep raced the claim on slow CI; the steal then bumped a queued message.
        assert await asyncio.to_thread(_until, running), "the worker never started"
        # Another worker reclaims through the real claim path once the lease has expired (verification of
        # 153ff60, item 8). No await between the two lines, so no heartbeat can run in between.
        clock.advance(orc.limits.lease_seconds + 1)
        stolen = orc._claim("a")
        assert len(stolen) == 1 and stolen[0]["attempts"] == 2
        # The thief's clock ran ahead (orchestrators sharing a mailbox need not agree to the second); this
        # worker's still has lease left, so only the renewal's count can tell it that it lost the lease (the
        # renewal's deadline, item E, would otherwise answer first: CI run 48519835156 on d29ae32).
        clock.advance(-(orc.limits.lease_seconds + 1))
        beats["stolen"].set()

    async def go():
        beats["stolen"] = asyncio.Event()
        orc.start()
        try:
            run_id = orc.start_run("g", "a")
            await steal(orc, run_id)
            # must notice before shutdown would cancel it anyway; the cap is the floor for an event (C85)
            seen["noticed_before_shutdown"] = await asyncio.to_thread(_until, noticed)
            return run_id
        finally:
            await orc.stop()

    run_id = asyncio.run(go())
    assert seen["noticed_before_shutdown"] and seen["cancelled"] is True
    assert not wake.fired, "the heartbeat renewed on after losing the lease; only the scripted wake stopped it"
    assert records(orc, run_id)[-1]["outcome"] == "lease_lost"
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"] != "done"


def _failing(times: int | None = None, before=None):
    """A renewal that raises `times` times (always when None), then renews; `before` runs first each time."""
    import sqlite3

    calls = []

    def renew(orc):
        real = orc._renew

        def fails(run_id, fence):
            calls.append(1)
            if before is not None:
                before()
            if times is None or len(calls) <= times:
                raise sqlite3.OperationalError("database is locked")
            return real(run_id, fence)

        orc._renew = fails  # in place before the run: no renewal can slip in ahead of it

    return renew, calls


def _heartbeat_errors(orc) -> list[str]:
    return [r["detail"] or "" for r in orc.store.db.execute("SELECT detail FROM events WHERE kind='heartbeat_error'")]


@pytest.mark.parametrize("late, retried", [(39.0, True), (40.0, False)])
def test_a_failed_renewal_is_retried_only_if_the_retry_lands_before_the_lease_runs_out(make_orc, late, retried):
    """C85, the late renewal: the claim's lease runs out at 120 s and a renewal comes every 40 s. One that
    comes `late` seconds late, at 40 + late, and fails, is retried only if the retry, 40 s on (80 + late), still lands
    before 120 s: 39 s late it is, 40 s late the runner stops. The heartbeat's sleep and clock are scripted,
    so how late the renewal is decides it, not the machine."""
    clock = StepClock()
    seen = {}

    def waits(inp, ctx):
        seen["cancelled"] = _until(ctx.cancel)
        clock.tick = 1000.0  # decided: from here time runs, so the lost lease dead-letters and the run ends
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=Beats(clock, late=(late,)),
    )
    renew, _ = _failing()
    renew(orc)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    errors = _heartbeat_errors(orc)
    assert ["retrying" in e for e in errors] == ([True, False] if retried else [False]), errors


def test_a_heartbeat_that_fails_cancels_the_runner_as_lease_lost(make_orc):
    """Steering's review of mailbox-invariants, finding 2: an exception in the heartbeat (a locked database)
    was swallowed by `gather(..., return_exceptions=True)`. The runner kept working with no lease being
    renewed, so another worker could reclaim while it worked. Now it is cancelled, as a lost lease."""
    clock = StepClock()
    seen = {}
    wake = Wake()  # a third beat, which a heartbeat that gave up never asks for, ends the call

    def waits(inp, ctx):
        wake.register(ctx.cancel)
        seen["cancelled"] = _until(ctx.cancel)  # the cancel is an event: wait on it, not on a clock
        clock.tick = 1000.0  # decided: from here time runs, so the lost lease dead-letters and the run ends
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=Beats(clock, n=2, wake=wake),
    )
    renew, _ = _failing()
    renew(orc)  # every renewal fails: retried at 40 s, given up at 80 s, when the next would land too late
    row = drive(orc, "g", "a")
    assert not wake.fired, "the heartbeat went on renewing after a renewal it could not retry in time"
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    assert row["status"] != "done"


def test_a_heartbeat_whose_error_log_also_fails_still_cancels_the_runner(make_orc, capsys):
    """Steering's verification of 153ff60, item 1: the heartbeat logged before it cancelled, and `store.log`
    writes outside a transaction. With the database locked the log raised too, `gather` swallowed it, and
    the runner kept working with no lease. Now it cancels first and logs in its own `try`."""
    import sqlite3

    clock = StepClock()
    seen = {}

    wake = Wake()  # the failing error log ends the call: a heartbeat that logged first never cancelled it

    def waits(inp, ctx):
        wake.register(ctx.cancel)
        seen["cancelled"] = _until(ctx.cancel)
        clock.tick = 1000.0  # decided: from here time runs, so the lost lease dead-letters and the run ends
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=Beats(clock),
    )
    real_log = orc.store.log

    def log(run_id, agent, kind, detail=""):
        if kind == "heartbeat_error":
            if not detail.endswith("retrying"):  # the give-up's log, not the retry's at 40 s
                wake.fire()
            raise sqlite3.OperationalError("database is locked")
        return real_log(run_id, agent, kind, detail)

    orc.store.log = log  # the error log fails, the rest of the run's log works
    renew, _ = _failing()
    renew(orc)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    # the lost log line is not silent (re-verification of 9c7b703, item 4): one line on stderr, no event
    assert "could not log heartbeat_error" in capsys.readouterr().err


def test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel(make_orc):
    """Steering's verification of 153ff60, item 2: one failed renewal cancelled a runner whose lease was still
    valid, and spent an attempt. Now a renewal that raises is retried while the next one can still land
    before the lease expires."""
    clock = StepClock()
    wake = Wake()
    beats = Beats(clock, n=4, wake=wake)

    def waits(inp, ctx):
        wake.register(ctx.cancel)
        _until(ctx.cancel)  # the failed renewal at 40 s, then renewals at 80, 120 and 160 s; the fifth beat ends it
        clock.tick = 1000.0  # decided: from here time runs, so a run whose lease was lost still ends
        return act(final="done")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=beats,
    )
    renew, calls = _failing(times=1)
    renew(orc)
    row = drive(orc, "g", "a")
    # the wake fired after four renewals, the heartbeat renewing on after its one failure, and found the runner
    # not yet told to stop: only the scripted wake stopped it (codex row 2 on 2e55e73)
    assert wake.were_set == [False] and len(calls) == 4
    assert row["status"] == "ungated"
    assert [r["outcome"] for r in records(orc, row["id"])] == ["ok"]  # never stopped as a lost lease


def test_a_renewal_that_blocks_past_the_lease_and_then_fails_cancels(make_orc):
    """Steering's re-verification of 9c7b703, item 1: the heartbeat read the clock before the renewal, which can
    block for SQLite's 5 s busy timeout. A renewal that failed after the lease ran out was then retried, on the
    stale time, and the runner worked on with no lease. The clock is read after the renewal returns now."""
    clock = StepClock()
    seen = {}

    def waits(inp, ctx):
        seen["cancelled"] = _until(ctx.cancel)
        clock.tick = 1000.0  # decided: from here time runs, so the lost lease dead-letters and the run ends
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=Beats(clock),
    )
    # blocked on the lock past the lease, then failed; the renewals after it would work
    renew, _ = _failing(times=1, before=lambda: clock.advance(orc.limits.lease_seconds + 1) if not seen else None)
    renew(orc)
    row = drive(orc, "g", "a")
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"
    # cancelled at that failure, not retried once more on the stale time (the renewal's deadline, item E,
    # would catch the retry, which hid this check: CI run 48519835156 on d29ae32)
    details = _heartbeat_errors(orc)
    assert not any("retrying" in d for d in details), details


def test_the_renewal_runs_off_the_event_loop(make_orc):
    """Steering's re-verification of 9c7b703, item 2: the renewal is synchronous SQLite, which can block for the
    busy timeout; on the event loop it stalled every other worker. It runs in a thread now."""
    clock = StepClock()
    threads = []
    renewed = threading.Event()

    def waits(inp, ctx):
        _until(renewed)
        return act(final="ok")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)], lease_seconds=120.0, clock=clock, sleep=Beats(clock, n=1)
    )
    real = orc._renew

    def spy(run_id, fence):
        threads.append(threading.current_thread() is threading.main_thread())
        renewed.set()
        return real(run_id, fence)

    orc._renew = spy
    assert drive(orc, "g", "a")["status"] == "ungated"
    assert threads and not any(threads), "a renewal ran on the event loop's thread"


def test_a_renewal_that_never_returns_cancels_the_runner_when_the_lease_runs_out(make_orc):
    """Item E, lease renewal without a deadline: the heartbeat awaited its renewal however long it took, so a
    renewal stuck on the database kept the runner working past its lease, beside the worker that reclaimed
    the message. The renewal now has the lease's remaining time; past it, the runner stops as lease_lost.
    The first renewal is scripted to start 0.1 s before the lease runs out, so its deadline is that 0.1 s,
    and the deadline is scripted too: the database never answers, and no real time passes (codex row 1)."""
    clock = StepClock()
    wake = Wake()
    deadline = Deadline(clock)  # the renewal never answers
    seen = {}

    def waits(inp, ctx):
        wake.register(ctx.cancel)
        seen["cancelled"] = _until(ctx.cancel)
        clock.tick = 1000.0  # decided: from here time runs, so the run ends
        return act(final="too late")

    orc = make_orc(
        [Node("a", FnRunner(waits), "", can_finish=True)],
        lease_seconds=120.0,
        max_attempts=1,
        clock=clock,
        sleep=Beats(clock, late=(79.9,), n=1),
        deadline=deadline,
    )
    real = orc._renew

    def reached(run_id, fence):  # only a renewal with no deadline gets here: the runner is stopped to end it
        wake.fire()
        return real(run_id, fence)

    orc._renew = reached
    row = drive(orc, "g", "a")
    assert deadline.given == [pytest.approx(0.1)]  # bounded by what was left of the lease
    assert seen["cancelled"] is True and not wake.fired  # the heartbeat stopped it; the renewal never got through
    assert records(orc, row["id"])[0]["outcome"] == "lease_lost"


def test_a_renewals_deadline_is_asyncios_unless_a_test_scripts_it():
    """Item E's seam: the test above scripts the renewal's deadline, so only this one shows that a run left
    with the default bounds its renewal by asyncio's real one."""
    from agentgraph.core import Limits

    assert Limits(clock=lambda: 0.0).deadline is asyncio.wait_for
