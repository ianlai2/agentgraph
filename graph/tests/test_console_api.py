"""6.1: the console API, served from the package, against a real database."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from agentgraph.console.server import Console
from agentgraph.core import HUMAN, Limits, Orchestrator
from agentgraph.core.control import _enqueue
from agentgraph.examples.demo_graph import scripted_graph

TOKEN = "t0ken-for-tests"


@pytest.fixture
def console(tmp_path):
    db = str(tmp_path / "agentgraph.db")
    orc = Orchestrator(scripted_graph(), db, Limits())  # registers the nodes; workers not started
    server = Console(db, TOKEN).serve("127.0.0.1", 0, background=True)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, orc
    server.shutdown()
    orc.close()


def call(base, method, path, body=None, token=TOKEN, ctype="application/json"):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if data is not None and ctype:
        req.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


@pytest.mark.parametrize(
    "method,path,token,ctype",
    [
        ("GET", "/api/runs", None, None),
        ("GET", "/api/runs", "wrong", None),
        ("POST", "/api/runs", None, "application/json"),
        ("POST", "/api/runs", "wrong", "application/json"),
        ("POST", "/api/runs", TOKEN, "application/x-www-form-urlencoded"),  # a cross-site form
    ],
)
def test_api_needs_the_token(console, method, path, token, ctype):
    base, orc = console
    body = {"goal": "g", "entry": "planner"} if method == "POST" else None
    code, _ = call(base, method, path, body, token=token, ctype=ctype)
    assert code == 401
    assert orc.store.db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_healthz_needs_no_token(console):
    base, _ = console
    with urllib.request.urlopen(base + "/healthz", timeout=5) as r:
        assert r.read() == b"ok"


def test_start_ping_and_status_with_open_questions(console):
    base, orc = console
    code, body = call(base, "POST", "/api/runs", {"goal": "add two numbers", "entry": "planner"})
    assert code == 200
    rid = body["id"]

    # An agent asks the human a question: status shows it, in the list and in the run.
    with orc.store.tx() as db:
        _enqueue(db, rid, "planner", HUMAN, "which numbers?", now=orc.store.clock())
    code, runs = call(base, "GET", "/api/runs")
    assert code == 200
    assert [(r["id"], r["asks"]) for r in runs] == [(rid, 1)]
    code, detail = call(base, "GET", f"/api/runs/{rid}")
    assert [a["content"] for a in detail["asks"]] == ["which numbers?"]

    # The answer goes to the agent and closes the question.
    code, _ = call(base, "POST", f"/api/runs/{rid}/ping", {"to": "planner", "content": "2 and 3"})
    assert code == 200
    code, detail = call(base, "GET", f"/api/runs/{rid}")
    assert detail["asks"] == []
    assert any(m["recipient"] == "planner" and m["content"] == "2 and 3" for m in detail["messages"])

    code, _ = call(base, "POST", f"/api/runs/{rid}/status", {"status": "cancelled"})
    assert code == 200
    assert call(base, "GET", f"/api/runs/{rid}")[1]["run"]["status"] == "cancelled"
    code, err = call(base, "POST", f"/api/runs/{rid}/ping", {"to": "planner", "content": "late"})
    assert code == 400 and "ended" in err["error"]


@pytest.mark.parametrize(
    "path,body",
    [("/api/runs", {"goal": "g", "entry": "ghost"}), ("/api/runs/{rid}/ping", {"to": "ghost", "content": "hi"})],
)
def test_unknown_agent_is_refused(console, path, body):
    """A typo'd agent would otherwise sit queued forever, waiting for a worker that does not exist."""
    base, orc = console
    rid = orc.control.start_run("g", "planner")
    before = orc.store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
    code, err = call(base, "POST", path.format(rid=rid), body)
    assert code == 400 and "ghost" in err["error"]
    assert orc.store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == before


def test_unknown_run_and_unknown_path(console):
    base, _ = console
    code, body = call(base, "GET", "/api/runs/nope")
    assert code == 200 and body["run"] is None  # the page shows "no such run"
    assert call(base, "GET", "/api/nope")[0] == 404


def test_the_console_run_alone_refuses_an_outside_address_without_monitor_token(tmp_path, monkeypatch):
    """Review row E: `python -m agentgraph.console.server --host 0.0.0.0` bound all interfaces with a generated
    token nobody outside the machine knew, the guard `graph serve` has (runner hardening 3.5) skipped."""
    from agentgraph.console import server

    seen = []
    monkeypatch.setattr(server.Console, "serve", lambda self, host, port: seen.append(host))
    monkeypatch.delenv("MONITOR_TOKEN", raising=False)
    db = str(tmp_path / "c.db")
    with pytest.raises(SystemExit, match="MONITOR_TOKEN"):
        server.main(["--db", db, "--host", "0.0.0.0"])
    assert seen == []
    server.main(["--db", db, "--host", "127.0.0.1"])
    monkeypatch.setenv("MONITOR_TOKEN", "t" * 32)
    server.main(["--db", db, "--host", "0.0.0.0"])
    assert seen == ["127.0.0.1", "0.0.0.0"]
