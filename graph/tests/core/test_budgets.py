"""3.4 Runs stop at their budgets: hops, calls, tokens and GPU-hours."""

from agentgraph.core import Node, RunResult

from .conftest import FnRunner, act, drive


def ping_pong(**meta):
    def fn(inp, ctx):
        other = "b" if inp.agent == "a" else "a"
        return RunResult(act(send=[(other, "again")]), {"vendor": "test", **meta})

    return fn


def graph(**meta):
    return [Node("a", FnRunner(ping_pong(**meta)), "", ["b"]), Node("b", FnRunner(ping_pong(**meta)), "", ["a"])]


def test_call_budget(make_orc):
    orc = make_orc(graph(), max_calls=2)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "call budget" in row["result"]
    assert row["calls"] == 2
    live = orc.store.db.execute(
        "SELECT COUNT(*) c FROM messages WHERE run_id=? AND status IN ('queued','leased')", (row["id"],)
    ).fetchone()["c"]
    assert live == 0


def test_hop_budget(make_orc):
    orc = make_orc(graph(), max_hops=3)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "hop" in row["result"]


def test_token_budget(make_orc):
    orc = make_orc(graph(tokens_in=500, tokens_out=100), max_tokens=1000)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "token budget" in row["result"]
    assert row["calls"] == 2


def test_gpu_hours_budget(make_orc):
    orc = make_orc(graph(gpu_hours=0.6), max_gpu_hours=1.0)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "GPU-hours budget" in row["result"]
    assert row["calls"] == 2


def test_runner_sees_remaining_gpu_hours(make_orc):
    seen = []

    def fn(inp, ctx):
        seen.append(ctx.gpu_hours_remaining)
        other = "b" if inp.agent == "a" else "a"
        return RunResult(act(send=[(other, "x")]), {"vendor": "test", "gpu_hours": 0.25})

    orc = make_orc(
        [Node("a", FnRunner(fn), "", ["b"]), Node("b", FnRunner(fn), "", ["a"])], max_gpu_hours=1.0, max_calls=3
    )
    drive(orc, "g", "a")
    assert seen == [1.0, 0.75, 0.5]


def test_retries_stop_at_the_token_budget(make_orc):
    """Review risk 10: the budget was checked only after a successful call, so a node whose calls kept
    failing kept spending until its attempts ran out. Now every call is checked before it is made."""
    runner = FnRunner(lambda inp, ctx: RunResult({"send": "not a list"}, {"vendor": "test", "tokens_in": 600}))
    orc = make_orc([Node("a", runner, "")], max_tokens=1000, max_attempts=10)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "token budget" in row["result"]
    assert len(runner.calls) == 2  # the third call would start over budget
