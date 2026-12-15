"""3.4 Runs stop at their budgets: hops, calls, tokens and GPU-hours."""

import sqlite3
import threading
import time

import pytest

from agentgraph.core import Control, Node, RunResult
from agentgraph.core.decide import claim_call
from agentgraph.core.types import BudgetExceeded, RunnerError

from .conftest import FnRunner, StepClock, act, drive, messages, records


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


def test_orchestrators_sharing_a_mailbox_never_both_start_the_last_call(make_orc):
    """P-bud-2 (Budget.tla, seeded bug "twostep"): the call budget was read, then counted, in two
    statements, so two orchestrators on one mailbox that both read before either counted both started the
    last call. The test and the count are one statement now: of two connections that both see one call
    left, exactly one starts it."""
    orc = make_orc(graph(), max_calls=2, clock=StepClock())
    rid = Control(orc.store).start_run("g", "a")
    orc.store.db.execute("UPDATE runs SET calls=1 WHERE id=?", (rid,))
    one = sqlite3.connect(orc.store.path, isolation_level=None)
    two = sqlite3.connect(orc.store.path, isolation_level=None)
    try:
        started = [claim_call(c, rid, 2, None, None) for c in (one, two)]
        calls = one.execute("SELECT calls FROM runs WHERE id=?", (rid,)).fetchone()[0]
    finally:
        one.close()
        two.close()
    assert (started, calls) == ([True, False], 2)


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
    both = threading.Barrier(2, timeout=10)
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
    # Three attempts are enough to tell (the third would start over budget) and keep a mutant's retries, whose
    # backoff is real time, from running out ten attempts before it is caught (audit, 1).
    orc = make_orc([Node("a", runner, "")], max_tokens=1000, max_attempts=3)
    row = drive(orc, "g", "a")
    assert row["status"] == "failed" and "token budget" in row["result"]
    assert len(runner.calls) == 2  # the third call would start over budget


def _gpu_used(orc, run_id) -> float:
    return orc.store.db.execute("SELECT gpu_hours FROM runs WHERE id=?", (run_id,)).fetchone()["gpu_hours"]


@pytest.mark.parametrize("limit", [None, 10.0])
def test_a_failed_calls_gpu_hours_are_kept(make_orc, limit):
    """Item E: a call that charged GPU-hours and then failed left them out of the run's total, so every
    retry was free. What a call charges is the run's as soon as it is charged, however the call ends.
    Cannot observe: GPU use a runner never charges (a job charges as it polls; a plain runner only reports)."""

    def burn(inp, ctx):
        ctx.charge_gpu(0.4)
        raise RunnerError("the job died after using its GPUs")

    orc = make_orc([Node("a", FnRunner(burn), "")], max_gpu_hours=limit, max_attempts=2)
    row = drive(orc, "g", "a")
    assert row["calls"] == 2
    assert abs(_gpu_used(orc, row["id"]) - 0.8) < 1e-9, "both failed attempts' GPU-hours belong to the run"


def test_a_call_killed_by_the_gpu_budget_is_not_retried(make_orc):
    """Item E: a job the GPU budget killed was retried like a crash, and each retry spent more. A budget
    kill ends the run failed on the budget, after one call."""

    def over(inp, ctx):  # charges nothing the orchestrator can see: its own count says the budget is gone
        raise BudgetExceeded("job killed at 0.500 GPU-hours: the run's GPU-hours budget is used up")

    orc = make_orc([Node("a", FnRunner(over), "")], max_gpu_hours=0.5, max_attempts=3)
    row = drive(orc, "g", "a")
    assert row["calls"] == 1, "a budget kill is never retried"
    assert row["status"] == "failed" and "GPU-hours budget" in row["result"]


def test_orchestrators_sharing_a_mailbox_share_the_runs_gpu_hours(make_orc):
    """Item E: each orchestrator kept its own pool of the run's GPU-hours, read once from the database, so
    two processes on one mailbox could each spend all of it. The pool is the database's.
    Cannot observe: two real processes; the second orchestrator here has its own pool and connection, as a
    second process would, but shares the event loop."""
    both = threading.Barrier(2)  # each orchestrator serves one of the two: both calls start, then spend
    spent: dict[str, float] = {}

    def job(inp, ctx):
        both.wait()
        while ctx.charge_gpu(0.05) and ctx.gpu_charged < 3.0:  # bounded: a pool that never runs out ends too
            pass
        spent[inp.agent] = ctx.gpu_charged
        return RunResult(act(), {"vendor": "test", "gpu_hours": ctx.gpu_charged})

    fan = FnRunner(lambda inp, ctx: RunResult(act(send=[("a", "go"), ("b", "go")]), {"vendor": "test"}))

    def nodes(serve: set[str]) -> list[Node]:
        return [
            Node("s", fan, "", ["a", "b"], concurrency=int("s" in serve)),
            Node("a", FnRunner(job), "", concurrency=int("a" in serve)),
            Node("b", FnRunner(job), "", concurrency=int("b" in serve)),
        ]

    first = make_orc(nodes({"s", "a"}), max_gpu_hours=1.0)
    second = make_orc(nodes({"b"}), max_gpu_hours=1.0)

    async def serve_b_too(orc, run_id):  # asyncio.run cancels its workers when the run has ended
        second.start()

    row = drive(first, "g", "s", during=serve_b_too)
    assert set(spent) == {"a", "b"}
    assert sum(spent.values()) <= 1.0 + 2 * 0.05 + 1e-9, f"spent {sum(spent.values()):.2f} of a 1.0 budget"
    assert row["status"] == "failed" and "GPU-hours budget" in row["result"]


def test_a_charge_no_write_recorded_is_written_when_the_call_ends(make_orc, monkeypatch):
    """Codex round 6, row 4: a charge whose write failed (the mailbox busy) waited in the call's pool for the
    next charge, and a call that charged nothing after it took the charge away with it. What the pool could
    not write goes in with the call's own accounting when it ends."""
    from agentgraph.core import orchestrator
    from agentgraph.core.types import GpuPool

    def busy(self, run_id):
        def add(hours):
            raise RuntimeError("database is locked")

        return GpuPool(self.limits.max_gpu_hours, 0.0, add)

    monkeypatch.setattr(orchestrator.Orchestrator, "_gpu_pool", busy)

    def trains(inp, ctx):
        ctx.charge_gpu(2.0)
        return RunResult(act(final="trained"), {"gpu_hours": 2.0})

    orc = make_orc([Node("a", FnRunner(trains), "", can_finish=True)], max_gpu_hours=10.0)
    row = drive(orc, "g", "a")
    assert row["gpu_hours"] == pytest.approx(2.0)
