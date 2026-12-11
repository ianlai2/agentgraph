"""Graph definitions used by the CLI tests (`--graph tests.cli.graphs:<name>`)."""

import sys

from agentgraph.core import Node
from agentgraph.runners.headless import HeadlessRunner
from agentgraph.runners.scripted import ScriptedRunner
from tests.runners.conftest import FIX, REPLAY


def headless_graph():
    sc = FIX.parent.parent / "cli" / "graphs-scenario.json"
    planner = HeadlessRunner(
        "claude-cli", "sonnet", "edit", exe=[sys.executable, str(REPLAY), str(sc), "calls.jsonl"], cli_version="2.1.340"
    )
    coder = ScriptedRunner(lambda i: {"final": "done"}, latency=(0, 0))
    return [
        Node("planner", planner, "Plan.", ["coder"], permission="edit"),
        Node("coder", coder, "Code.", can_finish=True),
    ]


def chatty_graph():
    """Like live_graph, prints while it is built; that must not corrupt `--json` output."""
    print("live runners: planner=claude-cli:opus")
    return headless_graph()


def gated_graph(gate=None):
    """Gate wiring 2.3: a graph that takes the CLI's gate choice says what it got (stdout goes to stderr)."""
    print(f"gate choice: {gate.backend} {gate.cache}" if gate is not None else "gate choice: none")
    return headless_graph()
