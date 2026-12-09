"""Characterization: the scripted demo graph runs to `done` (task 1.2).

Written against the flat layout before the move, so the move is proven to
preserve behaviour.
"""

import asyncio
import random

from agentgraph import Limits, Orchestrator
from agentgraph.examples import demo_graph as demo


def test_scripted_demo_runs_to_done(tmp_path):
    random.seed(7)
    nodes = demo.scripted_graph()
    for n in nodes:
        assert isinstance(n.provider, demo.Scripted)
        n.provider.flaky = 0.0  # deterministic: no simulated timeouts
    orc = Orchestrator(nodes, str(tmp_path / "t.db"), Limits(lease_seconds=2, poll_seconds=0.05, retry_base=0.01))

    async def go():
        orc.start()
        run = orc.start_run("Build a rate limiter", entry="planner")
        row = await orc.wait(run, timeout=20)
        await orc.stop()
        return row

    row = asyncio.run(go())
    assert row["status"] == "done"
    assert "RateLimiter" in row["result"]
