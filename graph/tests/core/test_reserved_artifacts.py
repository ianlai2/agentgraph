"""Review defect 6: only the runner that produces an artifact may write it.

The verifier checks out whatever SHA the `handoff` artifact names, so an agent that could write
`handoff` could point it at any commit. A runner declares `produces = {key, ...}`, just as it
declares `requires`. A key any node produces is reserved: an action from any other node that
writes it is rejected by name, before anything is applied.
"""

import json
from dataclasses import dataclass, field

from agentgraph.core import Node

from .conftest import FnRunner, act, drive, records

HANDOFF = json.dumps({"branch": "change", "sha": "a" * 40})
FORGED = json.dumps({"branch": "change", "sha": "b" * 40})


@dataclass
class Producer(FnRunner):
    produces: frozenset[str] = field(default_factory=lambda: frozenset({"handoff"}))


def test_only_the_producer_may_write_a_reserved_artifact(make_orc):
    def coord(inp, ctx):
        if ctx.attempt == 1:  # forges a handoff of its own
            return act(send=[("i", "go")], artifacts={"handoff": FORGED})
        return act(send=[("i", "go")])

    seen = {}

    def impl(inp, ctx):
        return act(send=[("v", "verify")], artifacts={"handoff": HANDOFF})

    def ver(inp, ctx):
        seen["handoff"] = inp.artifacts["handoff"]
        return act(final="ok")

    orc = make_orc(
        [
            Node("c", FnRunner(coord), "", ["i"]),
            Node("i", Producer(impl), "", ["v"]),
            Node("v", FnRunner(ver), "", can_finish=True),
        ]
    )
    row = drive(orc, "g", "c")
    assert row["status"] == "ungated"
    recs = records(orc, row["id"])
    assert (recs[0]["agent"], recs[0]["outcome"]) == ("c", "invalid_action")
    assert "'handoff'" in recs[0]["detail"] and "'i'" in recs[0]["detail"]  # names the key and its producer
    assert seen["handoff"] == HANDOFF  # the forged SHA never reached the board


def test_a_key_nobody_produces_stays_open(make_orc):
    orc = make_orc(
        [Node("a", FnRunner(lambda inp, ctx: act(final="ok", artifacts={"notes": "x"})), "", can_finish=True)]
    )
    assert drive(orc, "g", "a")["status"] == "ungated"
