"""Characterization: the scripted demo graph runs to `done` (task 1.2).

Written against the flat layout before the move, so the move is proven to
preserve behaviour.
"""

import asyncio
import random

from agentgraph import Limits, Orchestrator
from agentgraph.examples import demo_graph as demo


def test_scripted_demo_runs_to_its_end(tmp_path):
    random.seed(7)
    nodes = demo.scripted_graph()
    for n in nodes:
        assert isinstance(n.runner, demo.Scripted)
        assert n.runner.flaky == 0.0, "the demo must be deterministic: CI and verify-graph drive it"
    orc = Orchestrator(nodes, str(tmp_path / "t.db"), Limits(lease_seconds=2, poll_seconds=0.05, retry_base=0.01))

    async def go():
        orc.start()
        run = orc.start_run("Build a rate limiter", entry="planner")
        row = await orc.wait(run, timeout=20)
        await orc.stop()
        return row

    row = asyncio.run(go())
    assert row["status"] == "ungated"
    assert "RateLimiter" in row["result"]


def test_the_demo_shows_a_retry_and_always_finishes(tmp_path):
    """The coder's first attempt at each message times out, so every run shows a retry, and no message
    can dead-letter (a random 30% failure rate used to stall about one CI run in a few dozen)."""
    for i in range(3):
        orc = Orchestrator(
            demo.scripted_graph(),
            str(tmp_path / f"t{i}.db"),
            Limits(lease_seconds=2, poll_seconds=0.05, retry_base=0.01),
        )

        async def go(orc=orc):
            orc.start()
            run = orc.start_run("Build a rate limiter", entry="planner")
            row = await orc.wait(run, timeout=20)
            await orc.stop()
            return row

        row = asyncio.run(go())
        assert row["status"] == "ungated"
        outcomes = [r["outcome"] for r in orc.records.db.execute("SELECT outcome FROM run_records WHERE agent='coder'")]
        assert "timeout" in outcomes and "ok" in outcomes  # a coder call in flight at the end is "cancelled"
