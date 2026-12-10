"""3.5 Quiet runs are reported as stalled; waiting on the human is not a stall."""

import asyncio
import threading

from agentgraph.core import HUMAN, Node, RunnerError

from .conftest import FnRunner, act, drive


def test_run_stalls_after_dead_lettering(make_orc):
    def boom(i, c):
        raise RunnerError("no")

    orc = make_orc([Node("a", FnRunner(boom), "", can_finish=True)], max_attempts=1)
    row = drive(orc, "g", "a")
    assert row["status"] == "stalled" and "1 dead-lettered" in row["result"]


def test_waiting_on_the_human_is_not_a_stall(make_orc):
    # C78: the window began at the run's start, so a slow agent start (a Windows runner) used it up and the
    # mutant that counts the human's message as no work survived. It now begins once the agent has asked.
    asked = threading.Event()

    def ask(i, c):
        asked.set()
        return act(send=[(HUMAN, "which dataset?")])

    orc = make_orc([Node("a", FnRunner(ask), "", [HUMAN])])

    async def watch(orc, run_id):
        assert await asyncio.to_thread(asked.wait, 10)
        await asyncio.sleep(orc.limits.stall_seconds * 10)
        status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
        assert status == "running"
        orc.control.set_status(run_id, "cancelled")

    assert drive(orc, "g", "a", during=watch)["status"] == "cancelled"
