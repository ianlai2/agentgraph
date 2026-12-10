"""Gate isolation 2.2: the sandbox a test gate runs agent-written code in, behind one interface."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from agentgraph.core.orchestrator import ISOLATED_GATES
from agentgraph.core.types import RunContext
from agentgraph.runners.handoff import VerifierHandoff
from agentgraph.runners.procs import ProcResult
from agentgraph.runners.sandbox import GateSandbox, HostSandbox, Identity

PY = sys.executable


class _Inner:
    vendor = "openai"


class _Recording:
    """A sandbox that records what it was asked to run and answers with a fixed result."""

    def __init__(self, result: ProcResult):
        self.result, self.calls = result, []

    def identity(self) -> Identity:
        return Identity("recording", "1", "test")

    def run(self, command, checkout_copy, *, timeout, cap, cancelled):
        self.calls.append((list(command), Path(checkout_copy), timeout, cap))
        return self.result


def test_the_host_sandbox_runs_in_the_copy_with_a_throwaway_home(tmp_path):
    """Today's gate, behind the interface: the command runs in the checkout copy, with a home that is not
    yours and is gone once it ends."""
    copy = tmp_path / "copy"
    copy.mkdir()
    code = "import os, pathlib; pathlib.Path('out').write_text(os.environ['HOME']); print('ran')"
    box: GateSandbox = HostSandbox()
    r = box.run([PY, "-c", code], copy, timeout=60, cap=64 * 1024, cancelled=lambda: False)
    assert r.returncode == 0 and "ran" in r.stdout
    home = Path((copy / "out").read_text())
    assert home != Path.home() and not home.exists(), "the gate's home was not a throwaway"


def test_the_host_sandbox_names_itself_and_is_never_isolated():
    """D4: an entry names a backend's identity; the host backend's identity is never one."""
    ident = HostSandbox().identity()
    assert ident.backend == "host" and ident.os == f"{platform.system()} {platform.release()}"
    assert ident.key() not in ISOLATED_GATES


def test_the_verifier_runs_its_gate_through_its_sandbox(tmp_path):
    """D5: the gate's code runs only through the sandbox the verifier was given, with the gate's limits."""
    box = _Recording(ProcResult(0, "all passed\n", "", 0.1))
    ver = VerifierHandoff(_Inner(), [PY, "-m", "pytest"], 120.0, change_id="gate-isolation", sandbox=box)
    ctx = RunContext("r", "verifier", 1, str(tmp_path), state_dir=str(tmp_path / "state"))
    verdict, code, report = ver._gate(tmp_path, ctx)
    assert box.calls == [([PY, "-m", "pytest"], tmp_path, 120.0, 64 * 1024)]
    assert (verdict, code) == ("pass", "0") and "all passed" in report


def test_a_verifier_given_no_sandbox_uses_the_host():
    ver = VerifierHandoff(_Inner(), ["true"], change_id="gate-isolation")
    assert isinstance(ver.sandbox, HostSandbox)
