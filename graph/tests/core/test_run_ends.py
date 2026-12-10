"""How a run ends when nothing finishes it: a whole-run wall clock, and a node dead-lettered."""

import asyncio
import sqlite3
import threading

from agentgraph.core import Node
from agentgraph.core.store import SCHEMA_SQL
from agentgraph.core.types import RunnerError

from .conftest import FnRunner, StepClock, act
from .test_leases import _until  # its one capped event wait; none of these tests times anything


def _row(orc, run_id):
    return orc.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()


# --- the run's wall clock (steering, after the template's first live run)


def test_a_run_past_its_wall_clock_ends_timed_out_and_its_call_is_stopped(make_orc):
    """A call in flight when the run's wall clock runs out is stopped at once, and the run ends `timed_out`
    with the limit named, not `failed` nor `stalled`: a per-call timeout alone never bounds the whole run."""
    clock = StepClock()
    entered, stopped = threading.Event(), threading.Event()

    def slow(inp, ctx):
        entered.set()
        if _until(ctx.cancel):
            stopped.set()
        raise RunnerError("stopped")

    # A lease long enough that the heartbeat never renews during the test: only the wall clock stops the call.
    orc = make_orc(
        [Node("a", FnRunner(slow), "", can_finish=True)], clock=clock, max_run_seconds=60.0, lease_seconds=3600.0
    )

    async def go():
        orc.start()
        try:
            run_id = orc.start_run("g", "a")
            assert await asyncio.to_thread(_until, entered)
            clock.advance(61)
            orc._watch_once()
            row = _row(orc, run_id)  # the watchdog's pass ends it; no wait on real time
            assert await asyncio.to_thread(_until, stopped), "the call in flight was not stopped with the run"
            return row
        finally:
            await orc.stop()

    row = asyncio.run(go())
    assert row["status"] == "timed_out", dict(row)
    assert "wall clock (60 s)" in row["result"], row["result"]


def test_no_call_starts_once_the_runs_wall_clock_is_spent(make_orc):
    """Checked before every call, like the budgets: a message claimed after the wall clock ran out spends
    no call and starts no runner."""
    clock = StepClock()
    r = FnRunner(lambda i, c: act(final="ok"))
    orc = make_orc([Node("a", r, "", can_finish=True)], clock=clock, max_run_seconds=60.0)
    run_id = orc.start_run("g", "a")
    clock.advance(61)
    batch = orc._claim("a")
    assert batch
    asyncio.run(orc._handle(orc.nodes["a"], batch))
    row = _row(orc, run_id)
    assert r.calls == [] and row["calls"] == 0
    assert row["status"] == "timed_out" and "wall clock" in row["result"]


def test_a_run_with_no_wall_clock_is_not_ended_by_one(make_orc):
    """The limit is off unless set: a run as old as any wall clock still takes its call."""
    clock = StepClock()
    r = FnRunner(lambda i, c: act(final="ok"))
    orc = make_orc([Node("a", r, "", can_finish=True)], clock=clock)
    run_id = orc.start_run("g", "a")
    clock.advance(10 * 24 * 3600)
    orc._watch_once()
    asyncio.run(orc._handle(orc.nodes["a"], orc._claim("a")))
    assert len(r.calls) == 1 and _row(orc, run_id)["status"] == "done"


def test_a_mailbox_from_before_runs_had_a_start_time_gains_it(make_orc, tmp_path):
    """A mailbox made before runs recorded their start gains the column when opened, so a new run's wall
    clock is measured from its start."""
    old = sqlite3.connect(tmp_path / "mailbox.db")  # where make_orc opens its mailbox
    old.executescript(SCHEMA_SQL.replace(", started REAL", ""))
    assert "started" not in {r[1] for r in old.execute("PRAGMA table_info(runs)")}
    old.close()
    clock = StepClock()
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(final="ok")), "", can_finish=True)], clock=clock,
                   max_run_seconds=60.0)  # fmt: skip
    run_id = orc.start_run("g", "a")
    clock.advance(61)
    orc._watch_once()
    assert _row(orc, run_id)["status"] == "timed_out"
