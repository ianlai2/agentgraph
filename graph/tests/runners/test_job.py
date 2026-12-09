"""4.9 Job runner: metrics on success, retry on failure, live GPU-hour budget, orphan kill on reclaim."""

import json
import logging
import subprocess
import sys
import time
from typing import Any

import pytest

from agentgraph.core import BudgetExceeded, Node, RunContext, RunnerError
from agentgraph.runners import job as job_mod
from agentgraph.runners.job import JobRunner, kill_orphan, record_path
from agentgraph.runners.procs import pid_alive
from agentgraph.runners.scripted import ScriptedRunner
from tests.core.conftest import drive, records

from .conftest import inp

PY = sys.executable


def workdir(tmp_path):
    """The job's working directory, apart from the mailbox: an agent may not share a directory with it (7.2)."""
    w = tmp_path / "work"
    w.mkdir(exist_ok=True)
    return w


def test_successful_job_reports_metrics(tmp_path, make_orc):
    job = JobRunner([PY, "-c", "import json; json.dump({'acc': 0.91}, open('metrics.json', 'w'))"], "analyst", gpus=1)
    seen = []
    analyst = ScriptedRunner(lambda i: seen.append(i.inbox) or {"final": "ok"}, latency=(0, 0))
    orc = make_orc(
        [
            Node("trainer", job, "", ["analyst"], workdir=str(workdir(tmp_path))),
            Node("analyst", analyst, "", can_finish=True),
        ]
    )
    row = drive(orc, "train", "trainer", timeout=30)
    assert row["status"] == "done"
    report = json.loads(seen[0][0]["content"])
    assert report["exit_code"] == 0 and report["metrics"] == {"acc": 0.91}
    rec = records(orc, row["id"])[0]
    assert rec["runner"] == "job:local" and rec["wall_seconds"] > 0 and rec["gpu_hours"] > 0


def test_failed_job_raises_with_exit_code_and_is_retried(tmp_path, make_orc):
    job = JobRunner([PY, "-c", "import sys; sys.stderr.write('CUDA out of memory'); sys.exit(1)"], "analyst")
    with pytest.raises(RunnerError) as e:
        job.run(inp(), RunContext("r", "trainer", workdir=str(tmp_path), state_dir=str(tmp_path / "state")))
    assert "exited 1" in str(e.value) and "CUDA out of memory" in str(e.value)
    orc = make_orc(
        [
            Node("trainer", job, "", ["analyst"], workdir=str(workdir(tmp_path))),
            Node("analyst", ScriptedRunner(lambda i: {}), ""),
        ],
        max_attempts=2,
    )
    row = drive(orc, "train", "trainer", timeout=30)
    assert [r["outcome"] for r in records(orc, row["id"])] == ["runner_error", "runner_error"]


def test_gpu_budget_reached_mid_job_kills_it(tmp_path):
    # 3600 GPUs declared: each wall second is one GPU-hour, so 0.5 GPU-hours left lasts 0.5 s.
    job = JobRunner([PY, "-c", "import time; time.sleep(30)"], "analyst", gpus=3600, poll=0.05)
    t0 = time.monotonic()
    with pytest.raises(BudgetExceeded):
        job.run(
            inp(),
            RunContext(
                "r", "trainer", workdir=str(tmp_path), state_dir=str(tmp_path / "state"), gpu_hours_remaining=0.5
            ),
        )
    assert time.monotonic() - t0 < 10


def test_gpu_budget_exceeded_outcome_is_recorded(tmp_path, make_orc):
    job = JobRunner([PY, "-c", "import time; time.sleep(30)"], "analyst", gpus=3600, poll=0.05)
    orc = make_orc(
        [
            Node("trainer", job, "", ["analyst"], workdir=str(workdir(tmp_path))),
            Node("analyst", ScriptedRunner(lambda i: {}), ""),
        ],
        max_gpu_hours=0.5,
        max_attempts=1,
    )
    row = drive(orc, "train", "trainer", timeout=30)
    assert records(orc, row["id"])[0]["outcome"] == "budget_exceeded"


ORPHAN_ARGV = [PY, "-c", "import time; time.sleep(60)"]


def _spawn_orphan() -> subprocess.Popen:
    """A job whose worker died: it leads its own process group, as LocalBackend's jobs do."""
    kw: dict[str, Any] = {"start_new_session": True} if sys.platform != "win32" else {}
    return subprocess.Popen(ORPHAN_ARGV, **kw)


def rec(tmp_path):
    """The record a job for run `r`, agent `trainer` keeps in the state directory (followup 5.1)."""
    return record_path(RunContext("r", "trainer", state_dir=str(tmp_path / "state")))


