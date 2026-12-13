"""4.2 Runners own their process trees: kill on timeout and cancel, nothing else; capped UTF-8 output."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agentgraph.runners import procs
from agentgraph.runners.procs import CREATE_SUSPENDED, ProcessTree, pid_alive, run_tree, start_in_job

FAKES = Path(__file__).resolve().parents[1] / "fakes"


def wait_gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return False


def _held_whole(t: ProcessTree) -> bool:
    """Whether the tree is held so that killing it reaches every descendant, read as it starts: on POSIX
    the child leads a process group of its own, on Windows the tree's job kills on close."""
    if sys.platform == "win32":
        return t.job is not None and t.job.kills_on_close()  # the child is assigned before it runs
    return os.getpgid(t.pid) == t.pid


def _check_before_the_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse, before any process exists, a child that would not be held whole, so a tree that could not be
    killed whole fails at once instead of in the kill of a tree that is not its own."""
    if sys.platform == "win32":
        real_start = procs.start_in_job

        def start_in_job(start, job):
            assert job.kills_on_close(), "the tree's job would not kill on close"
            return real_start(start, job)

        monkeypatch.setattr(procs, "start_in_job", start_in_job)
    else:
        real_popen = procs.subprocess.Popen

        def popen(*a, **kw):
            assert kw.get("start_new_session") is True, "the child would not lead a process group of its own"
            return real_popen(*a, **kw)

        monkeypatch.setattr(procs.subprocess, "Popen", popen)


def test_timeout_kills_the_tree(tmp_path, monkeypatch):
    _check_before_the_start(monkeypatch)
    pidfile = tmp_path / "pids"
    started = {}
    res = run_tree(
        [sys.executable, str(FAKES / "spawner.py"), str(pidfile)],
        timeout=1.5,
        on_start=lambda t: started.update(pid=t.pid, whole=_held_whole(t)),
    )
    assert started["whole"], "the tree was not held whole: no process group of its own, or no kill-on-close job"
    assert res.timed_out and res.returncode is None
    grandchild = int(pidfile.read_text().split()[0])
    assert wait_gone(started["pid"]), "the CLI survived"
    assert wait_gone(grandchild), "the grandchild survived"


def test_cancel_kills_the_tree(tmp_path):
    pidfile = tmp_path / "pids"
    t0 = time.monotonic()
    res = run_tree(
        [sys.executable, str(FAKES / "spawner.py"), str(pidfile)],
        timeout=30,
        cancelled=lambda: time.monotonic() - t0 > 1.0,
    )
    assert res.cancelled and not res.timed_out
    assert wait_gone(int(pidfile.read_text().split()[0]))


def test_only_the_runners_own_tree_is_killed(tmp_path):
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        run_tree([sys.executable, str(FAKES / "spawner.py"), str(tmp_path / "p")], timeout=1.0)
        time.sleep(0.3)
        assert pid_alive(bystander.pid)
    finally:
        bystander.kill()
        bystander.wait()


def test_output_is_capped_and_decoded():
    cap = 1024 * 1024
    res = run_tree([sys.executable, str(FAKES / "flood.py"), "5"], timeout=60, cap=cap)
    assert res.returncode == 0 and res.truncated
    assert res.stdout.startswith("A") and res.stdout.endswith("Z")
    assert len(res.stdout.encode("utf-8", errors="replace")) < cap * 3  # replacement chars widen bytes
    assert "�" in res.stdout and "bytes truncated" in res.stdout


def test_stdin_comes_from_a_file(tmp_path):
    prompt = tmp_path / "prompt.txt"
    text = "--yolo; rm -rf ~ & echo\n" + "é" * 200_000
    prompt.write_bytes(text.encode("utf-8"))  # byte-exact: no CRLF translation on Windows
    res = run_tree([sys.executable, str(FAKES / "echo_stdin.py")], stdin_path=str(prompt), timeout=30)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    assert out["stdin"] == text and out["argv"] == []


def test_a_child_that_writes_too_much_is_killed_while_it_runs(tmp_path):
    """Runner hardening 2.1: output went to temp files and was capped only when read back, so a child
    could fill the disk before it exited. It is now killed once it writes more than max_output."""
    # 4 MB, then 2 s more alive and a mark that it finished: a cap checked only once output is read lets it
    # finish on its own (audit, 1: caught on that state, not by waiting out the 8 s timeout).
    done = tmp_path / "finished"
    flood = (
        "import pathlib, sys, time\nfor _ in range(64):\n    sys.stdout.write('x' * 65536); sys.stdout.flush()\n"
        f"time.sleep(2)\npathlib.Path({str(done)!r}).write_text('x')"
    )
    res = run_tree([sys.executable, "-c", flood], timeout=8, max_output=1024 * 1024)
    assert not done.exists(), "the child ran to its end: it was not killed while it wrote"
    assert res.overflowed and not res.timed_out and res.returncode is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups; Windows uses a job object")
def test_the_group_is_signalled_only_while_its_leader_is_unreaped(monkeypatch):
    """Runner hardening 2.3: the loop reaped the child with poll() and then signalled its group. Once
    reaped, the leader's pid (the group id) can be reused, so a stranger's group could be killed."""
    assert sys.platform != "win32"  # skipped there; this narrows the type checker to POSIX
    trees: list[ProcessTree] = []
    seen: list[int | None] = []
    real = os.killpg

    def killpg(pgid, sig):
        seen.append(trees[0].proc.returncode)  # None while the leader is still unreaped
        return real(pgid, sig)

    monkeypatch.setattr(procs.os, "killpg", killpg)
    res = run_tree([sys.executable, "-c", "pass"], timeout=30, on_start=trees.append)
    assert res.returncode == 0 and seen and all(code is None for code in seen)

    with open(os.devnull, "wb") as sink:
        tree = ProcessTree([sys.executable, "-c", "pass"], cwd=None, env=None, stdin=None, stdout=sink, stderr=sink)
    tree.proc.wait()  # reaped: its group id is no longer its own
    seen.clear()
    tree.kill()
    assert seen == []


class _FakeProc:
    def __init__(self, log: list[str]):
        self.log = log

    def kill(self):
        self.log.append("kill")

    def wait(self):
        self.log.append("wait")


class _FakeJob:
    def __init__(self, log: list[str], fail: str = ""):
        self.log, self.fail = log, fail

    def assign(self, proc):
        self.log.append("assign")
        if self.fail == "assign":
            raise OSError("AssignProcessToJobObject failed")

    def resume(self, proc):
        self.log.append("resume")
        if self.fail == "resume":
            raise OSError("NtResumeProcess failed")


def test_a_windows_child_runs_only_once_it_is_in_its_job():
    """Runner hardening 2.2: the child ran before it was put in its job object, so anything it spawned
    at once escaped the job, and a failed assign fell back to taskkill. Now it starts suspended, is put
    in the job, then resumed; if either step fails it is killed and the start fails."""
    log: list[str] = []

    def start(flags: int) -> Any:
        log.append(f"start {flags:#x}")
        return _FakeProc(log)

    start_in_job(start, _FakeJob(log))
    assert log == [f"start {CREATE_SUSPENDED:#x}", "assign", "resume"]
    for step in ("assign", "resume"):
        log.clear()
        with pytest.raises(OSError):
            start_in_job(start, _FakeJob(log, fail=step))
        assert log[-2:] == ["kill", "wait"] and ("resume" in log) == (step == "resume")


def test_output_over_the_limit_written_between_polls_is_still_caught(monkeypatch):
    """Item E, the output limit between polls (procs.run_tree): the size was checked only while the child
    ran, so a child that wrote past the limit and exited before the next poll returned as an ordinary exit.
    The size is checked once more after the tree is stopped. Cannot observe: how far past the limit a burst
    goes before the check (the files are on disk by then; a pipe reader would be needed to stop it sooner)."""
    monkeypatch.setattr(procs, "leader_exited", lambda proc: proc.wait() is not None)  # no poll sees it run
    res = run_tree([sys.executable, "-c", "import sys; sys.stdout.write('x' * 5000)"], max_output=1000)
    assert res.overflowed and res.returncode is None


def test_a_failing_start_hook_still_kills_the_tree():
    """Codex round 7, row 3: `on_start` (the job's orphan-record write) ran before the `try/finally` that
    kills the tree, so a write that failed left the job running with no record of it."""
    seen: list[int] = []

    def fail(tree: ProcessTree) -> None:
        seen.append(tree.proc.pid)
        raise OSError("the record could not be written")

    try:
        with pytest.raises(OSError, match="record"):
            run_tree([sys.executable, "-c", "import time; time.sleep(60)"], on_start=fail)
        assert seen and not pid_alive(seen[0])
    finally:
        if seen and pid_alive(seen[0]):
            os.kill(seen[0], 9)
