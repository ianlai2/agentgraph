"""3.5 Quiet runs are reported as stalled; waiting on the human is not a stall."""

import asyncio

from agentgraph.core import HUMAN, Node, RunnerError

from .conftest import FnRunner, act, drive


def test_run_stalls_after_dead_lettering(make_orc):
    def boom(i, c):
        raise RunnerError("no")

    orc = make_orc([Node("a", FnRunner(boom), "", can_finish=True)], max_attempts=1)
    row = drive(orc, "g", "a")
    assert row["status"] == "stalled" and "1 dead-lettered" in row["result"]


def test_waiting_on_the_human_is_not_a_stall(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(send=[(HUMAN, "which dataset?")])), "", [HUMAN])])

    async def watch(orc, run_id):
        await asyncio.sleep(orc.limits.stall_seconds * 4)
        status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
        assert status == "running"
        orc.control.set_status(run_id, "cancelled")

    assert drive(orc, "g", "a", during=watch)["status"] == "cancelled"
