"""C23: a node's inputs are a precondition, checked in code (from the first real claude run).

A runner may declare `requires = {artifact_key: [fields]}`: the JSON artifact it needs before
it can do anything. The orchestrator then (1) rejects a send to that node while the artifact
is missing, naming what is missing, and (2) never invokes the node without it: such a message
is dead-lettered once, without spending a call. A runner that finds its input missing anyway
raises `PreconditionMissing`, which is not retried.
"""

import json
from dataclasses import dataclass, field

from agentgraph.core import Node, PreconditionMissing
from agentgraph.core.prompt import render_prompt

from .conftest import FnRunner, act, drive, messages, records

HANDOFF = json.dumps({"branch": "change", "sha": "a" * 40})


@dataclass
class GatedRunner(FnRunner):
    requires: dict[str, list[str]] = field(default_factory=lambda: {"handoff": ["branch", "sha"]})


def verifier():
    return GatedRunner(lambda inp, ctx: act(final="verified " + json.loads(inp.artifacts["handoff"])["sha"][:7]))


def test_a_send_to_a_node_whose_input_is_missing_is_rejected_by_name(make_orc):
    def impl(inp, ctx):
        if ctx.attempt == 1:
            return act(send=[("v", "please verify")])  # forgot the handoff
        if ctx.attempt == 2:
            return act(send=[("v", "please verify")], artifacts={"handoff": json.dumps({"branch": "change"})})
        return act(send=[("v", "please verify")], artifacts={"handoff": HANDOFF})

    i, v = FnRunner(impl), verifier()
    orc = make_orc([Node("i", i, "", ["v"]), Node("v", v, "", can_finish=True)])
    row = drive(orc, "g", "i")
    assert row["status"] == "done" and row["result"] == "verified aaaaaaa"
    recs = records(orc, row["id"])
    assert [(r["agent"], r["outcome"]) for r in recs] == [
        ("i", "invalid_action"),
        ("i", "invalid_action"),
        ("i", "ok"),
        ("v", "ok"),
    ]
    assert "'handoff'" in recs[0]["detail"] and "missing" in recs[0]["detail"]
    assert "'sha'" in recs[1]["detail"] and "'branch'" not in recs[1]["detail"]
    assert len(v.calls) == 1  # the verifier never ran without its input


def test_a_retry_is_told_why_the_previous_attempt_was_rejected(make_orc):
    def impl(inp, ctx):
        if ctx.attempt == 1:
            return act(send=[("v", "please verify")])
        return act(send=[("v", "please verify")], artifacts={"handoff": HANDOFF})

    i = FnRunner(impl)
    orc = make_orc([Node("i", i, "", ["v"]), Node("v", verifier(), "", can_finish=True)])
    assert drive(orc, "g", "i")["status"] == "done"
    first, second = i.calls
    assert first.retry_error == ""
    assert "'handoff'" in second.retry_error
    assert "previous attempt" in render_prompt(second) and "'handoff'" in render_prompt(second)


def test_a_node_is_never_invoked_without_its_input_and_no_call_is_spent(make_orc):
    v = verifier()
    orc = make_orc([Node("v", v, "", can_finish=True)], max_attempts=5)
    row = drive(orc, "g", "v")  # the operator starts the run at the verifier, with no handoff
    assert row["status"] == "stalled"
    assert v.calls == [] and row["calls"] == 0 and records(orc, row["id"]) == []
    (m,) = messages(orc, row["id"])
    assert m["status"] == "dead" and m["attempts"] == 1 and "'handoff'" in m["error"]


def test_a_runner_that_finds_its_input_missing_is_not_retried(make_orc):
    def fn(inp, ctx):
        raise PreconditionMissing("no handoff to verify")

    r = FnRunner(fn)
    orc = make_orc([Node("v", r, "", can_finish=True)], max_attempts=5)
    row = drive(orc, "g", "v")
    assert row["status"] == "stalled" and row["calls"] == 1 and len(r.calls) == 1
    assert [x["outcome"] for x in records(orc, row["id"])] == ["precondition_missing"]
    (m,) = messages(orc, row["id"])
    assert m["status"] == "dead" and "no handoff" in m["error"]
