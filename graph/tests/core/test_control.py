"""3.7 Humans can steer a run: pause, resume, revive, and refusal on ended runs."""

import asyncio

import pytest

from agentgraph.core import HUMAN, Node, RunnerError

from .conftest import FnRunner, act, drive


def test_pause_holds_work_until_resume(make_orc):
    r = FnRunner(lambda i, c: act(final="ok"))
    orc = make_orc([Node("a", r, "", can_finish=True)])
    run_id = orc.control.start_run("g", "a")
    orc.control.set_status(run_id, "paused")

    async def go():
        orc.start()
        try:
            await asyncio.sleep(0.3)
            held = orc.store.db.execute("SELECT status FROM messages WHERE run_id=?", (run_id,)).fetchone()["status"]
            assert held == "queued" and r.calls == []
            orc.control.set_status(run_id, "running")
            return await orc.wait(run_id, timeout=10)
        finally:
            await orc.stop()

    assert asyncio.run(go())["status"] == "ungated"


def test_instruction_revives_a_run_that_went_quiet(make_orc):
    def fn(inp, ctx):
        if inp.inbox[-1]["from"] == HUMAN:
            return act(final="revived")
        raise RunnerError("first attempt fails")

    orc = make_orc([Node("a", FnRunner(fn), "", can_finish=True)], max_attempts=1)
    row = drive(orc, "g", "a")
    assert row["status"] == "dead_lettered"  # run-ends 2.1; revived as a stalled run is
    orc.ping(row["id"], "a", "try again")
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (row["id"],)).fetchone()["status"] == "running"

    async def go():
        orc.start()
        try:
            return await orc.wait(row["id"], timeout=10)
        finally:
            await orc.stop()

    assert asyncio.run(go())["result"] == "[inconclusive: no verifier in the graph] revived"


def test_steering_an_ended_run_is_refused(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(final="ok")), "", can_finish=True)])
    row = drive(orc, "g", "a")
    with pytest.raises(ValueError, match="ended"):
        orc.control.ping(row["id"], "a", "x")
    with pytest.raises(ValueError):
        orc.control.set_status(row["id"], "paused")


def test_answer_clears_the_question(make_orc):
    def fn(inp, ctx):
        if any(m["from"] == HUMAN for m in inp.inbox):
            return act(final="thanks")
        return act(send=[(HUMAN, "which dataset?")])

    orc = make_orc([Node("a", FnRunner(fn), "", [HUMAN], can_finish=True)])

    async def answer(orc, run_id):
        for _ in range(100):
            q = orc.store.db.execute("SELECT status FROM messages WHERE recipient=?", (HUMAN,)).fetchone()
            if q:
                break
            await asyncio.sleep(0.02)
        orc.ping(run_id, "a", "use cifar10")

    row = drive(orc, "g", "a", during=answer)
    assert row["status"] == "ungated"
    q = orc.store.db.execute("SELECT status FROM messages WHERE recipient=?", (HUMAN,)).fetchone()
    assert q["status"] == "done"
