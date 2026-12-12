"""3.9 Every runner invocation is recorded in a runs database separate from the mailbox."""

import os

from agentgraph.core import Node, RunRecords, RunResult
from agentgraph.core.records import RECORDS_SQL

from .conftest import FnRunner, act, drive, records

COLUMNS = {
    "run_id",
    "agent",
    "attempt",
    "ts",
    "runner",
    "vendor",
    "model",
    "cli_version",
    "session_id",
    "sha",
    "tokens_in",
    "tokens_out",
    "gpu_hours",
    "wall_seconds",
    "outcome",
    "detail",
    "same_vendor_override",
    "gate_result",
    "verdict",
    "correction_class",
    "job_isolation",
}


def test_record_has_the_d5_columns(make_orc):
    meta = {
        "vendor": "anthropic",
        "model": "sonnet",
        "cli_version": "2.1.340",
        "session_id": "S",
        "tokens_in": 10,
        "tokens_out": 5,
        "sha": "abc",
        "job_isolation": "a runner that is not a job claims it",  # gate isolation 3.5: only a job's counts
    }
    r = FnRunner(lambda i, c: RunResult(act(final="ok"), meta), name="claude-cli")
    orc = make_orc([Node("a", r, "", can_finish=True)])
    row = drive(orc, "g", "a")
    (rec,) = records(orc, row["id"])
    assert set(rec) >= COLUMNS
    assert rec["outcome"] == "ok" and rec["runner"] == "claude-cli" and rec["vendor"] == "anthropic"
    assert rec["tokens_in"] == 10 and rec["session_id"] == "S" and rec["wall_seconds"] >= 0
    assert rec["gate_result"] is None and rec["verdict"] is None and rec["correction_class"] is None
    assert rec["job_isolation"] is None


def test_a_records_database_from_before_job_isolation_gains_its_column(tmp_path):
    """Gate isolation 3.5: a runs database written before the column existed still takes a job's record."""
    import sqlite3

    path = str(tmp_path / "runs.db")
    old = sqlite3.connect(path)
    old.executescript(RECORDS_SQL.replace(", job_isolation TEXT", ""))
    assert "job_isolation" not in {r[1] for r in old.execute("PRAGMA table_info(run_records)")}
    old.close()
    rr = RunRecords(path)
    try:
        rr.append(run_id="r", agent="a", attempt=1, runner="job:local", outcome="ok", wall_seconds=0.0,
                  meta={"job_isolation": "job not isolated"})  # fmt: skip
        got = rr.db.execute("SELECT job_isolation FROM run_records").fetchone()["job_isolation"]
    finally:
        rr.close()
    assert got == "job not isolated"


