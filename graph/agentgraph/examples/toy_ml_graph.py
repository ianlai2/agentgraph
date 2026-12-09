"""Coordinator -> implementer -> verifier on the toy ML repo (terminal-runners task 8.2).

    python -m agentgraph.examples.toy_ml_graph prepare /tmp/toy     # copy + git init + first commit
    uv run python scripts/verify_graph.py --graph agentgraph.examples.toy_ml_graph:graph \
        --workdir /tmp/toy --goal "..." --entry coordinator --allow-same-vendor --max-calls 8 ...

Every agent runs `claude-cli:sonnet` unless TOY_<AGENT>=<runner spec> says otherwise (for example
TOY_VERIFIER=codex-cli:<model> for a cross-vendor verifier). The implementer works in a worktree on
branch `toy-change` and its changes are committed by code; the verifier gets a read-only checkout of
that commit, where code runs the tests first and shows the agent the result.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentgraph.core import Node
from agentgraph.runners.handoff import HANDOFF, VERDICT, ImplementerHandoff, VerifierHandoff

SOURCE = Path(__file__).parent / "toy_ml"
CHANGE = "toy-change"
TEST_COMMAND = "python -m unittest"
GOAL = (
    "Add a function r2_score(xs, ys, w, b) to model.py that returns the coefficient of determination of "
    "the line w*x+b on the data, with a unittest for it. All tests must pass with `python -m unittest`."
)

COORDINATOR = f"""You coordinate one small change to a Python project in your working directory.
On the goal: send the implementer precise instructions (what to add, where, and the test to add).
When the verifier reports: if its verdict starts with "pass", finish with a two-sentence summary that
names the commit in the `{HANDOFF}` artifact; if it starts with "fail", send the implementer the
verifier's findings once, and finish with the failure if it fails again. Never edit files yourself."""

IMPLEMENTER = f"""You implement the coordinator's instructions in your working directory, a git worktree.
Edit the files, then run `{TEST_COMMAND}` and fix failures. Do not commit: the orchestrator commits
your changes after you reply and hands the commit to the verifier. Reply by sending the verifier a
short note of what you changed."""

VERIFIER = f"""You verify one commit, checked out read-only in your working directory. The `gate`
artifact holds the output of `{TEST_COMMAND}`, already run on this checkout. Read the changed code
and the gate output. Reply with an artifact `{VERDICT}` whose content starts with "pass:" or "fail:"
followed by one sentence of reasons, and send the coordinator the same text. Do not edit files."""


def build(make: Callable[[str, str], Any], test_argv: list[str] | None = None) -> list[Node]:
    """The graph, given `make(agent, permission) -> runner`."""
    test_argv = test_argv or [sys.executable, "-m", "unittest"]
    return [
        Node(
            "coordinator", make("coordinator", "read-only"), COORDINATOR, ["implementer", "verifier"], can_finish=True
        ),
        Node(
            "implementer",
            ImplementerHandoff(make("implementer", "edit"), CHANGE),
            IMPLEMENTER,
            ["verifier", "coordinator"],
            role="implementer",
            permission="edit",
        ),
        Node(
            "verifier",
            VerifierHandoff(make("verifier", "read-only"), test_command=test_argv),
            VERIFIER,
            ["coordinator", "implementer"],
            role="verifier",
        ),
    ]


def graph() -> list[Node]:
    from agentgraph.runners.specs import make_runner, parse_spec

    specs = {
        a: os.environ.get(f"TOY_{a.upper()}", "claude-cli:sonnet") for a in ("coordinator", "implementer", "verifier")
    }
    for agent, spec in specs.items():
        parse_spec(agent, spec)
    timeout = float(os.environ.get("TOY_CALL_TIMEOUT", "300"))
    print("toy runners: " + ", ".join(f"{k}={v}" for k, v in specs.items()))

    def make(agent: str, permission: str):
        return make_runner(agent, specs[agent], permission, timeout=timeout, test_command=TEST_COMMAND)

    return build(make)


def prepare(dest: str | Path) -> Path:
    """Copy the toy project to `dest` (which must not exist) as a fresh git repo with one commit."""
    dest = Path(dest)
    if dest.exists():
        raise SystemExit(f"{dest} exists; pick a new directory")
    shutil.copytree(SOURCE, dest, ignore=shutil.ignore_patterns("__pycache__"))
    ident = ["-c", "user.name=agentgraph", "-c", "user.email=agentgraph@localhost"]
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], [*ident, "commit", "-qm", "toy_ml: initial"]):
        subprocess.run(["git", "-C", str(dest), *args], check=True, capture_output=True)
    return dest


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "prepare":
        print(prepare(sys.argv[2]))
    else:
        raise SystemExit("usage: python -m agentgraph.examples.toy_ml_graph prepare <new-dir>")
