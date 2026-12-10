"""4.9 Job runner: metrics on success, retry on failure, live GPU-hour budget, orphan kill on reclaim."""

import json
import subprocess
import sys
import time
from typing import Any

import pytest

from agentgraph.core import BudgetExceeded, Node, RunContext, RunnerError
from agentgraph.runners.job import PIDFILE, JobRunner
from agentgraph.runners.procs import pid_alive
from agentgraph.runners.scripted import ScriptedRunner
from tests.core.conftest import drive, records

from .conftest import inp

PY = sys.executable


def test_successful_job_reports_metrics(tmp_path, make_orc):
    job = JobRunner([PY, "-c", "import json; json.dump({'acc': 0.91}, open('metrics.json', 'w'))"], "analyst", gpus=1)
    seen = []
    analyst = ScriptedRunner(lambda i: seen.append(i.inbox) or {"final": "ok"}, latency=(0, 0))
    orc = make_orc(
        [Node("trainer", job, "", ["analyst"], workdir=str(tmp_path)), Node("analyst", analyst, "", can_finish=True)]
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
        job.run(inp(), RunContext("r", "trainer", workdir=str(tmp_path)))
    assert "exited 1" in str(e.value) and "CUDA out of memory" in str(e.value)
    orc = make_orc(
        [
            Node("trainer", job, "", ["analyst"], workdir=str(tmp_path)),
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
        job.run(inp(), RunContext("r", "trainer", workdir=str(tmp_path), gpu_hours_remaining=0.5))
    assert time.monotonic() - t0 < 10


def test_gpu_budget_exceeded_outcome_is_recorded(tmp_path, make_orc):
    job = JobRunner([PY, "-c", "import time; time.sleep(30)"], "analyst", gpus=3600, poll=0.05)
    orc = make_orc(
        [
            Node("trainer", job, "", ["analyst"], workdir=str(tmp_path)),
            Node("analyst", ScriptedRunner(lambda i: {}), ""),
        ],
        max_gpu_hours=0.5,
        max_attempts=1,
    )
    row = drive(orc, "train", "trainer", timeout=30)
    assert records(orc, row["id"])[0]["outcome"] == "budget_exceeded"


def test_orphan_is_killed_before_the_retry_starts(tmp_path):
    argv = [PY, "-c", "import time; time.sleep(60)"]
    kw: dict[str, Any] = {"start_new_session": True} if sys.platform != "win32" else {}
    orphan = subprocess.Popen(argv, **kw)  # a job whose worker died
    (tmp_path / PIDFILE).write_text(json.dumps({"pid": orphan.pid, "argv": argv, "run_id": "r", "attempt": 1}))
    check = (
        "import json; from agentgraph.runners.procs import pid_alive; "
        f"json.dump({{'orphan_alive': pid_alive({orphan.pid})}}, open('metrics.json', 'w'))"
    )
    job = JobRunner([PY, "-c", check], "analyst")
    try:
        res = job.run(inp(), RunContext("r", "trainer", attempt=2, workdir=str(tmp_path), env=None))
        report = json.loads(res.action["send"][0]["content"])
        assert report["metrics"] == {"orphan_alive": False}
        assert not pid_alive(orphan.pid) and not (tmp_path / PIDFILE).exists()
    finally:
        if orphan.poll() is None:
            orphan.kill()
        orphan.wait()
