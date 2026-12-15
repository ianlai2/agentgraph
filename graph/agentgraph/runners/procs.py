"""Run a child process as a tree the runner owns (design D10).

- POSIX: the child starts a new session, so it leads its own process group; killing the group
  kills every descendant that stayed in it, and nothing else.
  The group is signalled only while its leader is unreaped (runner hardening 2.3): a reaped leader's
  pid, and so its group id, can be reused by an unrelated process.
- Windows: the child starts suspended, is put in a job object created with KILL_ON_JOB_CLOSE, and
  only then runs (2.2), so nothing it spawns can start outside the job; terminating the job kills
  the tree. If the job can't be created, `taskkill /T /F` is the fallback; if the child can't be put
  in the job, or resumed, it is killed and the start fails.
- stdin comes from a file (never a pipe that could fill up); stdout and stderr go to temp files and
  are read back capped (head and tail kept) and decoded as UTF-8 with replacement. A child that
  writes more than `max_output` bytes in all is killed while it runs (2.1), so it can't fill the disk.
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
from pathlib import Path
from typing import IO, Any

DEFAULT_CAP = 1024 * 1024  # bytes kept per stream
DEFAULT_MAX_OUTPUT = 64 * 1024 * 1024  # bytes a child may write to stdout and stderr together
CREATE_SUSPENDED = 0x00000004


@dataclass
class ProcResult:
    returncode: int | None
    stdout: str
    stderr: str
    wall_seconds: float
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    overflowed: bool = False  # killed for writing more than max_output bytes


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


def _last_error(ctypes_mod: Any) -> int:
    return ctypes_mod.get_last_error()  # Windows only


class _WinJob:
    """Minimal Windows job object via ctypes: kill-on-close, assign, terminate."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # pyright: ignore[reportAttributeAccessIssue]
        self.handle = self.k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(_last_error(ctypes), "CreateJobObjectW failed")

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

        self._extended = EXTENDED
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = self.k32.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            raise OSError(_last_error(ctypes), "SetInformationJobObject failed")

    def assign(self, proc: subprocess.Popen) -> None:
        if not self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)):  # type: ignore[attr-defined]
            raise OSError("AssignProcessToJobObject failed")

    def resume(self, proc: subprocess.Popen) -> None:
        """Let a child started with CREATE_SUSPENDED run. Popen keeps only the process handle, so the
        whole process is resumed."""
        import ctypes

        ntdll = ctypes.WinDLL("ntdll")  # pyright: ignore[reportAttributeAccessIssue]
        status = ntdll.NtResumeProcess(int(proc._handle))  # type: ignore[attr-defined]
        if status != 0:
            raise OSError(f"NtResumeProcess failed: NTSTATUS {status & 0xFFFFFFFF:#x}")

    def kills_on_close(self) -> bool:
        """Whether the job, read back from Windows, kills every process in it when its last handle closes."""
        import ctypes

        out = self._extended()
        if not self.k32.QueryInformationJobObject(self.handle, 9, ctypes.byref(out), ctypes.sizeof(out), None):
            raise OSError(_last_error(ctypes), "QueryInformationJobObject failed")
        return bool(out.BasicLimitInformation.LimitFlags & 0x2000)

    def terminate(self) -> None:
        self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        self.k32.CloseHandle(self.handle)


def start_in_job(start: Callable[[int], subprocess.Popen], job: Any) -> subprocess.Popen:
    """Windows: start the child suspended, put it in the job, then let it run, so nothing it spawns can
    start outside the job. If it can't be put in the job or resumed, it is killed and the error raised."""
    proc = start(CREATE_SUSPENDED)
    try:
        job.assign(proc)
        job.resume(proc)
    except BaseException:
        proc.kill()  # TerminateProcess: a suspended child dies too
        proc.wait()
        raise
    return proc


def leader_exited(proc: subprocess.Popen) -> bool:
    """True once the child has exited, without reaping it on POSIX: while it is an unreaped zombie its
    pid, and so its process group id, cannot be given to another process."""
    if proc.returncode is not None:
        return True
    waitid = getattr(os, "waitid", None)
    if sys.platform == "win32" or waitid is None:
        return proc.poll() is not None
    try:
        return waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    except ChildProcessError:
        return proc.poll() is not None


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
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            try:
                self.job = _WinJob()
            except OSError:
                self.job = None  # fall back to taskkill /T
        else:
            kwargs["start_new_session"] = True

        def start(extra: int = 0) -> subprocess.Popen:
            if flags or extra:
                kwargs["creationflags"] = flags | extra
            return subprocess.Popen(list(argv), cwd=cwd, env=env, stdin=stdin, stdout=stdout, stderr=stderr, **kwargs)

        if self.job is not None:
            try:
                self.proc = start_in_job(start, self.job)
            except BaseException:
                self.job.close()
                self.job = None
                raise
        else:
            self.proc = start()
        self.pid = self.proc.pid

    def kill(self, grace: float = 2.0) -> None:
        if sys.platform == "win32":
            if self.job is not None:
                self.job.terminate()
            else:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.pid)], capture_output=True)
        elif self.proc.returncode is None:  # never signal the group of a reaped leader: its id may be reused
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + grace
            while time.monotonic() < deadline and not leader_exited(self.proc):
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
    max_output: int = DEFAULT_MAX_OUTPUT,
) -> ProcResult:
    """Run `argv` as an owned process tree; kill the tree on timeout, cancel or too much output, and
    after the child exits (its leftover descendants)."""
    t0 = time.monotonic()
    stdin_f = open(stdin_path, "rb") if stdin_path else None  # noqa: SIM115 - closed in finally
    out = tempfile.TemporaryFile()
    err = tempfile.TemporaryFile()
    timed_out = was_cancelled = overflowed = False
    try:
        tree = ProcessTree(
            argv, cwd=cwd, env=env, stdin=stdin_f if stdin_f else subprocess.DEVNULL, stdout=out, stderr=err
        )
        try:
            if on_start:  # inside: a hook that fails (the job's record write) still kills the tree
                on_start(tree)
            while not leader_exited(tree.proc):
                if timeout is not None and time.monotonic() - t0 > timeout:
                    timed_out = True
                    break
                if cancelled is not None and cancelled():
                    was_cancelled = True
                    break
                if os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size > max_output:
                    overflowed = True
                    break
                time.sleep(poll)
        finally:
            tree.kill()  # also reaps descendants left behind by a child that exited on its own
            tree.close()
        # what was written after the last poll, by the child before it exited or by what it left behind (E)
        written = os.fstat(out.fileno()).st_size + os.fstat(err.fileno()).st_size
        overflowed = overflowed or written > max_output
        so, t1 = read_capped(out, cap)
        se, t2 = read_capped(err, cap)
        return ProcResult(
            None if (timed_out or was_cancelled or overflowed) else tree.proc.returncode,
            so,
            se,
            time.monotonic() - t0,
            timed_out,
            was_cancelled,
            t1 or t2 or overflowed,
            overflowed,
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


def remove_file(path: Path, within: float = 10.0) -> None:
    """Delete a file another process may have open to read: Windows refuses while it does (WinError 32), so
    the delete is retried until the reader lets go (C75). A registry lock left behind would name a live
    holder; a job record's refused delete would replace the job's result with an error."""
    until = time.monotonic() + within
    while True:
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError as e:
            if time.monotonic() > until:
                raise PermissionError(e.errno, f"{path} could not be deleted within {within} s: {e.strerror}") from e
            time.sleep(0.01)
