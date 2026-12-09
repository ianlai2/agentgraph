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
