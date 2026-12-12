"""3.5 Quiet runs are reported (stalled, or dead_lettered when a node was); waiting on the human is not a stall."""

import asyncio

from agentgraph.core import HUMAN, Node, RunnerError

from .conftest import FnRunner, StepClock, act


def test_a_run_that_went_quiet_after_dead_lettering_ends_dead_lettered(make_orc):
    def boom(i, c):
        raise RunnerError("no")

    clock = StepClock()  # the watchdog looks once, a stall window after the dead-lettering, on a step clock
    orc = make_orc([Node("a", FnRunner(boom), "", can_finish=True)], max_attempts=1, clock=clock)
    run_id = orc.start_run("g", "a")
    asyncio.run(orc._handle(orc.nodes["a"], orc._claim("a")))  # its one attempt fails: dead-lettered
    clock.advance(orc.limits.stall_seconds + 1)
    orc._watch_once()
    row = orc.store.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    assert row["status"] == "dead_lettered" and "1 message(s) dead-lettered, at a;" in row["result"]


def test_waiting_on_the_human_is_not_a_stall(make_orc):
    # C78: the window began at the run's start, so a slow agent start (a Windows runner) used it up and the
    # mutant that counts the human's message as no work survived. C85: the window was real time too. Now the
    # agent's call is handled directly, then the watchdog looks once, ten stall windows later on a step clock.
    clock = StepClock()
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(send=[(HUMAN, "which dataset?")])), "", [HUMAN])], clock=clock)
    run_id = orc.start_run("g", "a")
    asyncio.run(orc._handle(orc.nodes["a"], orc._claim("a")))  # the agent asks the human; its action is applied
    asked = orc.store.db.execute("SELECT status FROM messages WHERE run_id=? AND recipient=?", (run_id, HUMAN))
    assert [m["status"] for m in asked] == ["queued"]  # waiting on the human, and nothing else is live
    clock.advance(orc.limits.stall_seconds * 10)
    orc._watch_once()
    status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
    assert status == "running"
