"""
Phone push notifications via ntfy (https://ntfy.sh, or your own ntfy server).

Watches the database, so it reports what any worker process does:
  * an agent asks the human a question        -> high priority
  * a run finishes, fails or stalls           -> default / high priority
Runs you cancel yourself are not reported.

Config (environment):
  NTFY_TOPIC   required to enable; use a long random name: anyone who knows a
               topic on the public ntfy.sh server can read it
  NTFY_SERVER  default https://ntfy.sh
  NTFY_TOKEN   optional access token for a protected topic / self-hosted server
  PUBLIC_URL   console URL; tapping a notification opens the run there

Notifications carry the run id, the goal and the agent's question, never the
console token. Their text is redacted, the server must be https (plain http only to
this machine), and an item that fails to send is retried on the next poll
(runner hardening 4.2).
"""

import asyncio
import json
import os
import sqlite3
import urllib.parse
import urllib.request

from .core import HUMAN
from .core.control import ACCEPTED
from .core.orchestrator import DOGFOOD_END, GATE_NOT_ISOLATED_EVENT, INCONCLUSIVE, RUN_ENDS
from .core.redaction import redact

LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


def server_problem(server: str) -> str | None:
    """Why this ntfy server may not get the topic and token, or None: it must be https, unless it is on this
    machine, where plain http never leaves it."""
    url = urllib.parse.urlsplit(server)
    if url.scheme == "https" and url.hostname:
        return None
    if url.scheme == "http" and url.hostname in LOOPBACK:
        return None
    return f"NTFY_SERVER {server!r} is not an https:// URL (plain http is allowed only to this machine)"


class Notifier:
    def __init__(
        self,
        db_path: str,
        topic: str,
        server: str = "https://ntfy.sh",
        public_url: str = "",
        token: str | None = None,
        interval: float = 2.0,
    ):
        if why := server_problem(server):
            raise ValueError(why)
        self.db_path, self.topic, self.server = db_path, topic, server.rstrip("/")
        self.public_url, self.token, self.interval = public_url.rstrip("/"), token, interval

    @classmethod
    def from_env(cls, db_path: str) -> "Notifier | None":
        topic = os.environ.get("NTFY_TOPIC")
        if not topic:
            return None
        server = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
        if why := server_problem(server):
            print(f"notifications: off ({why})", flush=True)
            return None
        return cls(db_path, topic, server, os.environ.get("PUBLIC_URL", ""), os.environ.get("NTFY_TOKEN"))

    def _db(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    def _send(self, title: str, message: str, priority: int, tags: list[str], run_id: str):
        body = {
            "topic": self.topic,
            "title": redact(title, limit=250),  # agent text going to a third party (runner hardening 4.2)
            "message": redact(message, limit=3500),
            "priority": priority,
            "tags": tags,
        }
        if self.public_url:
            body["click"] = f"{self.public_url}/#{run_id}"
        req = urllib.request.Request(
            self.server, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"}
        )
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        with urllib.request.urlopen(req, timeout=10) as r:
            r.read()

    def poll_once(self, last_msg: int, last_evt: int) -> tuple[int, int, list[tuple]]:
        """New items since the cursors, and the cursors past all of them. Each item ends with the cursors to
        keep once it is sent, so a failed send is retried by the next poll."""
        db = self._db()
        try:
            # Take the high-water mark first and scan only up to it: an event written after this
            # read is picked up by the next poll instead of being skipped.
            mx = db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
            out = []
            for m in db.execute(
                "SELECT m.id, m.run_id, m.sender, m.content, r.goal FROM messages m"
                " JOIN runs r ON r.id=m.run_id WHERE m.recipient=? AND m.id>? ORDER BY m.id",
                (HUMAN, last_msg),
            ):
                last_msg = m["id"]
                out.append(
                    (
                        f"{m['sender']} needs you",
                        f"{m['content']}\n\nRun: {m['goal']}",
                        4,
                        ["raising_hand"],
                        m["run_id"],
                        (last_msg, last_evt),
                    )
                )
            for e in db.execute(
                "SELECT e.id, e.run_id, e.kind, e.detail, r.goal FROM events e"
                " JOIN runs r ON r.id=e.run_id WHERE e.id>? AND e.id<=? AND e.agent IN ('orchestrator', ?)"
                f" AND e.kind IN ({','.join('?' * len(RUN_ENDS))}) ORDER BY e.id",
                (last_evt, mx, HUMAN, *RUN_ENDS),  # the human gate's accept or reject ends a run too (row 8)
            ):
                prio, tag, kind = (3, "white_check_mark", "done") if e["kind"] == "done" else (4, "warning", e["kind"])
                if kind == "done" and (e["detail"] or "").startswith(INCONCLUSIVE):  # no pass mark (addendum, 1)
                    tag, kind = "grey_question", "done, no test gate ran"
                if kind == "inconclusive":  # a same-vendor checker's verdict: a run to look at, never a pass
                    tag, kind = "grey_question", "inconclusive, same vendor"
                if kind == "ungated":
                    tag, kind = "grey_question", "ungated, no test gate ran"
                if kind == ACCEPTED:  # its test gate was not isolated: accepted, never a pass mark
                    dogfood = (e["detail"] or "").startswith(DOGFOOD_END)
                    tag = "grey_question"
                    kind = "accepted for dogfood" if dogfood else "accepted by the human gate, test gate inconclusive"
                    why = db.execute(  # gate wiring D3: the verifier's latest reason its gate was not isolated
                        "SELECT detail FROM events WHERE run_id=? AND kind=? ORDER BY id DESC LIMIT 1",
                        (e["run_id"], GATE_NOT_ISOLATED_EVENT),
                    ).fetchone()
                    kind += f" ({why['detail']})" if why and why["detail"] else ""
                out.append(
                    (f"Run {kind}: {e['goal'][:80]}", e["detail"] or "", prio, [tag], e["run_id"], (last_msg, e["id"]))
                )
            return last_msg, max(last_evt, mx), out
        finally:
            db.close()

    async def run(self):
        db = self._db()
        try:  # start from "now" so a restart doesn't replay old notifications
            last_msg = db.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]
            last_evt = db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
        finally:
            db.close()
        print(f"notifications: ntfy topic set on {self.server}")
        while True:
            await asyncio.sleep(self.interval)
            try:
                new_msg, new_evt, items = await asyncio.to_thread(self.poll_once, last_msg, last_evt)
                for *item, cursors in items:
                    try:
                        await asyncio.to_thread(self._send, *item)
                    except Exception as e:  # noqa: BLE001 - never let alerts break the server
                        print(f"notify: send failed, retrying on the next poll: {redact(repr(e))}")
                        break  # the cursors stay before this item (runner hardening 4.2)
                    last_msg, last_evt = cursors
                else:
                    last_msg, last_evt = new_msg, new_evt
            except Exception as e:  # noqa: BLE001
                print(f"notify: poll failed: {e!r}")
