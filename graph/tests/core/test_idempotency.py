"""3.6 Repeated sends do not duplicate work."""

from agentgraph.core import HUMAN, Node
from agentgraph.core.control import _enqueue

from .conftest import FnRunner, act, drive


def test_same_send_from_same_parent_is_stored_once(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act()), "")])
    run_id = orc.control.start_run("g", "a")
    with orc.store.tx() as db:
        _enqueue(db, run_id, "a", "b", "same", parent=1)
        _enqueue(db, run_id, "a", "b", "same", parent=1)
    n = orc.store.db.execute("SELECT COUNT(*) c FROM messages WHERE recipient='b'").fetchone()["c"]
    assert n == 1


def test_duplicate_question_suppressed(make_orc):
    asker = FnRunner(lambda i, c: act(send=[(HUMAN, "which dataset?")]))
    fan = FnRunner(lambda i, c: act(send=[("q1", "go"), ("q2", "go")]))
    orc = make_orc(
        [Node("lead", fan, "", ["q1", "q2"]), Node("q1", asker, "", [HUMAN]), Node("q2", asker, "", [HUMAN])]
    )

    async def settle(orc, run_id):
        import asyncio

        for _ in range(100):
            if len(asker.calls) >= 2:
                break
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        orc.control.set_status(run_id, "cancelled")

    row = drive(orc, "g", "lead", during=settle)
    qs = orc.store.db.execute("SELECT * FROM messages WHERE run_id=? AND recipient=?", (row["id"], HUMAN)).fetchall()
    assert len(asker.calls) == 2 and len(qs) == 1
