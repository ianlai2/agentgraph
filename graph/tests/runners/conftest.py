"""Helpers: point a HeadlessRunner at the replay fake with a recorded scenario."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from agentgraph.core import AgentInput, RunContext
from agentgraph.runners.cli_specs import SPECS
from agentgraph.runners.headless import HeadlessRunner

TESTS = Path(__file__).resolve().parents[1]
FIX = TESTS / "fixtures" / "cli"
REPLAY = TESTS / "fakes" / "replay.py"


def scenario(tmp_path: Path, name: str = "sc", **sc) -> Path:
    for k in ("stdout", "stderr", "last_message"):
        if k in sc:
            sc[k] = str(FIX / sc[k])
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(sc))
    return p


def fake_runner(tmp_path: Path, cli: str, sc: Path, **kw) -> tuple[HeadlessRunner, Path]:
    log = tmp_path / "calls.jsonl"
    kw.setdefault("cli_version", SPECS[cli].pin)  # the replays stand in for the pinned release
    return HeadlessRunner(cli, exe=[sys.executable, str(REPLAY), str(sc), str(log)], **kw), log


def calls(log: Path) -> list[dict]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def inp(goal: str = "train a baseline", agent: str = "planner") -> AgentInput:
    return AgentInput("run1", goal, agent, "You plan.", [{"from": "user", "content": goal}], {}, ["coder"], True)


def ctx(tmp_path: Path, agent: str = "planner", **kw) -> RunContext:
    return RunContext("run1", agent, workdir=str(tmp_path), **kw)


from tests.core.conftest import make_orc  # noqa: E402, F401 - shared fixture
