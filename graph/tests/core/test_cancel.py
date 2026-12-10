"""3.8 Cancelling discards in-flight output."""

import asyncio
import threading

from agentgraph.core import Node

from .conftest import FnRunner, act, drive, messages, records


def test_action_after_cancel_is_discarded(make_orc):
    started, release = threading.Event(), threading.Event()
    seen = {}

    def fn(inp, ctx):
        started.set()
        release.wait(10)
        seen["cancelled"] = ctx.cancelled()
        return act(send=[("b", "late")], artifacts={"late": "x"})

    orc = make_orc(
        [Node("a", FnRunner(fn), "", ["b"], concurrency=1), Node("b", FnRunner(lambda i, c: act()), "")],
        lease_seconds=0.3,
    )

    async def cancel(orc, run_id):
        while not started.is_set():
            await asyncio.sleep(0.01)
        orc.control.set_status(run_id, "cancelled")
        await asyncio.sleep(0.25)  # let the heartbeat notice
        release.set()
        await asyncio.sleep(0.2)

    row = drive(orc, "g", "a", during=cancel)
    assert row["status"] == "cancelled"
    assert not [m for m in messages(orc, row["id"]) if m["recipient"] == "b"]
    assert orc.store.db.execute("SELECT COUNT(*) c FROM artifacts WHERE run_id=?", (row["id"],)).fetchone()["c"] == 0
    assert seen["cancelled"] is True
    assert records(orc, row["id"])[-1]["outcome"] == "cancelled"
