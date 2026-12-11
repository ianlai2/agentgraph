from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[2]


def graph_cli(
    *args: str, db: Path | None = None, env: dict | None = None, timeout: float = 60
) -> subprocess.CompletedProcess[str]:
    e = {k: v for k, v in os.environ.items() if k != "AGENTGRAPH_GATE_BACKEND"} | (env or {})
    e.pop("AGENTGRAPH_ALLOW_SAME_VENDOR", None)
    if db is not None:
        e["AGENTGRAPH_DB"] = str(db)
    e["PYTHONPATH"] = str(GRAPH)
    return subprocess.run(
        [sys.executable, "-m", "agentgraph.cli", *args],
        capture_output=True,
        text=True,
        env=e,
        timeout=timeout,
        cwd=GRAPH,
    )


def rows(db: Path, sql: str, *args) -> list[dict]:
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def as_json(proc: subprocess.CompletedProcess[str]):
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)
