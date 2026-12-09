"""3.4 Runs stop at their budgets: hops, calls, tokens and GPU-hours."""

import threading
import time

from agentgraph.core import Node, RunResult

from .conftest import FnRunner, act, drive, messages, records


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


def test_an_action_that_would_pass_the_hop_limit_is_not_applied(make_orc):
    """Runner hardening 5.2: the hop limit was checked after the action was applied, so the message past
    it was stored. Now the check runs inside the apply transaction and none of the action lands."""
    orc = make_orc(graph(), max_hops=3)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "hop limit (3)" in row["result"]
    assert row["hops"] == 3 and len(messages(orc, row["id"])) == 3
    assert records(orc, row["id"])[-1]["outcome"] == "hop_limit"


def test_one_action_may_send_and_write_only_so_much(make_orc):
    """Runner hardening 5.1: one call could send or write without bound, so the hop limit was the only
    brake and it applied after the fact. Each action now has its own cap."""
    many_sends = FnRunner(lambda inp, ctx: RunResult(act(send=[("b", str(i)) for i in range(3)]), {"vendor": "t"}))
    many_arts = FnRunner(lambda inp, ctx: RunResult(act(artifacts={f"k{i}": "x" for i in range(3)}), {"vendor": "t"}))
    for runner in (many_sends, many_arts):
        orc = make_orc(
            [Node("a", runner, "", ["b"]), Node("b", FnRunner(lambda i, c: RunResult(act(), {})), "")],
            max_sends_per_action=2,
            max_artifacts_per_action=2,
            max_attempts=1,
        )
        row = drive(orc, "g", "a")
        rec = records(orc, row["id"])[0]
        assert rec["outcome"] == "invalid_action" and "at most 2" in rec["detail"]
        assert len(messages(orc, row["id"])) == 1  # only the start message


def test_parallel_calls_share_the_runs_gpu_hours(make_orc):
    """Runner hardening 5.3: each call was told the remainder when it started, so two jobs running at
    once could each spend all of it. They now charge one pool per run as they go."""
    both = threading.Barrier(2, timeout=5)
    spent: dict[str, float] = {}

    def job(inp, ctx):
        both.wait()  # both calls start before either spends
        while ctx.charge_gpu(0.05):
            time.sleep(0.002)
        spent[inp.agent] = ctx.gpu_charged
        return RunResult(act(), {"vendor": "test", "gpu_hours": ctx.gpu_charged})

    fan = FnRunner(lambda inp, ctx: RunResult(act(send=[("a", "go"), ("b", "go")]), {"vendor": "test"}))
    orc = make_orc(
        [Node("s", fan, "", ["a", "b"]), Node("a", FnRunner(job), ""), Node("b", FnRunner(job), "")],
        max_gpu_hours=1.0,
    )
    row = drive(orc, "g", "s")
    assert set(spent) == {"a", "b"}
    assert sum(spent.values()) <= 1.0 + 2 * 0.05 + 1e-9  # one charge past the end each, not 2.0 in all
    assert row["status"] == "failed" and "GPU-hours budget" in row["result"]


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