def _write_record(tmp_path, pid: int, **extra: Any) -> None:
    record = {"pid": pid, "argv": ORPHAN_ARGV, "run_id": "r", "attempt": 1, **extra}
    rec(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    rec(tmp_path).write_text(json.dumps(record))


def _reap(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait()


# Linux and Windows read a process's start time; elsewhere (macOS) orphans are never killed.
needs_start_time = pytest.mark.skipif(
    sys.platform not in ("linux", "win32"), reason="no process start time on this platform: orphans are never killed"
)


@needs_start_time
def test_orphan_is_killed_before_the_retry_starts(tmp_path):
    orphan = _spawn_orphan()
    _write_record(tmp_path, orphan.pid, start_time=job_mod._start_time(orphan.pid))
    check = (
        "import json; from agentgraph.runners.procs import pid_alive; "
        f"json.dump({{'orphan_alive': pid_alive({orphan.pid})}}, open('metrics.json', 'w'))"
    )
    job = JobRunner([PY, "-c", check], "analyst")
    try:
        res = job.run(
            inp(),
            RunContext("r", "trainer", attempt=2, workdir=str(tmp_path), state_dir=str(tmp_path / "state"), env=None),
        )
        report = json.loads(res.action["send"][0]["content"])
        assert report["metrics"] == {"orphan_alive": False}
        assert not pid_alive(orphan.pid) and not rec(tmp_path).exists()
    finally:
        _reap(orphan)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups; see the Windows test below")
def test_orphan_with_another_start_time_is_not_killed(tmp_path):
    """The pid is alive and runs the recorded argv, but it started at another time: a reused pid."""
    orphan = _spawn_orphan()
    _write_record(tmp_path, orphan.pid, start_time=-1)  # no real process starts at -1
    try:
        assert kill_orphan(rec(tmp_path)) is False
        time.sleep(0.5)
        assert pid_alive(orphan.pid) and orphan.poll() is None
        assert not rec(tmp_path).exists()
    finally:
        _reap(orphan)


@pytest.mark.parametrize(
    ("record_start", "reader"),
    [
        ("absent", "real"),  # a record written before start times were recorded
        (12345, "none"),  # this platform can't read a start time
        (None, "none"),  # neither side has one: None == None must not count as a match
    ],
)
def test_unverifiable_orphan_is_left_alone(tmp_path, monkeypatch, caplog, record_start, reader):
    """Fail closed: if the pid can't be shown to be the recorded job, nothing is killed."""
    orphan = _spawn_orphan()
    extra = {} if record_start == "absent" else {"start_time": record_start}
    _write_record(tmp_path, orphan.pid, **extra)
    monkeypatch.setattr(job_mod, "_cmdline", lambda pid: None)  # as off Linux: no command line either
    if reader == "none":
        monkeypatch.setattr(job_mod, "_start_time", lambda pid: None, raising=False)
    try:
        with caplog.at_level(logging.WARNING, logger="agentgraph.runners.job"):
            killed = kill_orphan(rec(tmp_path))
        time.sleep(0.5)
        assert pid_alive(orphan.pid) and orphan.poll() is None
        assert killed is False and not rec(tmp_path).exists()
        assert "not killing" in caplog.text
    finally:
        _reap(orphan)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows reader: OpenProcess + GetProcessTimes")
def test_windows_orphan_needs_its_creation_time(tmp_path):
    orphan = _spawn_orphan()
    try:
        real = job_mod._start_time(orphan.pid)
        assert isinstance(real, int) and real > 0
        _write_record(tmp_path, orphan.pid, start_time=real + 1)  # tampered
        assert kill_orphan(rec(tmp_path)) is False
        assert pid_alive(orphan.pid) and orphan.poll() is None
        _write_record(tmp_path, orphan.pid, start_time=real)  # accurate
        assert kill_orphan(rec(tmp_path)) is True
        orphan.wait(timeout=10)
        assert not pid_alive(orphan.pid)
    finally:
        _reap(orphan)


def test_the_orphan_record_is_kept_out_of_the_jobs_working_directory(tmp_path):
    """Steering's re-review, risk 10: the record sat in the workdir, where an agent sharing it could forge
    one aimed at another process. It now lives in agentgraph's state directory, beside the mailbox,
    which the graph keeps outside every workdir (7.2). A job with nowhere safe to put it is refused."""
    work = workdir(tmp_path)
    look = "import json, os; json.dump(sorted(os.listdir('.')), open('seen.json', 'w'))"
    ctx = RunContext("r", "trainer", workdir=str(work), state_dir=str(tmp_path / "state"))
    JobRunner([PY, "-c", look], "analyst").run(inp(), ctx)
    assert json.loads((work / "seen.json").read_text()) == []  # nothing of agentgraph's in the workdir
    with pytest.raises(RunnerError, match="state directory"):
        JobRunner([PY, "-c", "pass"], "analyst").run(inp(), RunContext("r", "trainer", workdir=str(work)))
