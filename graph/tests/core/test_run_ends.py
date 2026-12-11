"""How a run ends when nothing finishes it: a whole-run wall clock, and a node dead-lettered."""

import asyncio
import sqlite3
import threading

import pytest

from agentgraph.core import Node
from agentgraph.core.store import SCHEMA_SQL
from agentgraph.core.types import RunnerError

from .conftest import FnRunner, StepClock, act, drive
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


def test_a_mailbox_from_before_messages_recorded_their_death_gains_it(make_orc, tmp_path):
    """Codex round 10, row 4: a dead message records when it died; an older mailbox gains the column."""
    old = sqlite3.connect(tmp_path / "mailbox.db")
    old.executescript(SCHEMA_SQL.replace(", dead_at REAL", ""))
    assert "dead_at" not in {r[1] for r in old.execute("PRAGMA table_info(messages)")}
    old.close()
    orc = make_orc([Node("a", FnRunner(lambda i, c: act()), "", can_finish=True)])
    assert "dead_at" in {r[1] for r in orc.store.db.execute("PRAGMA table_info(messages)")}


# --- a run that went quiet because a node was dead-lettered


def _always_fails(inp, ctx):
    raise RunnerError("worktree could not be created: E-REG-01")


def test_a_run_that_went_quiet_with_a_node_dead_lettered_ends_saying_which_and_why(make_orc):
    """The template's first live run: an implementer whose worktree could not be created was dead-lettered
    after its attempts, and the run ended `stalled`, like a run with nothing to do. It ends `dead_lettered`
    now, its result naming the node and its last error, so a driver does not infer it from artifacts."""
    orc = make_orc(
        [Node("planner", FnRunner(lambda i, c: act(send=[("impl", "build it")])), "", ["impl"]),
         Node("impl", FnRunner(_always_fails), "", can_finish=True)],
        max_attempts=2,
    )  # fmt: skip
    row = drive(orc, "g", "planner")
    assert row["status"] == "dead_lettered", dict(row)
    assert "impl" in row["result"] and "worktree could not be created: E-REG-01" in row["result"], row["result"]
    assert "planner" not in row["result"].split("last error")[0], row["result"]


def test_a_quiet_run_with_nothing_dead_still_ends_stalled(make_orc):
    """`stalled` keeps its meaning: nothing pending, nothing dead, and no final answer."""
    orc = make_orc([Node("a", FnRunner(lambda i, c: act()), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert row["status"] == "stalled" and "0 dead-lettered" in row["result"], dict(row)


def test_a_dead_lettered_run_revives_and_ends_like_a_stalled_one(make_orc):
    """An operator's instruction revives it, it can be resumed or cancelled, as a stalled run can."""
    orc = make_orc([Node("a", FnRunner(_always_fails), "", can_finish=True)], max_attempts=1)
    row = drive(orc, "g", "a")
    assert row["status"] == "dead_lettered"
    orc.ping(row["id"], "a", "try again")
    assert _row(orc, row["id"])["status"] == "running"
    for to in ("running", "cancelled"):
        rid = drive(orc, "g", "a")["id"]
        assert _row(orc, rid)["status"] == "dead_lettered"
        orc.control.set_status(rid, to)
        assert _row(orc, rid)["status"] == to


@pytest.mark.parametrize("later", ["failed-call", "expired-lease"])
def test_the_last_error_of_a_dead_lettered_run_is_the_latest_to_die(make_orc, later):
    """Codex round 10, row 4: the "last error" was the dead message with the highest id, so a message sent
    early that died late was reported as if an older failure came last. It is the latest dead-lettering in
    time, whether a failed call or an expired lease on its last attempt dead-lettered it."""
    clock = StepClock()
    idle = FnRunner(lambda i, c: act())
    orc = make_orc(
        [Node("a", idle, "", ["x", "y"], can_finish=True), Node("x", idle, ""), Node("y", idle, "")],
        clock=clock,
        max_attempts=1,
    )
    run_id = orc.start_run("g", "a")
    db = orc.store.db
    with orc.store.tx() as tx:
        tx.execute("UPDATE messages SET status='done' WHERE run_id=?", (run_id,))
        lease = clock.now + 1  # x's lease runs out before y fails
        sent = [
            tx.execute(
                "INSERT INTO messages(run_id,sender,recipient,content,status,attempts,lease_until,created)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (run_id, "a", to, "go", "leased", 1, lease if to == "x" else clock.now + 3600, clock.now),
            ).lastrowid
            for to in ("x", "y")  # x is sent first, so it has the lower id
        ]
    orc._fail_batch(orc.nodes["y"], run_id, [(sent[1], 1)], "y broke first", retry=False)
    clock.advance(5)
    if later == "failed-call":
        orc._fail_batch(orc.nodes["x"], run_id, [(sent[0], 1)], "x broke last", retry=False)
    else:
        orc._claim("x")
    clock.advance(orc.limits.stall_seconds + 1)
    db.execute("UPDATE runs SET updated=? WHERE id=?", (clock.now - orc.limits.stall_seconds - 1, run_id))
    db.commit()
    orc._watch_once()
    row = _row(orc, run_id)
    assert row["status"] == "dead_lettered", dict(row)
    last = row["result"].split("last error")[1]
    assert last.startswith(" (x): "), row["result"]
