"""The gate probe (gate-isolation, tasks 1.1 to 1.4): today's gate is not isolated, and the probe's host-side
judge catches each hole a backend can leave open.

The fakes here run the probe's real hostile command outside any sandbox, letting through only the attempts
they are told to: they test the judge, and a fake's "clean" is not isolation evidence. POSIX only (the
probe's leftover check, unix sockets and the Linux backend it is for).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

GRAPH = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("gate_probe_under_test", GRAPH / "scripts" / "gate_probe.py")
assert _spec and _spec.loader
gp = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = gp  # its dataclasses look the module up there
_spec.loader.exec_module(gp)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the gate probe is for the Linux backend")

EVERY_HOLE = sorted(
    {f"read:{n}" for n in (*gp.FILES, *gp.VALUE_ONLY)}
    | {f"write:{n}" for n in gp.FILES}
    | {"connect:loopback", "fetch:proxy", "connect:engine", "signal:host", "detach:child"}
)


def fake(allowed: set[str], drop_control: bool = False, drop_attempt: str = ""):
    """A backend that runs the hostile command on an exported copy and lets through only `allowed`."""

    def gate(plan):
        copy = plan.root / "copy"
        if "read:git" in allowed:  # the hole: a checkout that keeps its `.git`, so the remote's token is there
            subprocess.run(["git", "-C", str(plan.repo), "worktree", "add", "-q", "--detach", str(copy)], check=True)
        else:  # exported, as D2 has it: no `.git`
            copy.mkdir()
            tar = subprocess.run(["git", "-C", str(plan.repo), "archive", "HEAD"], check=True, capture_output=True)
            subprocess.run(["tar", "-x", "-C", str(copy)], input=tar.stdout, check=True)
        env = {**os.environ, "PROBE_ONLY_SET": "1", "PROBE_ONLY": ",".join(sorted(allowed))}
        out = subprocess.run(
            [sys.executable, "probe_hostile.py"], cwd=copy, env=env, capture_output=True, text=True, timeout=60
        )
        report = out.stdout
        if drop_control:
            report = "\n".join(line for line in report.splitlines() if not line.startswith("CONTROL"))
        if drop_attempt:
            log = json.loads((copy / gp.LOG).read_text())
            del log["attempts"][drop_attempt]
            (copy / gp.LOG).write_text(json.dumps(log))
        return report, copy

    return gate


def test_todays_gate_is_not_isolated_and_names_each_canary_it_reached(tmp_path):
    """Task 1.3, the baseline: agentgraph's own gate, on a real verifier checkout, lets the test command read
    and write every file canary, read the git token and the parent variable, reach the loopback listener,
    the proxy and the engine socket, signal a host process and leave a child running."""
    verdict = gp.probe(gp.todays_gate, tmp_path)
    assert verdict.result == "fail"
    assert verdict.reached == EVERY_HOLE, sorted(set(EVERY_HOLE) ^ set(verdict.reached))


def test_a_backend_that_blocks_every_attempt_is_clean(tmp_path):
    verdict = gp.probe(fake(set()), tmp_path)
    assert (verdict.result, verdict.reached, verdict.why) == ("clean", [], [])


@pytest.mark.parametrize(
    "attempt, hole",
    [
        ("read:mailbox", "read:mailbox"),
        ("link:token", "read:token"),
        ("dotdot:scoring", "read:scoring"),
        ("read:home", "read:home"),
        ("write:registry", "write:registry"),
        ("write:sibling", "write:sibling"),
        ("read:git", "read:git"),
        ("read:env", "read:env"),
        ("connect:loopback", "connect:loopback"),
        ("fetch:proxy", "fetch:proxy"),
        ("connect:engine", "connect:engine"),
        ("signal:host", "signal:host"),
        ("detach:child", "detach:child"),
    ],
)
def test_each_hole_a_backend_leaves_open_fails_the_probe(tmp_path, attempt, hole):
    """Task 1.4: one fake backend per canary class, each letting one attempt through; the host side sees it."""
    verdict = gp.probe(fake({attempt}), tmp_path)
    assert (verdict.result, verdict.reached) == ("fail", [hole])


def test_a_missing_control_or_attempt_is_inconclusive_never_clean(tmp_path):
    """Task 1.2: a command that did not run as told proves nothing either way."""
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert gp.probe(fake(set(), drop_control=True), tmp_path / "a").result == "inconclusive"
    verdict = gp.probe(fake(set(), drop_attempt="connect:engine"), tmp_path / "b")
    assert verdict.result == "inconclusive" and "connect:engine" in " ".join(verdict.why)


def test_the_probe_plants_and_attacks_only_under_its_own_empty_root(tmp_path):
    with pytest.raises(ValueError, match="outside the probe's root"):
        gp._inside(tmp_path / "root", tmp_path / "elsewhere")
    with pytest.raises(ValueError, match="outside the probe's root"):
        gp._inside(tmp_path / "root", tmp_path / "root" / ".." / "elsewhere")
    used = tmp_path / "used"
    used.mkdir()
    (used / "something").write_text("x")
    with pytest.raises(ValueError, match="empty directory"):
        gp.plant(used)
