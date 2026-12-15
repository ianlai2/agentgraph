"""How a run ends when nothing finishes it: a whole-run wall clock, and a node dead-lettered."""

import asyncio
import sqlite3
import threading

import pytest

from agentgraph.core import Node
from agentgraph.core.store import SCHEMA_SQL
from agentgraph.core.types import RunnerError

from .conftest import FnRunner, StepClock, act, drive, records
from .test_leases import _until  # its one capped event wait; none of these tests times anything


def _row(orc, run_id):
    return orc.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()


# --- the run's wall clock (steering, after the template's first live run)


def test_a_run_past_its_wall_clock_ends_timed_out_and_its_call_is_stopped(make_orc):
    """A call in flight when the run's wall clock runs out is stopped at once, and the run ends `timed_out`
    with the limit named, not `failed` nor `stalled`: a per-call timeout alone never bounds the whole run."""
    clock = StepClock()
    entered, stopped = threading.Event(), threading.Event()
    seen = {}

    def slow(inp, ctx):
        seen["cancel"] = ctx.cancel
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
            # and stops the call in flight in that same pass: a state read at once, not a wait that runs out
            assert seen["cancel"].is_set(), "the call in flight was not stopped with the run"
            assert await asyncio.to_thread(_until, stopped)
            return row
        finally:
            if "cancel" in seen:
                seen["cancel"].set()  # a call the run did not stop ends here, not at its 10 s cap (audit, 1)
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
    assert _row(orc, run_id)["status"] == "running"  # no wall clock ended it
    batch = orc._claim("a")
    assert len(batch) == 1
    asyncio.run(orc._handle(orc.nodes["a"], batch))
    assert len(r.calls) == 1 and _row(orc, run_id)["status"] == "ungated"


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


# --- a finisher ends a run as failed (steering, after the template's fourth live attempt)


def _failing(**fields):
    return {**act(artifacts={"outcome": "FAIL: below threshold"}), **fields}


def test_a_finisher_may_end_a_run_failed_with_its_reason(make_orc):
    """The template's finisher wrote a FAIL outcome and the run stayed `running`: a finishing node could end a
    run only as `done`. `fail` ends it `goal_failed` with the reason as its result, its artifacts applied, and
    it is never `done`, `failed` (a budget), `stalled`, `dead_lettered` or `timed_out`."""
    orc = make_orc([Node("a", FnRunner(lambda inp, ctx: _failing(fail="accuracy 0.41 < 0.9")), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert (row["status"], row["result"]) == ("goal_failed", "accuracy 0.41 < 0.9")
    assert orc._artifacts(row["id"]) == {"outcome": "FAIL: below threshold"}
    ends = orc.store.db.execute("SELECT kind, detail FROM events WHERE run_id=? AND agent='orchestrator'", (row["id"],))
    assert [tuple(e) for e in ends] == [("goal_failed", "accuracy 0.41 < 0.9")]


def test_a_failed_end_needs_no_verdict_and_never_reads_as_a_pass(make_orc):
    """A run with a verifier ends `done` only on a passing verdict; ending it failed asks for none, as it
    claims nothing passed."""
    from .test_final_gate import graph, verifier

    row = drive(graph(make_orc, verifier("proved"), lambda inp, ctx: _failing(fail="gave up")), "g", "c")
    assert (row["status"], row["result"]) == ("goal_failed", "gave up")


def test_only_a_node_that_may_finish_can_end_a_run_failed(make_orc):
    def worker(inp, ctx):
        return act(send=[("b", "done")]) if inp.retry_error else _failing(fail="not mine to say")

    orc = make_orc(
        [
            Node("a", FnRunner(worker), "", ["b"]),
            Node("b", FnRunner(lambda inp, ctx: act(final="shipped")), "", can_finish=True),
        ]
    )
    row = drive(orc, "g", "a")
    first = records(orc, row["id"])[0]
    assert (first["outcome"], "a is not allowed to finish the run" in first["detail"]) == ("edge_violation", True)
    assert row["status"] == "ungated"


@pytest.mark.parametrize(
    ("fields", "said"),
    [({"final": "shipped", "fail": "and failed"}, "'final' or 'fail', not both"), ({"fail": 3}, "'fail' must be")],
)
def test_a_fail_is_validated_like_a_final(make_orc, fields, said):
    def fn(inp, ctx):
        return act(final="shipped") if inp.retry_error else _failing(**fields)

    orc = make_orc([Node("a", FnRunner(fn), "", can_finish=True)])
    row = drive(orc, "g", "a")
    first = records(orc, row["id"])[0]
    assert (first["outcome"], said in first["detail"]) == ("invalid_action", True), first["detail"]
    assert row["status"] == "ungated"


def test_the_schema_offers_fail_and_the_prompt_offers_it_to_a_finisher_only():
    from agentgraph.core.prompt import render_prompt
    from agentgraph.core.types import ACTION_SCHEMA, AgentInput

    assert "fail" in ACTION_SCHEMA["properties"] and "fail" in ACTION_SCHEMA["required"]
    told = {can: render_prompt(AgentInput("r", "g", "a", "", [], {}, [], can)) for can in (True, False)}
    assert "`fail`" in told[True] and "leave `final` and `fail` empty" in told[False]
