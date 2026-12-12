"""6.2: ntfy notifications from the package, against a fake ntfy server."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agentgraph.core import HUMAN, Store
from agentgraph.core.control import Control, _enqueue
from agentgraph.core.orchestrator import RUN_ENDS
from agentgraph.notify import Notifier


@pytest.fixture
def ntfy():
    got: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append(
                {
                    "body": json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                    "auth": self.headers.get("Authorization"),
                }
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", got
    server.shutdown()


@pytest.fixture
def store(tmp_path):
    s = Store(str(tmp_path / "agentgraph.db"))
    yield s
    s.close()


def ask(store: Store, run_id: str, question: str) -> None:
    with store.tx() as db:
        _enqueue(db, run_id, "planner", HUMAN, question, now=store.clock())


def run_for(notifier: Notifier, seconds: float, during=None) -> None:
    async def go():
        task = asyncio.create_task(notifier.run())
        await asyncio.sleep(0.15)  # let it take its "start from now" mark
        if during:
            during()
        await asyncio.sleep(seconds)
        task.cancel()

    asyncio.run(go())


def test_a_new_question_publishes_once_with_the_console_link(store, ntfy):
    url, got = ntfy
    rid = Control(store).start_run("train the baseline", "planner")
    n = Notifier(
        store.path, "topic-x", server=url, public_url="https://console.example/", token="ntfy-secret", interval=0.05
    )
    run_for(n, 0.6, during=lambda: ask(store, rid, "which dataset?"))
    asks = [g for g in got if "needs you" in g["body"]["title"]]
    assert len(asks) == 1, got
    body = asks[0]["body"]
    assert body["topic"] == "topic-x"
    assert body["click"] == f"https://console.example/#{rid}"
    assert "which dataset?" in body["message"] and "train the baseline" in body["message"]
    assert body["priority"] == 4
    assert asks[0]["auth"] == "Bearer ntfy-secret"


def test_restart_does_not_replay_old_notifications(store, ntfy):
    url, got = ntfy
    rid = Control(store).start_run("g", "planner")
    ask(store, rid, "old question")
    store.log(rid, "orchestrator", "done", "finished")
    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.4)
    assert got == []


def test_run_outcomes_are_published_but_not_my_own_cancel(store, ntfy):
    url, got = ntfy
    c = Control(store)
    done, failed, cancelled = c.start_run("a", "planner"), c.start_run("b", "planner"), c.start_run("c", "planner")

    def happen():
        store.log(done, "orchestrator", "done", "all good")
        store.log(failed, "orchestrator", "failed", "budget")
        c.set_status(cancelled, "cancelled")

    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.5, during=happen)
    titles = sorted(g["body"]["title"] for g in got)
    assert titles == ["Run done: a", "Run failed: b"]


@pytest.mark.parametrize("at", range(4))
def test_an_event_written_during_a_poll_is_reported_exactly_once(store, ntfy, at):
    """Insert a run-done event just before the poll's `at`-th statement (every interleaving at statement
    granularity). The poll used to read MAX(id) after scanning and so skipped an event written between
    the two; scanning past the mark instead reports it twice."""
    url, _ = ntfy
    rid = Control(store).start_run("racy", "planner")
    path = store.path
    state = {"n": 0, "done": False}

    def inject():
        other = sqlite3.connect(path)
        other.execute("INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,0,'orchestrator','done','x')", (rid,))
        other.commit()
        other.close()
        state["done"] = True

    class Racy(Notifier):
        def _db(self):
            real = super()._db()

            class Proxy:
                def execute(self, sql, *a):
                    if not state["done"] and state["n"] == at:
                        inject()
                    state["n"] += 1
                    return real.execute(sql, *a)

                def close(self):
                    real.close()

            return Proxy()

    n = Racy(path, "t", server=url, interval=0.05)
    last_msg, last_evt, items = n.poll_once(10**9, 0)
    if not state["done"]:
        inject()
    for _ in range(3):
        last_msg, last_evt, more = n.poll_once(last_msg, last_evt)
        items += more
    assert [i[0] for i in items] == ["Run done: racy"]


def test_off_without_a_topic(monkeypatch, store):
    monkeypatch.delenv("NTFY_TOPIC", raising=False)
    assert Notifier.from_env(store.path) is None


def test_a_failed_send_is_retried_not_skipped(store):
    """Runner hardening 4.2: the cursor moved past every polled item before it was sent, so one failed POST lost
    the question for good. It moves past an item only once the item was sent."""
    got: list[str] = []
    calls = {"n": 0}

    class Flaky(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls["n"] += 1
            if calls["n"] == 1:
                self.send_response(503)
                self.end_headers()
                return
            got.append(body["title"])
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Flaky)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        rid = Control(store).start_run("g", "planner")
        url = f"http://127.0.0.1:{server.server_address[1]}"
        run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.6, during=lambda: ask(store, rid, "which?"))
    finally:
        server.shutdown()
    assert got == ["planner needs you"]


def test_agent_text_is_redacted_before_it_leaves(store, ntfy):
    """An agent's question goes to a third-party server: a token in it is redacted first (runner hardening 4.2)."""
    url, got = ntfy
    key = "sk-" + "Z9y8X7w6V5u4T3s2R1q0"
    rid = Control(store).start_run("g", "planner")
    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.5, during=lambda: ask(store, rid, f"use {key}?"))
    assert got and all(key not in json.dumps(g["body"]) for g in got)
    assert "[redacted]" in got[0]["body"]["message"]


