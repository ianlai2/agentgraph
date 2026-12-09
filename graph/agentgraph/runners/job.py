"""Job runner (design D6): non-LLM work such as training or eval, reported back as a message.

- Runs a declared command through a backend; Phase 1 ships LocalBackend (a local process tree).
- Same process-tree ownership, output cap and environment allowlist as headless runners.
- GPU-hours = wall hours x declared GPUs, enforced while the job runs: the tree is killed when the
  job reaches the run's remaining GPU-hours.
- Orphans: the job's pid and start time are recorded in agentgraph's state directory (beside the
  mailbox, outside every workdir, so no agent can forge one: followup 5.1), one file per run and agent. A retry
  kills a still-live orphan from that record before starting, but only if the live process has the
  recorded start time (and command line, where the OS shows it). Fail closed: if the start time
  can't be read on this OS (macOS and others), or the record has none, nothing is killed; the record
  is dropped and a warning logged.
"""

from __future__ import annotations

import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from agentgraph.core.types import AgentInput, BudgetExceeded, RunContext, RunnerError, RunnerTimeout, RunResult

from .env import child_env, redact
from .procs import DEFAULT_CAP, ProcessTree, ProcResult, pid_alive, run_tree

_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def record_path(ctx: RunContext) -> Path:
    """Where this run and agent's job record lives: the same file across retries, never in a workdir."""
    if not ctx.state_dir:
        raise RunnerError("a job needs agentgraph's state directory for its orphan record; run it under a graph")
    name = f"{_SAFE.sub('_', ctx.run_id)}-{_SAFE.sub('_', ctx.agent)}.json"
    return Path(ctx.state_dir, "jobs", name)


log = logging.getLogger(__name__)


def _cmdline(pid: int) -> list[str] | None:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return None  # not Linux, or gone: the start time alone must identify the process
    return [p.decode(errors="replace") for p in raw.split(b"\0") if p]


def _win_start_time(pid: int) -> int | None:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32")  # pyright: ignore[reportAttributeAccessIssue]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        ok = k32.GetProcessTimes(
            wintypes.HANDLE(h), ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)
        )
        if not ok:
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime  # creation FILETIME
    finally:
        k32.CloseHandle(h)


def _start_time(pid: int) -> int | None:
    """When the process started, as an int comparable only with itself; None if this OS won't say."""
    if sys.platform == "win32":
        return _win_start_time(pid)
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return None  # macOS and other non-Linux: fail closed rather than guess
    try:
        return int(stat.rsplit(")", 1)[1].split()[19])  # field 22, starttime; comm may hold spaces
    except (IndexError, ValueError):
        return None


def _same_process(pid: int, rec: dict) -> bool | None:
    """True if the live pid is the recorded job, False if it is not, None if that can't be told."""
    live, want = _start_time(pid), rec.get("start_time")
    if not isinstance(live, int) or not isinstance(want, int):
        return None
    seen = _cmdline(pid)
    return live == want and (seen is None or seen == rec.get("argv"))


def _kill_tree(pid: int) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, sig)  # the job led its own process group
        except ProcessLookupError:
            break
        time.sleep(0.3)


def kill_orphan(rec_path: Path) -> bool:
    """Kill a job left running by a crashed worker, if its record is still accurate. True if killed.

    Never kills on doubt: an unreadable start time, or an old record without one, leaves the process
    alone with a logged warning, since the pid may now belong to an unrelated process.
    """
    if not rec_path.exists():
        return False
    try:
        rec = json.loads(rec_path.read_text())
        pid = int(rec["pid"])
    except (ValueError, KeyError, TypeError, OSError):
        rec_path.unlink(missing_ok=True)
        return False
    killed = False
    if pid_alive(pid):
        same = _same_process(pid, rec)
        if same is None:
            log.warning("job orphan pid %s in %s: start time unverifiable, not killing it", pid, rec_path)
        elif same:
            _kill_tree(pid)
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
    unprobed = False  # no agent CLI, so no permission flags to probe
    # It runs the operator's configured command, unchanged from before item 2. If that command runs code an
    # agent edited, that is the operator's choice; listed for the user in the containment-followup notes.
    runs_agent_code = False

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
        rec_path = record_path(ctx)
        rec_path.parent.mkdir(parents=True, exist_ok=True)
        if kill_orphan(rec_path):
            pass  # recorded by the caller through the attempt number; the job restarts clean
        t0 = time.monotonic()
        over = {"budget": False}

        def gpu_hours() -> float:
            return self.gpus * (time.monotonic() - t0) / 3600.0

        charged = [0.0]

        def charge() -> bool:  # charge the run's shared pool as the job goes, not once it ends (8.3)
            now = gpu_hours()
            ok = ctx.charge_gpu(now - charged[0])
            charged[0] = now
            return ok

        def stop() -> bool:
            if self.gpus and not charge():
                over["budget"] = True
                return True
            return ctx.cancelled()

        def record(tree: ProcessTree) -> None:
            rec_path.write_text(
                json.dumps(
                    {
                        "pid": tree.pid,
                        "start_time": _start_time(tree.pid),
                        "argv": self.command,
                        "run_id": ctx.run_id,
                        "attempt": ctx.attempt,
                    }
                )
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
            rec_path.unlink(missing_ok=True)
        if self.gpus:
            charge()
        used = charged[0] if self.gpus else 0.0
        meta = {"vendor": self.vendor, "model": None, "gpu_hours": round(used, 6)}
        if over["budget"]:
            raise BudgetExceeded(f"job killed at {used:.3f} GPU-hours: the run's GPU-hours budget is used up")
        if res.cancelled:
            raise RunnerError("job stopped: run cancelled or lease lost")
        if res.timed_out:
            raise RunnerTimeout(f"job exceeded {self.timeout:g}s and was killed with its process tree")
        if res.overflowed:
            raise RunnerError("job wrote more output than allowed and was killed with its process tree")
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
