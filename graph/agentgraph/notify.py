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
console token.
"""

import asyncio
import json
import os
import sqlite3
import urllib.request

from .core import HUMAN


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
        self.db_path, self.topic, self.server = db_path, topic, server.rstrip("/")
        self.public_url, self.token, self.interval = public_url.rstrip("/"), token, interval

    @classmethod
    def from_env(cls, db_path: str) -> "Notifier | None":
        topic = os.environ.get("NTFY_TOPIC")
        if not topic:
            return None
        return cls(
            db_path,
            topic,
            os.environ.get("NTFY_SERVER", "https://ntfy.sh"),
            os.environ.get("PUBLIC_URL", ""),
            os.environ.get("NTFY_TOKEN"),
        )

    def _db(self):
        db = sqlite3.connect(self.db_path)
        db.row_factory = sqlite3.Row
        return db

    def _send(self, title: str, message: str, priority: int, tags: list[str], run_id: str):
        body = {
            "topic": self.topic,
            "title": title[:250],
            "message": message[:3500],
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
                    )
                )
            for e in db.execute(
                "SELECT e.id, e.run_id, e.kind, e.detail, r.goal FROM events e"
                " JOIN runs r ON r.id=e.run_id WHERE e.id>? AND e.id<=? AND e.agent='orchestrator'"
                " AND e.kind IN ('done','failed','stalled') ORDER BY e.id",
                (last_evt, mx),
            ):
                prio, tag = (3, "white_check_mark") if e["kind"] == "done" else (4, "warning")
                out.append((f"Run {e['kind']}: {e['goal'][:80]}", e["detail"] or "", prio, [tag], e["run_id"]))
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
                last_msg, last_evt, items = await asyncio.to_thread(self.poll_once, last_msg, last_evt)
                for item in items:
                    try:
                        await asyncio.to_thread(self._send, *item)
                    except Exception as e:  # noqa: BLE001 - never let alerts break the server
                        print(f"notify: send failed: {e!r}")
            except Exception as e:  # noqa: BLE001
                print(f"notify: poll failed: {e!r}")