@pytest.mark.parametrize("server", ["http://ntfy.example.com", "ftp://ntfy.example.com", "ntfy.example.com"])
def test_a_server_that_is_not_https_is_refused(store, monkeypatch, server, capsys):
    """The topic and token travel to the server: plain http only to this machine (runner hardening 4.2)."""
    with pytest.raises(ValueError, match="https"):
        Notifier(store.path, "t", server=server)
    monkeypatch.setenv("NTFY_TOPIC", "t")
    monkeypatch.setenv("NTFY_SERVER", server)
    assert Notifier.from_env(store.path) is None
    assert "https" in capsys.readouterr().out


def test_a_run_that_ended_without_a_test_gate_has_no_pass_mark(store, ntfy):
    """Steering's addendum, point 1: a run that ended without a test gate is inconclusive; its notification must
    not read as a pass."""
    url, got = ntfy
    rid = Control(store).start_run("ship it", "planner")
    log = lambda: store.log(rid, "orchestrator", "done", "[inconclusive: no test gate ran] shipped")  # noqa: E731
    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.5, during=log)
    (body,) = [g["body"] for g in got]
    assert "white_check_mark" not in body["tags"] and "no test gate" in body["title"]


def test_a_run_that_ended_on_a_same_vendor_verdict_is_published_without_a_pass_mark(store, ntfy):
    """Vendor from the model (C): a run whose last verdict came from a same-vendor checker ends `inconclusive`.
    It is still published, at the priority of a run that needs a look, and never reads as a pass."""
    url, got = ntfy
    rid = Control(store).start_run("ship it", "planner")
    log = lambda: store.log(rid, "orchestrator", "inconclusive", "[inconclusive: same vendor] shipped")  # noqa: E731
    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.5, during=log)
    (body,) = [g["body"] for g in got]
    assert "white_check_mark" not in body["tags"] and "same vendor" in body["title"]
    assert body["priority"] == 4


@pytest.mark.parametrize("status", RUN_ENDS)  # every status on the list, not a copy of it (run-ends)
def test_every_way_a_run_ends_is_published(store, ntfy, status):
    """C66: a new end status (`inconclusive`) was added without notify hearing of it. Notify and the console
    now read the end statuses from the orchestrator's one list, and the orchestrator ends a run with no other."""
    from agentgraph.console import server
    from agentgraph.core import orchestrator

    assert status in orchestrator.RUN_ENDS
    url, got = ntfy
    rid = Control(store).start_run("ship it", "planner")
    log = lambda: store.log(rid, "orchestrator", status, "the end")  # noqa: E731
    run_for(Notifier(store.path, "t", server=url, interval=0.05), 0.5, during=log)
    assert len(got) == 1
    assert f".{status}{{" in server.PAGE or f".{status}," in server.PAGE


def test_the_orchestrator_ends_a_run_only_with_a_listed_status():
    import ast
    import inspect

    from agentgraph.core import orchestrator

    tree = ast.parse(inspect.getsource(orchestrator))
    used = {
        c.args[1].value
        for c in ast.walk(tree)
        if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "_finish" and isinstance(c.args[1], ast.Constant)
    }
    assert used and used <= set(orchestrator.RUN_ENDS), used


@pytest.mark.parametrize("decide", ["accept", "reject"])
def test_a_run_ended_at_the_human_gate_sends_its_completion_notice(store, decide):
    """Codex round 6, row 8: a run the human gate accepted or rejected ended without its completion notice,
    because notify read only the orchestrator's events and the human's decision is logged as the human's.
    Its notice never carries a pass mark: an accepted run's gate was not isolated."""
    from agentgraph.core.control import AWAITING

    c = Control(store)
    rid = c.start_run("ship it", "planner")
    with store.tx() as db:  # where the orchestrator leaves a run whose gate was not isolated
        db.execute("UPDATE runs SET status=? WHERE id=?", (AWAITING, rid))
        db.execute(
            "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
            (rid, 0, "orchestrator", AWAITING, json.dumps({"final": "shipped", "artifacts": {}})),
        )
    n = Notifier(store.path, "t", server="http://127.0.0.1:9", interval=0.05)
    *_, before = n.poll_once(10**9, 0)
    c.accept(rid) if decide == "accept" else c.reject(rid, "wrote outside its checkout")
    *_, items = n.poll_once(10**9, 0)
    new = [i for i in items if i not in before]
    assert [i[0] for i in new] == [
        "Run accepted by the human gate, test gate inconclusive: ship it"
        if decide == "accept"
        else "Run failed: ship it"
    ], new
    assert all("white_check_mark" not in i[3] for i in new)


def test_an_accepted_run_says_why_its_gate_was_not_isolated(store):
    """Gate wiring 3.3, D3: the notice of a run the human gate accepted says why its test gate was not
    isolated, from the verifier's latest `gate_not_isolated` event; the console lists that event too."""
    from agentgraph.core.control import AWAITING

    c = Control(store)
    rid = c.start_run("ship it", "planner")
    with store.tx() as db:
        db.execute("UPDATE runs SET status=? WHERE id=?", (AWAITING, rid))
        for reason in ("podman missing", "podman rootful"):  # the latest one is the run's
            db.execute(
                "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
                (rid, 0, "verifier", "gate_not_isolated", reason),
            )
        db.execute(
            "INSERT INTO events(run_id,ts,agent,kind,detail) VALUES(?,?,?,?,?)",
            (rid, 0, "orchestrator", AWAITING, json.dumps({"final": "shipped", "artifacts": {}})),
        )
    n = Notifier(store.path, "t", server="http://127.0.0.1:9", interval=0.05)
    *_, before = n.poll_once(10**9, 0)
    c.accept(rid)
    *_, items = n.poll_once(10**9, 0)
    new = [i[0] for i in items if i not in before]
    assert new == ["Run accepted by the human gate, test gate inconclusive (podman rootful): ship it"], new
