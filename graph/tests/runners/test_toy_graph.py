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


def test_the_bundled_graphs_take_the_gate_choice_for_every_verifier(monkeypatch, tmp_path):
    """Gate wiring 2.3: every bundled graph's callable takes `gate`, and each verifier it builds runs its test
    gate in the choice's sandbox with the choice's kernel probe; with no choice, the host gate as before."""
    import inspect

    from agentgraph.cli import GRAPHS
    from agentgraph.examples import dogfood_graph, toy_ml_graph
    from agentgraph.runners import kernel_probe
    from agentgraph.runners.handoff import VerifierHandoff
    from agentgraph.runners.sandbox import GateChoice, HostSandbox, PodmanSandbox
    from agentgraph.runners.scripted import ScriptedRunner

    def make(agent, permission):
        return ScriptedRunner(lambda i: {"final": "done"}, latency=(0, 0))

    def verifiers(nodes):
        return [n.runner for n in nodes if isinstance(n.runner, VerifierHandoff)]

    callables = [toy_ml_graph.graph, dogfood_graph.graph]
    for spec in GRAPHS.values():
        mod, _, fn = spec.partition(":")
        callables.append(getattr(__import__(mod, fromlist=[fn]), fn))
    assert all("gate" in inspect.signature(fn).parameters for fn in callables), callables
    (pod,) = verifiers(toy_ml_graph.build(make, gate=GateChoice("podman")))
    assert isinstance(pod.sandbox, PodmanSandbox) and pod.kernel_probe is kernel_probe.run
    (host,) = verifiers(toy_ml_graph.build(make))
    assert isinstance(host.sandbox, HostSandbox) and host.kernel_probe is None
    monkeypatch.setenv("DOGFOOD_WORKDIR", str(tmp_path))
    monkeypatch.setattr(
        "agentgraph.runners.specs.make_runner", lambda agent, spec, permission, **kw: make(agent, permission)
    )
    (dog,) = verifiers(dogfood_graph.graph(gate=GateChoice("podman")))
    assert isinstance(dog.sandbox, PodmanSandbox) and dog.kernel_probe is kernel_probe.run


def test_a_podman_gate_command_names_the_images_interpreter_never_the_hosts(monkeypatch, tmp_path):
    """Codex review of b19356b, row 2: the bundled graphs put the host interpreter's absolute path in the gate
    command, and inside the podman image that path does not exist. A podman gate's command names the image's
    interpreter (`python`, on the image's PATH, where the cache's venv comes first); the host gate keeps the
    host's. CI's gate-probe job runs the toy's own command in the image (`.github/workflows/gate-probe.yml`)."""
    import shlex

    from agentgraph.examples import dogfood_graph, toy_ml_graph
    from agentgraph.runners.handoff import VerifierHandoff
    from agentgraph.runners.sandbox import GateChoice
    from agentgraph.runners.scripted import ScriptedRunner

    def make(agent, permission):
        return ScriptedRunner(lambda i: {"final": "done"}, latency=(0, 0))

    def command(nodes) -> list[str]:
        (verifier,) = [n.runner for n in nodes if isinstance(n.runner, VerifierHandoff)]
        assert verifier.test_command is not None
        return verifier.test_command

    assert command(toy_ml_graph.build(make, gate=GateChoice("podman"))) == ["python", "-m", "unittest"]
    assert command(toy_ml_graph.build(make)) == [sys.executable, "-m", "unittest"]
    monkeypatch.setenv("DOGFOOD_WORKDIR", str(tmp_path))
    monkeypatch.setattr(
        "agentgraph.runners.specs.make_runner", lambda agent, spec, permission, **kw: make(agent, permission)
    )
    pod = command(dogfood_graph.graph(gate=GateChoice("podman")))
    assert sys.executable not in " ".join(pod) and "exec python -m pytest" in pod[-1], pod
    assert f"exec {shlex.quote(sys.executable)} -m pytest" in command(dogfood_graph.graph())[-1]


def test_the_toy_verifier_is_told_what_the_gate_artifact_holds_and_that_isolation_is_not_its_to_judge():
    """Steering, after gate wiring group 1: the verifier's instructions are true after a probe that stopped
    the test command, and carry the owner's rule that the verifier judges the change only."""
    from agentgraph.examples.toy_ml_graph import VERIFIER

    assert "already run" not in VERIFIER
    assert "The `gate` artifact says whether agentgraph ran `" in " ".join(
        VERIFIER.split()
    ) and "on this checkout and, if it did, holds its output." in " ".join(VERIFIER.split()), VERIFIER
    assert (
        "Judge the change only: whether the gate is isolated is reported by the gate and is not a ground to fail "
        "the change." in " ".join(VERIFIER.split())
    ), VERIFIER