def test_invalid_output_is_classified_and_retried(make_orc):
    outs = iter(["not an action", act(final="ok")])
    orc = make_orc([Node("a", FnRunner(lambda i, c: next(outs)), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert row["status"] == "ungated"
    assert [r["outcome"] for r in records(orc, row["id"])] == ["invalid_action", "ok"]


def test_records_outlive_the_mailbox(make_orc, tmp_path):
    orc = make_orc([Node("a", FnRunner(lambda i, c: act(final="ok")), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert orc.records.path != orc.store.path
    orc.store.close()
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(orc.store.path + suffix):
            os.remove(orc.store.path + suffix)
    again = RunRecords(orc.records.path)
    try:
        n = again.db.execute("SELECT COUNT(*) c FROM run_records WHERE run_id=?", (row["id"],)).fetchone()["c"]
    finally:
        again.close()
    assert n == 1


def test_a_call_in_flight_at_shutdown_is_still_recorded(make_orc):
    """The run ends (a fan-out sibling finished it) while `slow` is mid-call; stopping the workers
    must still leave one record per call. It used to drop the record: the worker task was cancelled
    before `records.append`."""
    import threading

    started = threading.Event()

    def slow(inp, ctx):
        started.set()
        ctx.cancel.wait(10)  # a runner that honours cancel, like the CLI runners
        return act(final="too late")

    def lead(inp, ctx):
        if not any(m["from"] == "lead" for m in inp.inbox) and inp.inbox[0]["from"] == "user":
            return act(send=[("slow", "work"), ("lead", "self")])
        started.wait(10)
        return act(final="finished without slow")

    orc = make_orc(
        [Node("lead", FnRunner(lead), "L", ["slow", "lead"], can_finish=True), Node("slow", FnRunner(slow), "S", [])]
    )
    row = drive(orc, "g", "lead", timeout=10)
    assert row["status"] == "ungated"
    recs = records(orc, row["id"])
    assert len(recs) == row["calls"] == 3
    assert sorted(r["outcome"] for r in recs if r["agent"] == "slow") == ["cancelled"]


def test_a_stop_during_call_cleanup_still_records_the_call(tmp_path):
    """Second window (C26, seen on Windows CI): the runner has returned, and the workers are stopped
    while the worker waits for its heartbeat to wind down. The record must still be written."""
    import asyncio
    import time

    from agentgraph.core import Orchestrator

    from .conftest import fast_limits

    class SlowCleanup(Orchestrator):
        async def _heartbeat(self, run_id, fence, ctx, why, until):
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                cleanup.set()
                await asyncio.sleep(0.5)  # the worker is now awaiting this, inside its `finally`
                raise

    async def go():
        global cleanup
        cleanup = asyncio.Event()

        def work(inp, ctx):
            time.sleep(0.2)  # long enough for the heartbeat task to start
            return act(final="ok")

        orc = SlowCleanup([Node("a", FnRunner(work), "", can_finish=True)], str(tmp_path / "m.db"), fast_limits())
        orc.start()
        run_id = orc.start_run("g", "a")
        await asyncio.wait_for(cleanup.wait(), 10)
        await orc.stop()
        row = dict(orc.store.db.execute("SELECT calls, status, result FROM runs WHERE id=?", (run_id,)).fetchone())
        n = len(records(orc, run_id))
        orc.close()
        return row, n

    row, n = asyncio.run(go())
    assert row["calls"] == n == 1
    assert (row["status"], row["result"]) == (
        "ungated",
        "[inconclusive: no verifier in the graph] ok",
    )  # the applied action's final is not lost


def test_a_runners_exception_text_is_redacted_before_it_is_stored(make_orc):
    """Runner hardening 4.1: a runner's exception text went into the run record, the message's error and the event
    log as it was. A CLI that echoes a token in its error (or an agent that prints one) leaked it there."""
    from agentgraph.core import RunnerError

    key = "sk-" + "a1B2c3D4e5F6g7H8i9J0"

    def leaks(inp, ctx):
        raise RunnerError(f"request failed with key {key}")

    def crashes(inp, ctx):
        raise ValueError(f"unexpected: {key}")

    for fn in (leaks, crashes):
        orc = make_orc([Node("a", FnRunner(fn), "", can_finish=True)], max_attempts=1)
        row = drive(orc, "g", "a", timeout=10)
        stored = [r["detail"] for r in records(orc, row["id"])]
        stored += [r["error"] or "" for r in orc.store.db.execute("SELECT error FROM messages")]
        stored += [r["detail"] or "" for r in orc.store.db.execute("SELECT detail FROM events")]
        assert any("[redacted]" in s for s in stored), stored
        assert not any(key in s for s in stored), stored


def test_close_releases_both_databases(tmp_path):
    """Runner hardening 6.1: callers closed the mailbox and the run records one by one, and a caller
    that forgot the records kept runs.db open (on Windows, undeletable). close() does both."""
    import sqlite3

    import pytest

    from agentgraph.core import Orchestrator

    orc = Orchestrator([Node("a", FnRunner(lambda i, c: RunResult(act(), {})), "")], str(tmp_path / "ag.db"))
    orc.close()
    for db in (orc.store.db, orc.records.db):
        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")
