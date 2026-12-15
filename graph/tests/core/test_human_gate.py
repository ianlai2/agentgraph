"""3.11 A question to the human waits for the human: no agent claims or answers it."""

import asyncio
import threading

from agentgraph.core import HUMAN, Node

from .conftest import FnRunner, act, drive


def test_question_to_human_is_never_claimed_by_an_agent(make_orc):
    asked = threading.Event()

    def ask(i, c):
        asked.set()
        return act(send=[(HUMAN, "ship it?")]) if not asker.calls[1:] else act()

    asker = FnRunner(ask)
    other = FnRunner(lambda i, c: act())
    orc = make_orc([Node("a", asker, "", [HUMAN, "b"]), Node("b", other, "", ["a"], concurrency=2)])

    async def watch(orc, run_id):
        # C78's sweep: the window begins once the question is asked, not at the run's start
        assert await asyncio.to_thread(asked.wait, 10)
        await asyncio.sleep(0.6)
        q = orc.store.db.execute("SELECT * FROM messages WHERE run_id=? AND recipient=?", (run_id, HUMAN)).fetchone()
        assert q["status"] == "queued" and q["attempts"] == 0
        assert len(asker.calls) == 1 and other.calls == []
        st = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
        assert st == "running"
        orc.control.set_status(run_id, "cancelled")

    drive(orc, "g", "a", during=watch)
