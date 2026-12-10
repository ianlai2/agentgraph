"""3.11 A question to the human waits for the human: no agent claims or answers it."""

import asyncio

from agentgraph.core import HUMAN, Node

from .conftest import FnRunner, act, drive


def test_question_to_human_is_never_claimed_by_an_agent(make_orc):
    asker = FnRunner(lambda i, c: act(send=[(HUMAN, "ship it?")]) if not asker.calls[1:] else act())
    other = FnRunner(lambda i, c: act())
    orc = make_orc([Node("a", asker, "", [HUMAN, "b"]), Node("b", other, "", ["a"], concurrency=2)])

    async def watch(orc, run_id):
        await asyncio.sleep(0.6)
        q = orc.store.db.execute("SELECT * FROM messages WHERE run_id=? AND recipient=?", (run_id, HUMAN)).fetchone()
        assert q["status"] == "queued" and q["attempts"] == 0
        assert len(asker.calls) == 1 and other.calls == []
        st = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
        assert st == "running"
        orc.control.set_status(run_id, "cancelled")

    drive(orc, "g", "a", during=watch)
