"""Review risk 7: in a graph with a verifier, a run ends only on a passing verdict for the current handoff.

The test gate and verdict were recorded but not enforced: a coordinator could send `final` before the
verifier ran, or after a `fail`. Now a `final` needs the latest verifier verdict to be `pass`, its gate
not failed, and its SHA the one the current handoff names. A graph with no verifier is unaffected.
"""

import json
from dataclasses import dataclass, field

from agentgraph.core import Node, RunResult

from .conftest import FnRunner, act, drive, records


def handoff(sha: str) -> str:
    return json.dumps({"branch": "c", "sha": sha})


@dataclass
class Verifier(FnRunner):
    role: str = "verifier"
    requires: dict[str, list[str]] = field(default_factory=lambda: {"handoff": ["branch", "sha"]})


def verifier(verdict: str, gate: str | None = "pass", sha: str | None = None):
    def run(inp, ctx):
        seen = json.loads(inp.artifacts["handoff"])["sha"]
        return RunResult(act(send=[("c", verdict)]), {"verdict": verdict, "gate_result": gate, "sha": sha or seen})

    return Verifier(run)


def graph(make_orc, ver, coord):
    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    return make_orc(
        [
            Node("c", FnRunner(coord), "", ["i"], can_finish=True),
            Node("i", impl, "", ["v"]),
            Node("v", ver, "", ["c"]),
        ]
    )


def finish_when_told(inp, ctx):
    if any(m["from"] == "v" for m in inp.inbox):
        return act(final="shipped")
    return act(send=[("i", "build it")])


def test_a_run_ends_on_a_passing_verdict(make_orc):
    row = drive(graph(make_orc, verifier("pass"), finish_when_told), "g", "c")
    assert (row["status"], row["result"]) == ("done", "shipped")


def test_final_before_any_verdict_is_rejected(make_orc):
    def eager(inp, ctx):
        if ctx.attempt == 1 and not any(m["from"] == "v" for m in inp.inbox):
            return act(final="shipped without review")
        return finish_when_told(inp, ctx)

    orc = graph(make_orc, verifier("pass"), eager)
    row = drive(orc, "g", "c")
    recs = records(orc, row["id"])
    assert (recs[0]["agent"], recs[0]["outcome"]) == ("c", "invalid_action")
    assert "verdict" in recs[0]["detail"]
    assert (row["status"], row["result"]) == ("done", "shipped")  # only after the verifier passed it


def test_a_failing_verdict_or_gate_blocks_final(make_orc):
    for ver in (verifier("fail"), verifier("pass", gate="fail")):
        orc = graph(make_orc, ver, finish_when_told)
        row = drive(orc, "g", "c", timeout=3.0)
        assert row["status"] != "done"
        assert any(r["outcome"] == "invalid_action" and "verdict" in r["detail"] for r in records(orc, row["id"]))
        orc.store.close()
        orc.records.close()


def test_a_verdict_on_an_older_handoff_does_not_count(make_orc):
    orc = graph(make_orc, verifier("pass", sha="b" * 40), finish_when_told)
    row = drive(orc, "g", "c", timeout=3.0)
    assert row["status"] != "done"


def test_a_graph_without_a_verifier_finishes_freely(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda inp, ctx: act(final="ok")), "", can_finish=True)])
    assert drive(orc, "g", "a")["status"] == "done"
