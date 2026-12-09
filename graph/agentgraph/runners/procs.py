"""Run a child process as a tree the runner owns (design D10).

- POSIX: the child starts a new session, so it leads its own process group; killing the group
  kills every descendant that stayed in it, and nothing else.
- Windows: the child is put in a job object created with KILL_ON_JOB_CLOSE; terminating the job
  kills the tree. `taskkill /T /F` is the fallback if the job could not be created.
- stdin comes from a file (never a pipe that could fill up); stdout and stderr go to temp files and
  are read back capped (head and tail kept) and decoded as UTF-8 with replacement.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import IO, Any

DEFAULT_CAP = 1024 * 1024  # bytes kept per stream


@dataclass
class ProcResult:
    returncode: int | None
    stdout: str
    stderr: str
    wall_seconds: float
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False


def read_capped(f: IO[bytes], cap: int = DEFAULT_CAP) -> tuple[str, bool]:
    """Read a whole temp file, keeping at most `cap` bytes: the first and last halves."""
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(0)
    if size <= cap:
        return f.read().decode("utf-8", errors="replace"), False
    half = cap // 2
    head = f.read(half)
    f.seek(size - half)
    tail = f.read(half)
    marker = f"\n...[{size - 2 * half} bytes truncated]...\n".encode()
    return (head + marker + tail).decode("utf-8", errors="replace"), True


class _WinJob:
    """Minimal Windows job object via ctypes: kill-on-close, assign, terminate."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # pyright: ignore[reportAttributeAccessIssue]
        self.handle = self.k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error()  # pyright: ignore[reportAttributeAccessIssue], "CreateJobObjectW failed")

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("R", "W", "O", "RB", "WB", "OB")]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = self.k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            raise OSError(ctypes.get_last_error()  # pyright: ignore[reportAttributeAccessIssue], "SetInformationJobObject failed")

    def assign(self, proc: subprocess.Popen) -> None:
        if not self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)):  # type: ignore[attr-defined]
            raise OSError("AssignProcessToJobObject failed")

    def terminate(self) -> None:
        self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        self.k32.CloseHandle(self.handle)


class ProcessTree:
    """A started child and everything it spawns. `kill()` ends the whole tree and nothing else."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | None,
        env: dict[str, str] | None,
        stdin: IO[bytes] | int | None,
        stdout: IO[bytes],
        stderr: IO[bytes],
    ) -> None:
        kwargs: dict[str, Any] = {}
        self.job: _WinJob | None = None
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            try:
                self.job = _WinJob()
            except OSError:
                self.job = None  # fall back to taskkill /T
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(list(argv), cwd=cwd, env=env, stdin=stdin, stdout=stdout, stderr=stderr, **kwargs)
        self.pid = self.proc.pid
        if self.job is not None:
            try:
                self.job.assign(self.proc)
            except OSError:
                self.job.close()
                self.job = None

    def kill(self, grace: float = 2.0) -> None:
        if sys.platform == "win32":
            if self.job is not None:
                self.job.terminate()
            else:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.pid)], capture_output=True)
        else:
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline and self.proc.poll() is None:
                time.sleep(0.02)
            try:
                os.killpg(self.pid, signal.SIGKILL)  # anything left in the group, children included
            except ProcessLookupError:
                pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def close(self) -> None:
        if self.job is not None:
            self.job.close()  # KILL_ON_JOB_CLOSE: ends any leftover descendants
            self.job = None


def run_tree(
    argv: Sequence[str],
    *,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    stdin_path: str | None = None,
    timeout: float | None = None,
    cancelled: Callable[[], bool] | None = None,
    cap: int = DEFAULT_CAP,
    poll: float = 0.05,
    on_start: Callable[[ProcessTree], None] | None = None,
) -> ProcResult:
    """Run `argv` as an owned process tree; kill the tree on timeout or cancel, and after it exits."""
    t0 = time.monotonic()
    stdin_f = open(stdin_path, "rb") if stdin_path else None  # noqa: SIM115 - closed in finally
    out = tempfile.TemporaryFile()
    err = tempfile.TemporaryFile()
    timed_out = was_cancelled = False
    try:
        tree = ProcessTree(
            argv, cwd=cwd, env=env, stdin=stdin_f if stdin_f else subprocess.DEVNULL, stdout=out, stderr=err
        )
        if on_start:
            on_start(tree)
        try:
            while tree.proc.poll() is None:
                if timeout is not None and time.monotonic() - t0 > timeout:
                    timed_out = True
                    break
                if cancelled is not None and cancelled():
                    was_cancelled = True
                    break
                time.sleep(poll)
        finally:
            tree.kill()  # also reaps descendants left behind by a child that exited on its own
            tree.close()
        so, t1 = read_capped(out, cap)
        se, t2 = read_capped(err, cap)
        return ProcResult(
            None if (timed_out or was_cancelled) else tree.proc.returncode,
            so,
            se,
            time.monotonic() - t0,
            timed_out,
            was_cancelled,
            t1 or t2,
        )
    finally:
        out.close()
        err.close()
        if stdin_f:
            stdin_f.close()


def pid_alive(pid: int) -> bool:
    """True if a process with this pid exists and has not exited (zombies count as gone)."""
    if sys.platform == "win32":
        import ctypes

        k32 = ctypes.WinDLL("kernel32")  # pyright: ignore[reportAttributeAccessIssue]
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(")")[-1].split()[0] != "Z"
    except OSError:
        return True
