"""Coordinator -> implementer -> verifier -> coordinator on the toy ML repo (terminal-runners task 8.2).

    python -m agentgraph.examples.toy_ml_graph prepare /tmp/toy     # copy + git init + first commit
    uv run python scripts/verify_graph.py --graph agentgraph.examples.toy_ml_graph:graph \
        --workdir /tmp/toy --goal "..." --entry coordinator --allow-same-vendor --allow-full --max-calls 8 ...

Every agent runs `claude-cli:sonnet` unless TOY_<AGENT>=<runner spec> says otherwise (for example
TOY_VERIFIER=codex-cli:<model> for a cross-vendor verifier). With every agent on one vendor's models,
`--allow-same-vendor` lets it start, but the verifier's pass counts only as "inconclusive (same vendor)"
and the run ends `inconclusive`, not `done`. The implementer works in a worktree on
branch `toy-change` and its changes are committed by code; the verifier gets a read-only checkout of
that commit, where code runs the tests first and shows the agent the result.

The topology is a strict pipeline, and the verifier cannot be messaged or called without a handoff
(`VerifierHandoff.requires`): the first real run woke it in parallel with the implementer (C23).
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
from agentgraph.runners.sandbox import GateChoice

SOURCE = Path(__file__).parent / "toy_ml"
CHANGE = "toy-change"
TEST_COMMAND = "python -m unittest"
GOAL = (
    "Add a function r2_score(xs, ys, w, b) to model.py that returns the coefficient of determination of "
    "the line w*x+b on the data, with a unittest for it. All tests must pass with `python -m unittest`."
)

PIPELINE = f"""The team is a fixed pipeline: coordinator -> implementer -> verifier -> coordinator.
The orchestrator (code, not an agent) commits the implementer's changes and writes the `{HANDOFF}`
artifact {{"branch", "sha"}} for the verifier; it is authoritative, so trust it."""

COORDINATOR = f"""{PIPELINE}
You coordinate one small change to a Python project in your working directory. Never edit files.
On the goal: send the implementer precise instructions (what to add, where, and the test to add).
You cannot message the verifier: it starts only once the implementer's work is committed.
When the verifier reports: if the `{VERDICT}` artifact starts with "pass", finish with a two-sentence summary that
names the commit in the `{HANDOFF}` artifact; if it starts with "fail", send the implementer the
verifier's findings once, and finish with the failure if it fails again."""

IMPLEMENTER_ = f"""{PIPELINE}
You implement the coordinator's instructions in your working directory, a git worktree.
Edit the files, then run `{{test}}` and fix failures. Do not commit and do not write the
`{HANDOFF}` artifact: the orchestrator does both after you reply. Reply by sending the verifier (the
only agent you can message) a short note of what you changed."""

VERIFIER_ = f"""{PIPELINE}
You verify one commit, checked out read-only in your working directory. The `gate`
artifact says whether agentgraph ran `{{test}}` on this checkout and, if it did, holds its
output. Read the changed code and the gate artifact. Judge the change only: whether the gate
is isolated is reported by the gate and is not a ground to fail the change.
Reply with an artifact `{VERDICT}` whose content starts with "pass:" or "fail:" followed by
one sentence of reasons, and send the coordinator the same text. Do not edit files."""
IMPLEMENTER, VERIFIER = IMPLEMENTER_.replace("{test}", TEST_COMMAND), VERIFIER_.replace("{test}", TEST_COMMAND)


def build(
    make: Callable[[str, str], Any],
    test_argv: list[str] | None = None,
    change: str = CHANGE,
    test_hint: str = TEST_COMMAND,
    gate: GateChoice | None = None,
) -> list[Node]:
    """The graph, given `make(agent, permission) -> runner`. `test_argv` is the verifier's gate;
    `test_hint` is the same command as the agents should run it; `gate` is the operator's gate choice
    (gate wiring D1), whose sandbox and kernel probe every verifier's test gate uses."""
    gate = gate or GateChoice()
    test_argv = test_argv or [gate.interpreter(), "-m", "unittest"]  # the gate's own Python (codex, row 2)
    return [
        Node("coordinator", make("coordinator", "read-only"), COORDINATOR, ["implementer"], can_finish=True),
        Node(
            "implementer",
            ImplementerHandoff(make("implementer", "edit"), change),
            IMPLEMENTER_.replace("{test}", test_hint),
            ["verifier"],
            role="implementer",
            permission="edit",
        ),
        Node(
            "verifier",
            VerifierHandoff(
                make("verifier", "read-only"),
                test_command=test_argv,
                change_id=change,
                sandbox=gate.sandbox(),
                kernel_probe=gate.probe(),
            ),
            VERIFIER_.replace("{test}", test_hint),
            ["coordinator"],
            role="verifier",
        ),
    ]


def graph(gate: GateChoice | None = None) -> list[Node]:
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

    return build(make, gate=gate)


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
