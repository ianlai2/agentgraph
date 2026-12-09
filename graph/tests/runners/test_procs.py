"""4.2 Runners own their process trees: kill on timeout and cancel, nothing else; capped UTF-8 output."""

import json
import subprocess
import sys
import time
from pathlib import Path

from agentgraph.runners.procs import pid_alive, run_tree

FAKES = Path(__file__).resolve().parents[1] / "fakes"


def wait_gone(pid: int, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not pid_alive(pid):
            return True
        time.sleep(0.05)
    return False


def test_timeout_kills_the_tree(tmp_path):
    pidfile = tmp_path / "pids"
    started = {}
    res = run_tree(
        [sys.executable, str(FAKES / "spawner.py"), str(pidfile)],
        timeout=1.5,
        on_start=lambda t: started.setdefault("pid", t.pid),
    )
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
