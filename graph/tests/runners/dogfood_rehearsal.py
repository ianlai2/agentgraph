"""The 8.3 dogfood graph with every claude call replayed: the rehearsal of the real docs run.

`graph serve --graph tests.runners.dogfood_rehearsal:rehearsal` (with DOGFOOD_WORKDIR set) runs what
the real run runs, through the same CLI, except the `claude` binary.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from agentgraph.examples.dogfood_graph import CHANGE, TEST, TEST_HINT, gate_argv
from agentgraph.examples.toy_ml_graph import build
from tests.runners.toy_rehearsal import act, replayed

EXAMPLE = """import asyncio

from agentgraph.core import Node, Orchestrator
from agentgraph.runners.scripted import ScriptedRunner


def ask(inp):
    return {"send": [{"to": "answerer", "content": "What is 6 x 7?"}]}


def answer(inp):
    return {"final": "42"}


nodes = [
    Node("asker", ScriptedRunner(ask, latency=(0, 0)), "Ask one question.", ["answerer"]),
    Node("answerer", ScriptedRunner(answer, latency=(0, 0)), "Answer it.", can_finish=True),
]


async def main():
    orc = Orchestrator(nodes, "mailbox.db")
    orc.start()
    run = orc.start_run("Find 6 x 7.", entry="asker")
    row = await orc.wait(run, timeout=30)
    await orc.stop()
    print(row["status"], row["result"])


asyncio.run(main())
"""

SECTION = f"""
## Writing your own graph

A graph is a list of `Node`s. Each node names an agent, its runner, its system prompt and who it may
message. This one runs without any CLI: `ScriptedRunner` agents answer from plain functions.

```python
{EXAMPLE}```
"""

TEST_FILE = """import re
import subprocess
import sys
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"


def example() -> str:
    text = README.read_text(encoding="utf-8")
    section = text[text.index("## Writing your own graph") :]
    return re.search(r"```python\\n(.*?)```", section, re.S).group(1)


def test_the_readme_graph_example_runs_to_its_end(tmp_path):
    p = subprocess.run([sys.executable, "-c", example()], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert p.stdout.split()[0] == "ungated" and p.stdout.split()[-1] == "42"  # no verifier in the example
"""


def script(readme: str) -> dict:
    return {
        "coordinator": [
            {
                "action": act(
                    "delegating", send=[("implementer", "Add the README section and its test, as the goal says.")]
                )
            },
            {"action": act("verified", final="Added 'Writing your own graph' with a tested example; see `handoff`.")},
        ],
        "implementer": [
            {
                "action": act("written", send=[("verifier", "Added the section and its test.")]),
                "write": {"graph/README.md": readme + SECTION, TEST: TEST_FILE},
            }
        ],
        "verifier": [
            {
                "action": act(
                    "checked",
                    send=[("coordinator", "pass: the example runs to its end and the test extracts it")],
                    artifacts=[("verdict", "pass: the example runs to its end and the test extracts it")],
                )
            }
        ],
    }


def rehearsal():
    workdir = Path(os.environ["DOGFOOD_WORKDIR"])
    readme = (workdir / "graph" / "README.md").read_text(encoding="utf-8")
    readme = readme.split("\n## Writing your own graph", 1)[0]  # replace the section if 8.3 already wrote it
    d = Path(tempfile.mkdtemp(prefix="dogfood-rehearsal-"))
    nodes = build(replayed(script(readme), d, TEST_HINT), gate_argv(), CHANGE, TEST_HINT)
    for n in nodes:
        n.workdir = str(workdir)
    return nodes
