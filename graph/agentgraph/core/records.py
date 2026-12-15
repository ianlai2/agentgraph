"""Run records (design D5): one row per runner invocation, in a database separate from the mailbox."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from .store import connect

OUTCOMES = (
    "ok",
    "invalid_action",
    "edge_violation",
    "runner_error",
    "auth_error",
    "rate_limited",
    "timeout",
    "budget_exceeded",
    "precondition_missing",
    "cancelled",
    "lease_lost",
    "hop_limit",
    "handoff_moved",  # a final whose verified handoff was replaced before it was applied (P-gate-2)
)

RECORDS_SQL = """
CREATE TABLE IF NOT EXISTS run_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL, agent TEXT NOT NULL, attempt INT, ts REAL,
  runner TEXT, vendor TEXT, model TEXT, cli_version TEXT, session_id TEXT, sha TEXT,
  tokens_in INT, tokens_out INT, gpu_hours REAL, wall_seconds REAL,
  outcome TEXT NOT NULL, detail TEXT, same_vendor_override INT DEFAULT 0,
  gate_result TEXT, verdict TEXT, correction_class TEXT, job_isolation TEXT);
CREATE INDEX IF NOT EXISTS ix_records_run ON run_records(run_id, id);
"""

_META = (
    "vendor", "model", "cli_version", "session_id", "sha", "tokens_in", "tokens_out", "gpu_hours", "gate_result", "verdict",
    "job_isolation",
)  # fmt: skip


class RunRecords:
    def __init__(self, path: str, clock: Callable[[], float] = time.time):
        self.path = path
        self.clock = clock
        self.db = connect(path)
        self.db.executescript(RECORDS_SQL)
        # gate isolation 3.5: a runs database from before the column existed gains it
        if "job_isolation" not in {r["name"] for r in self.db.execute("PRAGMA table_info(run_records)")}:
            self.db.execute("ALTER TABLE run_records ADD COLUMN job_isolation TEXT")

    def append(
        self,
        *,
        run_id: str,
        agent: str,
        attempt: int,
        runner: str,
        outcome: str,
        wall_seconds: float,
        meta: dict[str, Any] | None = None,
        detail: str = "",
        same_vendor_override: bool = False,
    ) -> None:
        if outcome not in OUTCOMES:
            raise ValueError(f"unknown outcome class {outcome!r}")
        m = meta or {}
        self.db.execute(
            "INSERT INTO run_records(run_id,agent,attempt,ts,runner,vendor,model,cli_version,session_id,sha,"
            "tokens_in,tokens_out,gpu_hours,gate_result,verdict,job_isolation,wall_seconds,outcome,detail,"
            "same_vendor_override) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                agent,
                attempt,
                self.clock(),
                runner,
                *(m.get(k) for k in _META),
                round(wall_seconds, 3),
                outcome,
                detail,  # whole: the reason a call was refused, for whoever reads the record afterwards
                int(same_vendor_override),
            ),
        )

    def close(self):
        self.db.close()
