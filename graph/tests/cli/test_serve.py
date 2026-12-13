"""5.2: `graph serve` runs workers, the console and notifications in one process, and stops cleanly."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from .conftest import GRAPH, graph_cli, rows

POSIX = os.name == "posix"


def spawn(module: str, args: list[str], tmp_path: Path, db: Path) -> subprocess.Popen[str]:
    env = {k: v for k, v in os.environ.items() if k not in {"MONITOR_TOKEN", "NTFY_TOPIC", "AGENTGRAPH_MODE"}}
    env.update(
        AGENTGRAPH_DB=str(db),
        AGENTGRAPH_ENV=str(tmp_path / "absent.env"),
        PYTHONPATH=str(GRAPH),
        PYTHONUNBUFFERED="1",
    )
    group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)  # Windows only
    kw: dict[str, Any] = {"start_new_session": True} if POSIX else {"creationflags": group}
    return subprocess.Popen(
        [sys.executable, "-m", module, *args],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        **kw,
    )


def wait_for_console(proc: subprocess.Popen[str], deadline: float = 20) -> tuple[str, list[str]]:
    lines: list[str] = []
    end = time.monotonic() + deadline
    assert proc.stdout is not None
    while time.monotonic() < end:
        line = proc.stdout.readline()
        if not line:
            break
        lines.append(line)
        m = re.search(r"console: (http://\S+)", line)
        if m:
            return m.group(1), lines
    proc.kill()
    raise AssertionError("no console line:\n" + "".join(lines))


def get(url: str) -> str:
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.read().decode()


def stop(proc: subprocess.Popen[str]) -> tuple[int, str]:
    if POSIX:
        proc.send_signal(signal.SIGINT)
    else:
        proc.terminate()
    try:
        out, _ = proc.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        raise AssertionError("serve did not stop within 20 s:\n" + out) from None
    return proc.returncode, out


def test_serve_runs_workers_console_and_stops_cleanly(tmp_path):
    db = tmp_path / "data" / "agentgraph.db"
    proc = spawn("agentgraph.cli", ["serve", "--port", "0"], tmp_path, db)
    try:
        url, lines = wait_for_console(proc)
        assert re.search(r"^workers: [1-9]", "".join(lines), re.M), "serve started no worker: " + "".join(lines)
        assert get(url + "/healthz") == "ok"
        # The workers are live: a run started from another process finishes.
        started = graph_cli("start", "--goal", "add two numbers", "--entry", "planner", db=db)
        assert started.returncode == 0, started.stderr
        run_id = started.stdout.strip()
        end = time.monotonic() + 30
        while (
            time.monotonic() < end and rows(db, "SELECT status FROM runs WHERE id=?", run_id)[0]["status"] == "running"
        ):
            time.sleep(0.2)
        assert rows(db, "SELECT status FROM runs WHERE id=?", run_id)[0]["status"] == "ungated"
    finally:
        code, out = stop(proc)
    if POSIX:
        assert code == 0, out
        assert "stopped" in out, out


def test_legacy_module_entry_point_still_serves(tmp_path):
    """The Dockerfile and start-windows.bat run `python -m agentgraph.serve`."""
    db = tmp_path / "agentgraph.db"
    proc = spawn("agentgraph.serve", ["--port", "0"], tmp_path, db)
    try:
        url, lines = wait_for_console(proc)
        assert "[scripted]" in "".join(lines)
        assert get(url + "/healthz") == "ok"
    finally:
        stop(proc)


@pytest.mark.parametrize("bad", [["--graph", "no.such.module:nodes"], ["--mode", "nope"]])
def test_serve_refuses_a_bad_graph_before_listening(tmp_path, bad):
    db = tmp_path / "agentgraph.db"
    proc = graph_cli("serve", "--port", "0", *bad, db=db, env={"AGENTGRAPH_ENV": str(tmp_path / "absent.env")})
    assert proc.returncode != 0
    assert "console:" not in proc.stdout
    assert not db.exists()


def test_a_custom_graph_gets_live_limits_not_the_demos(tmp_path, monkeypatch):
    """Only the scripted demo graph gets the 5 s lease; a real graph keeps --lease-seconds."""
    from agentgraph import cli

    seen = {}

    async def fake_serve(args, nodes, limits):
        seen["lease"], seen["retry"] = limits.lease_seconds, limits.retry_base

    monkeypatch.setattr(cli, "serve", fake_serve)
    monkeypatch.setenv("AGENTGRAPH_ENV", str(tmp_path / "absent.env"))
    db = str(tmp_path / "m.db")
    assert cli.main(["--db", db, "serve", "--graph", "tests.cli.graphs:headless_graph", "--lease-seconds", "77"]) == 0
    assert seen == {"lease": 77, "retry": 2.0}
    assert cli.main(["--db", db, "serve"]) == 0
    assert seen == {"lease": 5, "retry": 0.2}


def test_serve_takes_a_call_budget(tmp_path, monkeypatch):
    """A live run started through `graph serve` can be held to a call budget (8.3 runs at 12)."""
    from agentgraph import cli

    seen = {}

    async def fake_serve(args, nodes, limits):
        seen["calls"] = limits.max_calls

    monkeypatch.setattr(cli, "serve", fake_serve)
    monkeypatch.setenv("AGENTGRAPH_ENV", str(tmp_path / "absent.env"))
    db = str(tmp_path / "m.db")
    graph = ["--graph", "tests.cli.graphs:headless_graph"]
    assert cli.main(["--db", db, "serve", *graph, "--max-calls", "12"]) == 0
    assert seen == {"calls": 12}
    assert cli.main(["--db", db, "serve", *graph]) == 0
    assert seen == {"calls": 40}


def test_serve_takes_a_run_wall_clock(tmp_path, monkeypatch):
    """A live run started through `graph serve` can be held to a whole-run wall clock; none by default."""
    from agentgraph import cli

    seen = {}

    async def fake_serve(args, nodes, limits):
        seen["wall"] = limits.max_run_seconds

    monkeypatch.setattr(cli, "serve", fake_serve)
    monkeypatch.setenv("AGENTGRAPH_ENV", str(tmp_path / "absent.env"))
    db = str(tmp_path / "m.db")
    graph = ["--graph", "tests.cli.graphs:headless_graph"]
    assert cli.main(["--db", db, "serve", *graph, "--max-run-seconds", "5400"]) == 0
    assert seen == {"wall": 5400.0}
    assert cli.main(["--db", db, "serve", *graph]) == 0
    assert seen == {"wall": None}


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20"])
def test_serve_refuses_an_outside_address_without_a_strong_monitor_token(tmp_path, monkeypatch, capsys, host):
    """Runner hardening 3.5: Fly and Docker bind all interfaces (Fly needs it), and with no MONITOR_TOKEN the
    console printed a generated token to the log. Now an address other than loopback needs MONITOR_TOKEN."""
    from agentgraph import cli

    seen = []

    async def fake_serve(args, nodes, limits):
        seen.append(args.host)

    monkeypatch.setattr(cli, "serve", fake_serve)
    monkeypatch.setenv("AGENTGRAPH_ENV", str(tmp_path / "absent.env"))
    monkeypatch.delenv("MONITOR_TOKEN", raising=False)
    db = str(tmp_path / "m.db")
    assert cli.main(["--db", db, "serve", "--host", host]) != 0
    assert "MONITOR_TOKEN" in capsys.readouterr().err and seen == []
    monkeypatch.setenv("MONITOR_TOKEN", "short")
    assert cli.main(["--db", db, "serve", "--host", host]) != 0
    assert "24" in capsys.readouterr().err and seen == []
    monkeypatch.setenv("MONITOR_TOKEN", "t" * 32)
    assert cli.main(["--db", db, "serve", "--host", host]) == 0 and seen == [host]
    monkeypatch.delenv("MONITOR_TOKEN")
    assert cli.main(["--db", db, "serve", "--host", "127.0.0.1"]) == 0  # loopback: the generated token is fine


def test_serve_never_prints_the_token(tmp_path):
    """Runner hardening 3.4: the console line carried the generated token, so it sat in every log. It names the
    file holding it instead."""
    db = tmp_path / "data" / "agentgraph.db"
    proc = spawn("agentgraph.cli", ["serve", "--port", "0"], tmp_path, db)
    try:
        _, lines = wait_for_console(proc)
    finally:
        stop(proc)
    token = (db.parent / "console_token").read_text().strip()
    assert token not in "".join(lines)
    assert "console_token" in "".join(lines)
