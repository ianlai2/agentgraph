"""3.1 Edges restrict who may message whom; only finishers may finish."""

import pytest

from agentgraph.core import Node, Orchestrator

from .conftest import FnRunner, act, drive, messages, records


def test_message_to_non_neighbour_is_rejected(make_orc):
    a = FnRunner(lambda i, c: act(send=[("c", "hi")]))
    orc = make_orc(
        [
            Node("a", a, "", ["b"]),
            Node("b", FnRunner(lambda i, c: act()), ""),
            Node("c", FnRunner(lambda i, c: act()), ""),
        ],
        max_attempts=2,
    )
    row = drive(orc, "g", "a")
    assert row["status"] == "dead_lettered"
    assert not [m for m in messages(orc, row["id"]) if m["recipient"] == "c"]
    assert {r["outcome"] for r in records(orc, row["id"])} == {"edge_violation"}


def test_non_finisher_cannot_finish(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(final="done!")), "", can_finish=False)], max_attempts=1)
    row = drive(orc, "g", "a")
    assert row["status"] != "done"
    assert records(orc, row["id"])[0]["outcome"] == "edge_violation"


def test_finisher_can_finish(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(final="ok")), "", can_finish=True)])
    assert drive(orc, "g", "a")["status"] == "ungated"


def test_unknown_edge_rejected_at_load(tmp_path):
    with pytest.raises(ValueError, match="unknown"):
        Orchestrator([Node("a", FnRunner(lambda i, c: act()), "", ["ghost"])], str(tmp_path / "x.db"))


def test_no_agent_may_be_named_human(tmp_path):
    with pytest.raises(ValueError, match="human"):
        Orchestrator([Node("human", FnRunner(lambda i, c: act()), "")], str(tmp_path / "x.db"))
