"""8.2 rehearsal: the toy coordinator -> implementer -> verifier graph, end to end through verify_graph,
with only the `claude` binary replaced by the replay fake."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from agentgraph.examples.toy_ml_graph import GOAL, SOURCE, prepare

GRAPH = Path(__file__).resolve().parents[2]
VERIFY = GRAPH / "scripts" / "verify_graph.py"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_the_toy_project_passes_its_own_tests():
    p = subprocess.run([sys.executable, "-m", "unittest"], cwd=SOURCE, capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr


def test_prepare_makes_a_fresh_repo_and_refuses_an_existing_dir(tmp_path):
    repo = prepare(tmp_path / "toy")
    assert git(repo, "log", "--format=%an %s") == "agentgraph toy_ml: initial"
    assert git(repo, "status", "--porcelain") == ""
    with pytest.raises(SystemExit):
        prepare(repo)


SAME_VENDOR_FAILS = {"verdict_recorded", "verdict_agrees_with_test_gate"}


@pytest.mark.parametrize(
    ("graph", "outcomes", "same_vendor"),
    [
        ("rehearsal", ["ok", "ok", "ok", "ok"], True),
        ("rehearsal_of_run_1", ["edge_violation", "ok", "ok", "ok", "ok"], True),
        ("rehearsal_cross_vendor", ["ok", "ok", "ok", "ok"], False),
    ],
)
def test_rehearsal_of_the_real_run(tmp_path, graph, outcomes, same_vendor):
    """The real runs pinned every agent to one vendor's model: replayed today, the verifier's pass is capped
    and the run ends inconclusive, never done. With the verifier on another vendor's model its gate still is
    not isolated (F2), so the run waits for the human gate, which verify-graph never answers (item E)."""
    repo = prepare(tmp_path / "toy")
    base = git(repo, "rev-parse", "main")
    out, raw = tmp_path / "ev.json", tmp_path / "raw"
    argv = [
        sys.executable, str(VERIFY), "--graph", f"tests.runners.toy_rehearsal:{graph}",
        "--workdir", str(repo), "--goal", GOAL, "--entry", "coordinator", "--allow-full",
        "--max-calls", "8", "--timeout", "90", "--stall-seconds", "1", "--retry-base", "0.01",
        "--raw-dir", str(raw), "--out", str(out),
    ] + (["--allow-same-vendor"] if same_vendor else [])  # fmt: skip
    p = subprocess.run(argv, cwd=tmp_path, capture_output=True, text=True, timeout=150)
    assert p.returncode == 1, p.stdout + p.stderr  # never `done` until a gate is isolated
    ev = json.loads(out.read_text(encoding="utf-8"))
    checks = {c["name"]: c["ok"] for c in ev["checks"]}
    names = [
        "run_done", "one_record_per_call", "nobody_answered_for_the_human", "tests_pass",
        "verifier_saw_the_handoff_sha", "verdict_recorded", "verdict_agrees_with_test_gate",
    ]  # fmt: skip
    assert checks == {n: n != "run_done" and not (same_vendor and n in SAME_VENDOR_FAILS) for n in names}
    run = ev["run"]
    agents = ["coordinator", "implementer", "verifier", "coordinator"]
    assert [r["agent"] for r in run["records"]] == ["coordinator"] * (len(outcomes) - 4) + agents
    assert [r["outcome"] for r in run["records"]] == outcomes
    if len(outcomes) > 4:  # the refused send names the edge, and the retry is told why
        assert "may not message 'verifier'" in run["records"][0]["detail"]
    handoff = json.loads(run["artifacts"]["handoff"]["content"])
    assert handoff["branch"] == "toy-change"
    ver = run["records"][-2]
    verdict = "inconclusive (same vendor)" if same_vendor else "pass"
    assert (ver["sha"], ver["gate_result"], ver["verdict"]) == (
        handoff["sha"],
        "inconclusive (gate not isolated)",
        verdict,
    )
    assert run["outcome"] == ("inconclusive" if same_vendor else "awaiting_acceptance")
    assert run["artifacts"]["verdict"]["content"].startswith(verdict)
    assert "def r2_score" in git(repo, "show", f"{handoff['sha']}:model.py")
    assert git(repo, "rev-parse", "main") == base, "the main checkout is untouched"
    assert len(list(raw.iterdir())) == len(outcomes)
    assert all(r["same_vendor_override"] == int(same_vendor) for r in run["records"])


def test_only_the_implementer_can_wake_the_verifier():
    """Regression from the first real run (C23): the coordinator messaged the verifier in parallel."""
    from agentgraph.examples.toy_ml_graph import build
    from agentgraph.runners.scripted import ScriptedRunner

    nodes = {n.name: n for n in build(lambda a, p: ScriptedRunner(lambda i: {}, latency=(0, 0)))}
    assert {n: node.can_message for n, node in nodes.items()} == {
        "coordinator": ["implementer"],
        "implementer": ["verifier"],
        "verifier": ["coordinator"],
    }
    assert nodes["verifier"].runner.requires == {"handoff": ["branch", "sha"]}  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("role", "needs"),
    [("coordinator", ["handoff", "verdict"]), ("verifier", ["handoff", "gate"]), ("implementer", [])],
)
def test_every_role_sees_in_full_the_artifacts_its_decision_depends_on(role, needs):
    """C24, for every role: the prompt inlines what the role's gate or verdict needs, even if no message names it."""
    from agentgraph.core import AgentInput, render_prompt
    from agentgraph.examples.toy_ml_graph import build
    from agentgraph.runners.scripted import ScriptedRunner

    nodes = {n.name: n for n in build(lambda a, p: ScriptedRunner(lambda i: {}, latency=(0, 0)))}
    board = {k: f"first line of {k}\n" + f"{k} detail line\n" * 40 for k in ("handoff", "gate", "verdict", "other")}
    node = nodes[role]
    inp = AgentInput(
        "r", "goal", role, node.system, [{"from": "x", "content": "go on"}], board, node.can_message, False
    )
    prompt = render_prompt(inp)
    for key in needs:
        assert board[key] in prompt, f"{role} does not see `{key}` in full"
    assert board["other"] not in prompt  # progressive disclosure still holds for everything else
