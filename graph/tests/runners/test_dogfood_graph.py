"""8.3 rehearsal: the dogfood docs task on a small clone, end to end, with the replay fake for `claude`."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agentgraph.examples.dogfood_graph import GOAL, TEST

GRAPH = Path(__file__).resolve().parents[2]
VERIFY = GRAPH / "scripts" / "verify_graph.py"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="the dogfood gate runs through sh")


def git(repo: Path, *args: str) -> str:
    ident = ["-c", "user.name=t", "-c", "user.email=t@localhost"]
    return subprocess.run(["git", "-C", str(repo), *ident, *args], capture_output=True, text=True, check=True).stdout


def clone(tmp_path: Path) -> Path:
    """A stand-in for a clone of this repo: graph/README.md and the agentgraph package, committed."""
    repo = tmp_path / "clone"
    (repo / "graph").mkdir(parents=True)
    shutil.copy(GRAPH / "README.md", repo / "graph" / "README.md")
    shutil.copytree(GRAPH / "agentgraph", repo / "graph" / "agentgraph", ignore=shutil.ignore_patterns("__pycache__"))
    (repo / ".gitignore").write_text(".worktrees/\n__pycache__/\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    return repo


def test_the_dogfood_graph_needs_a_clone(monkeypatch):
    from agentgraph.examples.dogfood_graph import graph

    monkeypatch.delenv("DOGFOOD_WORKDIR", raising=False)
    # The refusal must come first, whatever CLIs this machine has: a graph built past it fails here by
    # assertion, on whatever it raised next (no CLI on PATH, say) or on not raising at all.
    try:
        graph()
    except (Exception, SystemExit) as e:  # noqa: BLE001 - which one it was is the assertion
        refused = e
    else:
        pytest.fail("the dogfood graph was built with no DOGFOOD_WORKDIR")
    assert isinstance(refused, SystemExit) and "DOGFOOD_WORKDIR" in str(refused), (
        f"the graph got past the missing clone to {type(refused).__name__}"
    )


def test_rehearsal_of_the_dogfood_run(tmp_path):
    """The real docs run pinned every agent to one vendor's model with --allow-same-vendor. Replayed today,
    everything up to the verdict is the same, but the graph gives its prover no proof checkers, so the verdict is
    `failed` whatever the agent wrote, the coordinator's final is refused, and the run never ends done."""
    repo = clone(tmp_path)
    out = tmp_path / "ev.json"
    argv = [
        sys.executable, str(VERIFY), "--graph", "tests.runners.dogfood_rehearsal:rehearsal",
        "--goal", GOAL, "--entry", "coordinator", "--allow-same-vendor", "--allow-full", "--max-calls", "12",
        "--timeout", "120", "--stall-seconds", "1", "--retry-base", "0.01", "--out", str(out),
    ]  # fmt: skip
    env = {**os.environ, "DOGFOOD_WORKDIR": str(repo)}
    p = subprocess.run(argv, cwd=GRAPH, env=env, capture_output=True, text=True, timeout=200)
    run = json.loads(out.read_text(encoding="utf-8"))["run"]
    gate = [e["detail"] for e in run["trace"] if e["kind"] == "error"] + [str(run["artifacts"].get("verdict"))]
    assert p.returncode == 1, p.stdout + p.stderr + "\n".join(gate)
    failed = {c["name"] for c in json.loads(out.read_text(encoding="utf-8"))["checks"] if not c["ok"]}
    assert failed == {"run_done", "verdict_proved"}, gate
    assert run["outcome"] == "dead_lettered", (run.get("result"), gate)
    assert "the latest verdict is 'failed', not 'proved'" in (run.get("result") or ""), gate
    got = [(r["agent"], r["outcome"]) for r in run["records"]]
    assert got[:3] == [("coordinator", "ok"), ("implementer", "ok"), ("verifier", "ok")]
    assert set(got[3:]) == {("coordinator", "invalid_action")}, got
    ver = run["records"][2]
    assert (ver["gate_result"], ver["verdict"]) == ("inconclusive (gate not isolated)", "failed")
    sha = json.loads(run["artifacts"]["handoff"]["content"])["sha"]
    assert "## Writing your own graph" in git(repo, "show", f"{sha}:graph/README.md")
    assert "def test_the_readme_graph_example_runs_to_its_end" in git(repo, "show", f"{sha}:{TEST}")
