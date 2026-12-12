"""3.8 Cancelling discards in-flight output."""

import asyncio

from agentgraph.core import Node

from .conftest import Beats, FnRunner, StepClock, act, messages, records


def test_action_after_cancel_is_discarded(make_orc):
    # C85's sweep: the heartbeat was given a fixed 0.25 s to notice the cancel before the runner returned, so a
    # slow runner could fail a correct head. The call is handled directly now, on a scripted heartbeat clock,
    # and the runner waits on the cancel event itself.
    clock = StepClock()
    seen = {}

    def fn(inp, ctx):
        orc.control.set_status(run_id, "cancelled")  # cancelled while the runner works
        seen["cancelled"] = ctx.cancel.wait(10)  # set by the heartbeat once its renewal sees the run ended
        return act(send=[("b", "late")], artifacts={"late": "x"})

    orc = make_orc(
        [Node("a", FnRunner(fn), "", ["b"], concurrency=1), Node("b", FnRunner(lambda i, c: act()), "")],
        lease_seconds=120.0,
        clock=clock,
        sleep=Beats(clock),
    )
    run_id = orc.start_run("g", "a")
    asyncio.run(orc._handle(orc.nodes["a"], orc._claim("a")))
    status = orc.store.db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()["status"]
    assert status == "cancelled"
    assert not [m for m in messages(orc, run_id) if m["recipient"] == "b"]
    assert orc.store.db.execute("SELECT COUNT(*) c FROM artifacts WHERE run_id=?", (run_id,)).fetchone()["c"] == 0
    assert seen["cancelled"] is True
    assert records(orc, run_id)[-1]["outcome"] == "cancelled"
