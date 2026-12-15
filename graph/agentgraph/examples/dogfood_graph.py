"""The same pipeline, run on a clone of this repo for one docs task (terminal-runners task 8.3).

    git clone <this repo> /tmp/dogfood
    DOGFOOD_WORKDIR=/tmp/dogfood uv run graph --db /tmp/dogfood-db/mailbox.db serve \
        --graph agentgraph.examples.dogfood_graph:graph --allow-same-vendor --allow-full --max-calls 12 --port 0
    uv run graph --db /tmp/dogfood-db/mailbox.db start --goal "$(python -m agentgraph.examples.dogfood_graph goal)" \
        --entry coordinator

Every agent runs `claude-cli:sonnet` unless DOGFOOD_<AGENT>=<runner spec> says otherwise; the vendor is
recorded and decides nothing. The verifier is the prover, and this graph gives it no proof checkers, so
its verdict is `failed` whatever the agent writes, and the run never ends `done`. The gate
runs the new test from the verifier's checkout, importing that checkout's agentgraph (POSIX `sh`).
"""

from __future__ import annotations

import os
import shlex
import sys

from agentgraph.core import Node

from .toy_ml_graph import build

CHANGE = "readme-own-graph"
TEST = "graph/tests/test_readme_graph.py"
TEST_HINT = f"python -m pytest -q {TEST}"
GOAL = (
    "Add a section 'Writing your own graph' to graph/README.md: two or three sentences, then one complete "
    "```python example that defines a two-node graph whose agents are ScriptedRunner instances (no CLI, no "
    "network), runs it with Orchestrator until the run is done, and prints the result. Add "
    f"{TEST} that extracts that example from README.md (the first ```python block after the section "
    "heading), executes it in a temporary directory, and asserts the run ends done. Use only public names "
    f"from agentgraph.core and agentgraph.runners. `{TEST_HINT}` must pass."
)


def gate_argv() -> list[str]:
    """Run the new test in the checkout, with the checkout's own agentgraph first on the path."""
    py = shlex.quote(sys.executable)
    return ["sh", "-c", f"PYTHONPATH=graph exec {py} -m pytest -q -p no:cacheprovider {TEST}"]


def graph() -> list[Node]:
    from agentgraph.runners.specs import make_runner, parse_spec

    workdir = os.environ.get("DOGFOOD_WORKDIR")
    if not workdir:
        raise SystemExit("set DOGFOOD_WORKDIR to a clone of this repo")
    specs = {
        a: os.environ.get(f"DOGFOOD_{a.upper()}", "claude-cli:sonnet")
        for a in ("coordinator", "implementer", "verifier")
    }
    for agent, spec in specs.items():
        parse_spec(agent, spec)
    timeout = float(os.environ.get("DOGFOOD_CALL_TIMEOUT", "300"))
    print("dogfood runners: " + ", ".join(f"{k}={v}" for k, v in specs.items()), file=sys.stderr)

    def make(agent: str, permission: str):
        return make_runner(agent, specs[agent], permission, timeout=timeout, test_command=TEST_HINT)

    nodes = build(make, gate_argv(), CHANGE, TEST_HINT)
    for n in nodes:
        n.workdir = workdir
    return nodes


if __name__ == "__main__":
    if sys.argv[1:] == ["goal"]:
        print(GOAL)
    else:
        raise SystemExit("usage: python -m agentgraph.examples.dogfood_graph goal")
