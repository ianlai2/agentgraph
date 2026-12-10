"""Job runner (design D6): non-LLM work such as training or eval, reported back as a message.

- Runs a declared command through a backend; Phase 1 ships LocalBackend (a local process tree).
- Same process-tree ownership, output cap and environment allowlist as headless runners.
- GPU-hours = wall hours x declared GPUs, enforced while the job runs: the tree is killed when the
  job reaches the run's remaining GPU-hours.
- Orphans: the job's pid is recorded in `<workdir>/.agentgraph-job.json`. A retry kills a still-live
  orphan from that record (if its command line matches, where the OS lets us check) before starting.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from agentgraph.core.types import AgentInput, BudgetExceeded, RunContext, RunnerError, RunnerTimeout, RunResult

from .env import child_env, redact
from .procs import DEFAULT_CAP, ProcessTree, ProcResult, pid_alive, run_tree

PIDFILE = ".agentgraph-job.json"


def _cmdline(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None  # not Linux, or gone: can't verify, fall back to the pid alone
    return [p.decode(errors="replace") for p in raw.split(b"\0") if p]


def kill_orphan(workdir: str) -> bool:
    """Kill a job left running by a crashed worker, if its record is still accurate. True if killed."""
    rec_path = Path(workdir, PIDFILE)
    if not rec_path.exists():
        return False
    try:
        rec = json.loads(rec_path.read_text())
        pid = int(rec["pid"])
    except (ValueError, KeyError, OSError):
        rec_path.unlink(missing_ok=True)
        return False
    killed = False
    if pid_alive(pid):
        seen = _cmdline(pid)
        if seen is None or seen == rec.get("argv"):
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
            else:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(pid, sig)  # the job led its own process group
                    except ProcessLookupError:
                        break
                    time.sleep(0.3)
            killed = True
    rec_path.unlink(missing_ok=True)
    return killed


class LocalBackend:
    name = "local"

    def run(
        self,
        argv: list[str],
        *,
        cwd: str,
        env: dict[str, str],
        timeout: float,
        cancelled: Callable[[], bool],
        cap: int,
        on_start: Callable[[ProcessTree], None],
    ) -> ProcResult:
        return run_tree(argv, cwd=cwd, env=env, timeout=timeout, cancelled=cancelled, cap=cap, on_start=on_start)


class JobRunner:
    vendor = "local"

    def __init__(
        self,
        command: list[str],
        next_agent: str,
        *,
        gpus: float = 0.0,
        timeout: float = 24 * 3600.0,
        backend: LocalBackend | None = None,
        metrics_file: str = "metrics.json",
        cap: int = DEFAULT_CAP,
        poll: float = 0.2,
    ):
        self.command, self.next_agent, self.gpus = list(command), next_agent, gpus
        self.timeout, self.metrics_file, self.cap, self.poll = timeout, metrics_file, cap, poll
        self.backend = backend or LocalBackend()
        self.name = f"job:{self.backend.name}"

    def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
        if not ctx.workdir:
            raise RunnerError("a job needs a working directory (set Node.workdir)")
        if kill_orphan(ctx.workdir):
            pass  # recorded by the caller through the attempt number; the job restarts clean
        t0 = time.monotonic()
        over = {"budget": False}

        def gpu_hours() -> float:
            return self.gpus * (time.monotonic() - t0) / 3600.0

        def stop() -> bool:
            if ctx.gpu_hours_remaining is not None and self.gpus and gpu_hours() >= ctx.gpu_hours_remaining:
                over["budget"] = True
                return True
            return ctx.cancelled()

        def record(tree: ProcessTree) -> None:
            Path(ctx.workdir or ".", PIDFILE).write_text(
                json.dumps({"pid": tree.pid, "argv": self.command, "run_id": ctx.run_id, "attempt": ctx.attempt})
            )

        try:
            res = self.backend.run(
                self.command,
                cwd=ctx.workdir,
                env=ctx.env if ctx.env is not None else child_env(),
                timeout=self.timeout,
                cancelled=stop,
                cap=self.cap,
                on_start=record,
            )
        finally:
            Path(ctx.workdir, PIDFILE).unlink(missing_ok=True)
        used = gpu_hours()
        meta = {"vendor": self.vendor, "model": None, "gpu_hours": round(used, 6)}
        if over["budget"]:
            raise BudgetExceeded(f"job killed at {used:.3f} GPU-hours: the run's GPU-hours budget is used up")
        if res.cancelled:
            raise RunnerError("job stopped: run cancelled or lease lost")
        if res.timed_out:
            raise RunnerTimeout(f"job exceeded {self.timeout:g}s and was killed with its process tree")
        if res.returncode != 0:
            tail = res.stderr[-2000:]
            raise RunnerError(f"job exited {res.returncode}: {redact(tail)}")
        metrics = None
        mpath = Path(ctx.workdir, self.metrics_file)
        if mpath.exists():
            try:
                metrics = json.loads(mpath.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                metrics = {"unparseable": mpath.read_text(encoding="utf-8", errors="replace")[:500]}
        report = {
            "exit_code": 0,
            "metrics": metrics,
            "wall_seconds": round(res.wall_seconds, 3),
            "gpu_hours": round(used, 6),
        }
        action = {
            "notes": f"job {' '.join(self.command)[:80]} finished",
            "send": [{"to": self.next_agent, "content": json.dumps(report)}],
            "artifacts": [],
            "final": "",
        }
        return RunResult(action, meta)
