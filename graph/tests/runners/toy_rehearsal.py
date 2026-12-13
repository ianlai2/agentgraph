"""The 8.2 graph with every claude call replayed by the fake CLI: the rehearsal of the real run.

`verify_graph.py --graph tests.runners.toy_rehearsal:rehearsal` runs exactly what the real run runs
(same topology, wrappers, prompts, worktrees, test gate and evidence), except the `claude` binary.
"""

from __future__ import annotations

import json
import sys
import tempfile
import uuid
from pathlib import Path

from agentgraph.examples.toy_ml_graph import TEST_COMMAND, build
from agentgraph.runners.headless import HeadlessRunner
from tests.runners.conftest import FIX, REPLAY

R2 = """

def r2_score(xs: list[float], ys: list[float], w: float, b: float) -> float:
    mean = sum(ys) / len(ys)
    total = sum((y - mean) ** 2 for y in ys)
    return 1.0 - mse(xs, ys, w, b) * len(ys) / total
"""

MARKER = "r2_score checked in the gate"  # the line the change's own test prints (gate wiring 4.1)

R2_TEST = f"""import unittest

from model import r2_score

XS = [0.0, 1.0, 2.0, 3.0, 4.0]
YS = [1.0, 3.0, 5.0, 7.0, 9.0]


class R2Test(unittest.TestCase):
    def test_perfect_fit_scores_one(self):
        self.assertAlmostEqual(r2_score(XS, YS, 2.0, 1.0), 1.0)
        print("{MARKER}")
"""

SOURCE = Path(__file__).resolve().parents[2] / "agentgraph" / "examples" / "toy_ml" / "model.py"


def act(notes="", send=(), artifacts=(), final=""):
    return {
        "notes": notes,
        "send": [{"to": t, "content": c} for t, c in send],
        "artifacts": [{"key": k, "content": c} for k, c in artifacts],
        "final": final,
    }


SCRIPT = {
    "coordinator": [
        {
            "action": act(
                "delegating", send=[("implementer", "Add r2_score(xs, ys, w, b) to model.py, with a unittest.")]
            )
        },
        {"action": act("verified", final="Added r2_score with a test; the verifier passed the commit in `handoff`.")},
    ],
    "implementer": [
        {
            "action": act("implemented", send=[("verifier", "Added r2_score to model.py and test_r2.py.")]),
            "write": {"model.py": SOURCE.read_text(encoding="utf-8") + R2, "test_r2.py": R2_TEST},
        }
    ],
    "verifier": [
        {
            "action": act(
                "checked",
                send=[("coordinator", "pass: gate green and r2_score is correct")],
                artifacts=[("verdict", "pass: gate green and r2_score is correct")],
            )
        }
    ],
}


def rehearsal(replay_run_1: bool = False, verifier_model: str = "sonnet"):
    d = Path(tempfile.mkdtemp(prefix="toy-rehearsal-"))
    script = dict(SCRIPT)
    if replay_run_1:
        # The first real run's opening move, verbatim: it messaged implementer and verifier at once (C23).
        first = json.loads((FIX / "claude" / "real_run1_coordinator.json").read_text(encoding="utf-8"))
        script["coordinator"] = [{"action": json.loads(first["result"])}, *SCRIPT["coordinator"]]
    return build(replayed(script, d, TEST_COMMAND, {"verifier": verifier_model}))


def replayed(script: dict, d: Path, test_command: str, models: dict[str, str] | None = None):
    """`make(agent, permission)` for build(): each agent is the real HeadlessRunner over the replay fake,
    which answers its n-th call with script[agent][n] (and writes that step's files first). Every agent
    is pinned to "sonnet", as in the real runs, unless `models` names another model for it."""
    template = json.loads((FIX / "claude" / "ok_action.json").read_text(encoding="utf-8"))

    def make(agent: str, permission: str) -> HeadlessRunner:
        seq = []
        for n, step in enumerate(script[agent]):
            reply = {
                **template,
                "result": json.dumps(step["action"]),
                "session_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"toy/{agent}/{n}")),
            }
            f = d / f"{agent}-{n}.json"
            f.write_text(json.dumps(reply), encoding="utf-8")
            seq.append({"stdout": str(f), "write": step.get("write")})
        sc = d / f"{agent}.json"
        sc.write_text(json.dumps({"seq": seq}), encoding="utf-8")
        exe = [sys.executable, str(REPLAY), str(sc), str(d / f"{agent}.calls.jsonl")]
        return HeadlessRunner(
            "claude-cli",
            (models or {}).get(agent, "sonnet"),
            permission,
            exe=exe,
            test_command=test_command,
            cli_version="2.1.340",
        )

    return make


def rehearsal_of_run_1():
    """Run 1's coordinator opening, replayed against today's graph: refused once, then the pipeline."""
    return rehearsal(replay_run_1=True)


def rehearsal_cross_vendor():
    """The same pipeline with the verifier pinned to another vendor's model, so its pass can count.
    Only the model name changes: the replay fake still stands in for the verifier's CLI."""
    return rehearsal(verifier_model="gpt-5")


def gate_e2e(gate=None):
    """Gate wiring 4.1: the cross-vendor rehearsal with the CLI's gate choice, for `scripts/gate_e2e.py`. Every
    agent works in the toy repository `AGENTGRAPH_E2E_WORKDIR` names, as `verify_graph.py --workdir` sets it;
    the verifier's gate runs the toy's tests with the gate's own interpreter. Each agent's prompts are logged
    under `AGENTGRAPH_E2E_CALLS`, so the script reads the gate report the verifier was shown."""
    import os

    d = Path(os.environ["AGENTGRAPH_E2E_CALLS"])  # where each agent's replayed calls (its prompts) are logged
    d.mkdir(exist_ok=True)
    nodes = build(replayed(SCRIPT, d, TEST_COMMAND, {"verifier": "gpt-5"}), gate=gate)
    for n in nodes:
        n.workdir = os.environ["AGENTGRAPH_E2E_WORKDIR"]
    return nodes
