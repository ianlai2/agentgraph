"""4.1 One contract: scripted and headless runners are interchangeable in a graph."""

from agentgraph.core import Node
from agentgraph.runners.scripted import ScriptedRunner
from tests.core.conftest import drive, records

from .conftest import fake_runner, scenario


def test_scripted_and_headless_interchangeable(tmp_path, make_orc):
    # planner is a headless claude (fake CLI replaying an Action that messages `coder`);
    # coder is scripted and finishes the run.
    planner, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok_action.json"), model="opus")
    coder = ScriptedRunner(lambda inp: {"final": "built"}, latency=(0, 0))
    orc = make_orc([Node("planner", planner, "Plan.", ["coder"]), Node("coder", coder, "Code.", can_finish=True)])
    row = drive(orc, "train a baseline", "planner", timeout=30)
    assert row["status"] == "ungated" and row["result"] == "[inconclusive: no verifier in the graph] built"
    recs = records(orc, row["id"])
    assert [(r["agent"], r["runner"], r["vendor"], r["outcome"]) for r in recs] == [
        ("planner", "claude-cli", "anthropic", "ok"),
        ("coder", "scripted", "scripted", "ok"),
    ]
    assert recs[0]["session_id"] == "ee10c614-9b7d-4fbe-89be-7fbd188f33b8" and recs[0]["tokens_in"] > 0
