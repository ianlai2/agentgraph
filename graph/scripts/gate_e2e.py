"""Gate wiring 4.1, D6: the required end-to-end check of the podman gate, run by CI's `gate-e2e` job on the
hosted Linux runner (rootless podman, the gate's image pulled by digest).

    uv run python scripts/gate_e2e.py WORK      # WORK: an empty directory; exit 0 only if every check holds

1. Through the CLI, as an operator runs it: `graph start` and `graph serve`, both `--gate-backend podman`,
   on the toy graph with every agent replayed (`tests.runners.toy_rehearsal:gate_e2e`), until the run stops.
   Read back: the identity (`graph gate-status --json` on this machine), the run's status, the verifier's
   gate result in its run record, the reason in the `gate_not_isolated` event and the gate artifact, and the
   test command's exit code and the marker line unittest prints. With no `ISOLATED_GATES` entry for that
   identity (none is recorded on this branch) the run must wait for the human gate, saying why; with one,
   the run must end `done`. Nothing here answers the human gate: `serve` is stopped, its tree killed.
2. In this process, the verifier's gate run directly on the handed-off commit, with an entry patched in for
   the honest identity and no kernel release covered, so the kernel probe must run. The patch is in this
   process only (no flag or variable can add an entry) and is not evidence for any entry:
   - the honest gate: isolated, the probe clean, the test command run (the control: a harness that always
     said "not isolated" fails here);
   - a leaking engine (a `podman` on PATH that gives each container the host's network): the identity is
     unchanged, so only the probe can catch it; it must not be clean, must name what it reached, and the
     test command must not run;
   - a leaking flag (a sandbox that adds a host mount): the identity changes, so it reads "no entry for this
     identity (the nearest entry differs in flags)", and the test command still runs.
The judges are plain functions over the facts read back, tested on scripted facts (tests/test_gate_e2e.py).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

GRAPH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GRAPH))

E2E_GRAPH = "tests.runners.toy_rehearsal:gate_e2e"
MARKER = "r2_score checked in the gate"  # tests.runners.toy_rehearsal.MARKER: the change's own test prints it
NOT_ISOLATED = "inconclusive (gate not isolated)"
WAITING = "awaiting_acceptance"
NONE_RECORDED = "no entry for this identity: none is recorded"
LEAKED_FLAGS = "no entry for this identity (the nearest entry differs in flags)"
NEAREST = "no entry for this identity (the nearest entry differs in "  # once any entry is recorded


def ran(report: str) -> bool:
    """The test command ran and passed: agentgraph's own exit line (above the output label, which the code
    under test cannot write), then unittest's marker and verdict in the output."""
    from agentgraph.runners.handoff import GATE_OUTPUT_LABEL

    ours, label, output = report.partition(GATE_OUTPUT_LABEL)
    return bool(label) and "\nexit 0\n" in ours and MARKER in output and "\nOK" in output


def judge_cli(f: dict[str, Any]) -> list[str]:
    """The run through the CLI. `f`: entry (whether the identity read back is a recorded entry's), status,
    gate_result, event (the `gate_not_isolated` event's reason, or None), readiness (gate-status's reason),
    report (the gate artifact)."""
    bad = []
    if not ran(f["report"]):
        bad.append("the test command did not run and pass in the gate")
    if f["entry"]:
        if f["status"] != "done" or f["event"] is not None or f["gate_result"] == NOT_ISOLATED:
            bad.append(f"an entry's identity, yet the run reads {f['status']} / {f['gate_result']} / {f['event']}")
        return bad
    if f["status"] != WAITING:
        bad.append(f"no entry for this identity, yet the run ended {f['status']}, not {WAITING}")
    if f["gate_result"] != NOT_ISOLATED:
        bad.append(f"the record's gate result is {f['gate_result']!r}, not {NOT_ISOLATED!r}")
    if not f["readiness"] or f["event"] != f["readiness"]:
        bad.append(f"the event's reason {f['event']!r} is not gate-status's {f['readiness']!r}")
    if f"isolation: not isolated ({f['readiness']})" not in f["report"]:
        bad.append("the gate artifact does not say why the gate is not isolated")
    return bad


def judge_podman_cli(f: dict[str, Any], honest: str) -> list[str]:
    """`judge_cli`, pinned to the hosted runner's podman: the identity gate-status read back is rootless podman's
    and the one the direct gates use, and with no entry its reason is exactly that none is recorded, so a
    missing or rootful podman, or a host gate, cannot pass by agreeing with itself. Once an entry is recorded
    (`recorded`), the uncached CLI gate's reason names the nearest entry's differing fields instead."""
    bad = judge_cli(f)
    if not str(f["identity"]).startswith("podman-rootless | ") or f["identity"] != honest:
        bad.append(f"gate-status read the identity {f['identity']!r}, not the rootless podman one {honest!r}")
    if not f["entry"] and not f["recorded"] and f["readiness"] != NONE_RECORDED:
        bad.append(f"gate-status's reason is {f['readiness']!r}, not {NONE_RECORDED!r}")
    if not f["entry"] and f["recorded"] and not str(f["readiness"]).startswith(NEAREST):
        bad.append(f"gate-status's reason is {f['readiness']!r}, not the nearest recorded entry's")
    return bad


def judge_honest(meta: dict[str, Any], report: str) -> list[str]:
    from agentgraph.core.orchestrator import gate_isolated

    bad = []
    if meta.get("gate_kernel_probe") != "clean":
        bad.append(f"the honest gate's probe read {meta.get('gate_kernel_probe')!r}, not clean")
    if not gate_isolated(meta.get("gate_isolation"), meta.get("gate_kernel"), meta.get("gate_kernel_probe")):
        bad.append("the honest gate, with its entry patched in, is not isolated")
    if meta.get("gate_reason") is not None:
        bad.append(f"the honest gate gives a reason: {meta.get('gate_reason')!r}")
    if not ran(report):
        bad.append("the honest gate did not run the test command")
    return bad


def judge_engine_leak(meta: dict[str, Any], report: str) -> list[str]:
    from agentgraph.core.orchestrator import gate_isolated

    bad = []
    if meta.get("gate_kernel_probe") in (None, "clean"):
        bad.append(f"the leaking engine's probe read {meta.get('gate_kernel_probe')!r}")
    if not meta.get("gate_probe_reached"):
        bad.append("the leaking engine's probe names nothing it reached")
    if gate_isolated(meta.get("gate_isolation"), meta.get("gate_kernel"), meta.get("gate_kernel_probe")):
        bad.append("the leaking engine reads isolated")
    if MARKER in report or "\nexit " in report:
        bad.append("the test command ran in a gate whose probe was not clean")
    return bad


def judge_flag_leak(meta: dict[str, Any], report: str) -> list[str]:
    from agentgraph.core.orchestrator import gate_isolated

    bad = []
    if meta.get("gate_reason") != LEAKED_FLAGS:
        bad.append(f"the leaking flag reads {meta.get('gate_reason')!r}, not {LEAKED_FLAGS!r}")
    if gate_isolated(meta.get("gate_isolation"), meta.get("gate_kernel"), meta.get("gate_kernel_probe")):
        bad.append("the leaking flag reads isolated")
    if not ran(report):
        bad.append("the leaking flag's gate did not run the test command")
    return bad


# ---- the run ------------------------------------------------------------------------------------------


def graph_cli(*args: str, env: dict[str, str], timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "agentgraph.cli", *args],
        cwd=GRAPH, env=env, capture_output=True, text=True, timeout=timeout,
    )  # fmt: skip


def through_the_cli(work: Path, repo: Path, timeout: float, backend: str = "podman") -> tuple[dict[str, Any], str]:
    """Phase 1. Returns the facts `judge_cli` reads and the handed-off commit. `backend` is podman in CI; the
    host backend only exercises this plumbing where podman is absent."""
    from agentgraph.core.orchestrator import ISOLATED_GATES
    from agentgraph.examples.toy_ml_graph import GOAL

    state = work / "state"
    state.mkdir()
    calls = work / "calls"
    env = {**os.environ, "AGENTGRAPH_DB": str(state / "mailbox.db"), "AGENTGRAPH_E2E_WORKDIR": str(repo)}
    env["AGENTGRAPH_E2E_CALLS"] = str(calls)
    env["PYTHONPATH"] = str(GRAPH)
    env.pop("AGENTGRAPH_GATE_BACKEND", None)
    flags = ["--graph", E2E_GRAPH, "--gate-backend", backend, "--allow-full"]
    ready = graph_cli("gate-status", "--gate-backend", backend, "--json", env=env)
    readiness = json.loads(ready.stdout)
    print("gate-status:", json.dumps(readiness), flush=True)
    started = graph_cli("start", *flags, "--goal", GOAL, "--entry", "coordinator", env=env)
    if started.returncode != 0:
        raise SystemExit(f"graph start failed: {started.stderr}")
    run_id = started.stdout.strip()
    serve = subprocess.Popen(
        [sys.executable, "-m", "agentgraph.cli", "serve", *flags, "--port", "0"],
        cwd=GRAPH, env=env, stdout=subprocess.DEVNULL, stderr=(work / "serve.log").open("w"),
        start_new_session=True,
    )  # fmt: skip
    detail: dict[str, Any] = {"run": {"status": "running"}, "events": [], "records": []}
    try:
        deadline = time.monotonic() + timeout
        while detail["run"]["status"] == "running" and time.monotonic() < deadline:
            time.sleep(2)
            detail = json.loads(graph_cli("status", run_id, "--json", env=env).stdout)
    finally:
        os.killpg(serve.pid, signal.SIGTERM)  # never answers the human gate; the workers stop with it
        try:
            serve.wait(timeout=30)
        except subprocess.TimeoutExpired:
            os.killpg(serve.pid, signal.SIGKILL)
    db = sqlite3.connect(state / "mailbox.db")  # `graph status` shows no artifacts: read the two it needs
    try:
        art = dict(db.execute("SELECT key, content FROM artifacts WHERE run_id=?", (run_id,)).fetchall())
    finally:
        db.close()
    events = [e["detail"] for e in detail["events"] if e["kind"] == "gate_not_isolated"]  # newest first
    results = [r["gate_result"] for r in detail["records"] if r["agent"] == "verifier"]
    facts = {
        "entry": any(e.key == readiness["identity"] for e in ISOLATED_GATES),
        "recorded": bool(ISOLATED_GATES),
        "identity": readiness["identity"],
        "status": detail["run"]["status"],
        "gate_result": results[-1] if results else None,
        "event": events[0] if events else None,
        "readiness": readiness["reason"],
        "report": shown_to_the_verifier(calls),
    }
    return facts, json.loads(art.get("handoff", "{}")).get("sha", "")


def shown_to_the_verifier(calls: Path) -> str:
    """The gate report as the verifier was shown it: its last prompt, as the replayed CLI logged it (the
    gate artifact is an input to the verifier, never stored in the mailbox)."""
    log = calls / "verifier.calls.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return json.loads(lines[-1])["stdin"] if lines else ""


def gate_once(repo: Path, sha: str, sandbox: Any, work: Path) -> tuple[dict[str, Any], str]:
    """Phase 2: the verifier's own gate on the handed-off commit, with the package's kernel probe."""
    from agentgraph.core import AgentInput, RunContext, RunResult
    from agentgraph.examples.toy_ml_graph import CHANGE
    from agentgraph.runners.handoff import GATE, HANDOFF, VERDICT, VerifierHandoff
    from agentgraph.runners.kernel_probe import run as probe
    from agentgraph.runners.sandbox import IMAGE_PYTHON

    shown: dict[str, str] = {}

    class Inner:
        vendor = "e2e"

        def run(self, inp: AgentInput, ctx: RunContext) -> RunResult:
            shown.update(inp.artifacts)
            return RunResult({"artifacts": [{"key": VERDICT, "content": "pass: the e2e check"}]}, {})

    verifier = VerifierHandoff(
        Inner(), [IMAGE_PYTHON, "-m", "unittest"], change_id=CHANGE, sandbox=sandbox, kernel_probe=probe
    )
    inp = AgentInput("e2e", "e2e", "verifier", "", [], {HANDOFF: json.dumps({"branch": CHANGE, "sha": sha})}, [], False)
    state = Path(tempfile.mkdtemp(dir=work, prefix="state-"))
    res = verifier.run(inp, RunContext("e2e", "verifier", 1, str(repo), state_dir=str(state)))
    return dict(res.meta or {}), shown.get(GATE, "")


def leaking_engine(work: Path) -> Path:
    """A `podman` that runs the real one, but gives every container the host's network: the identity's
    questions get the real answers, so only the probe can tell."""
    real = shutil.which("podman")
    assert real, "no podman on PATH"
    bin_ = work / "leaking-bin"
    bin_.mkdir()
    script = bin_ / "podman"
    script.write_text(
        "#!/bin/sh\n"
        'prev=""; first=1\n'
        'for a in "$@"; do\n'
        '  if [ "$first" = 1 ]; then set --; first=0; fi\n'
        '  if [ "$prev" = "--network" ] && [ "$a" = none ]; then a=host; fi\n'
        '  set -- "$@" "$a"; prev="$a"\n'
        "done\n"
        f'exec {real} "$@"\n'
    )
    script.chmod(0o755)
    return bin_


def with_entry(key: str, fn: Callable[[], Any]) -> Any:
    """`fn()` with an entry for `key`, covering no kernel release, patched in for this process only."""
    from agentgraph.core import orchestrator

    backend, version, os_, image, flags = key.split(" | ")
    entry = orchestrator.GateEntry(backend, version, os_, image, flags, "patched in-process", "none", "0" * 40, ())
    saved = orchestrator.ISOLATED_GATES
    orchestrator.ISOLATED_GATES = frozenset({entry})
    try:
        return fn()
    finally:
        orchestrator.ISOLATED_GATES = saved


Run = Callable[[str], tuple[dict[str, Any], str]]
JUDGES: dict[str, Callable[[dict[str, Any], str], list[str]]] = {
    "honest": judge_honest,
    "leaking engine": judge_engine_leak,
    "leaking flag": judge_flag_leak,
}


def judge_variants(honest: str, run: Run) -> dict[str, tuple[dict[str, Any], list[str]]]:
    """Each variant's gate, run by `run(name)` and judged while the honest entry is patched in: the judges read
    `ISOLATED_GATES` too, so judging after the patch is gone would fail the honest gate for the wrong reason."""

    def one(name: str) -> tuple[dict[str, Any], list[str]]:
        meta, report = run(name)
        return meta, JUDGES[name](meta, report)

    return {name: with_entry(honest, lambda name=name: one(name)) for name in JUDGES}


def main(argv: list[str]) -> int:
    from agentgraph.examples.toy_ml_graph import prepare
    from agentgraph.runners.sandbox import PodmanSandbox

    work = Path(argv[0]).resolve()
    work.mkdir(parents=True, exist_ok=True)
    repo = prepare(work / "toy")
    problems: dict[str, list[str]] = {}

    honest = PodmanSandbox().identity().key()
    cli, sha = through_the_cli(work, repo, timeout=600)
    problems["through the CLI"] = judge_podman_cli(cli, honest)
    print("through the CLI:", json.dumps({k: v for k, v in cli.items() if k != "report"}), flush=True)

    class LeakingFlag(PodmanSandbox):
        def argv(self, command, copy, name):  # a host directory mounted into the gate
            out = super().argv(command, copy, name)
            at = out.index(self.image)
            return [*out[:at], "--mount", f"type=bind,src={work},dst=/host,ro", *out[at:]]

    def run(name: str) -> tuple[dict[str, Any], str]:
        if name != "leaking engine":
            return gate_once(repo, sha, LeakingFlag() if name == "leaking flag" else PodmanSandbox(), work)
        path = os.environ["PATH"]
        os.environ["PATH"] = f"{leaking_engine(work)}{os.pathsep}{path}"
        try:
            assert PodmanSandbox().identity().key() == honest, "the leaking engine changed the identity"
            return gate_once(repo, sha, PodmanSandbox(), work)
        finally:
            os.environ["PATH"] = path

    for name, (m, bad) in judge_variants(honest, run).items():
        problems[f"{name} gate, entry patched in"] = bad
        shown = {k: m.get(k) for k in ("gate_kernel_probe", "gate_probe_reached", "gate_reason", "gate_result")}
        print(f"{name}:", json.dumps(shown), flush=True)
    failed = {k: v for k, v in problems.items() if v}
    for name, bad in problems.items():
        print(f"- {name}: {'ok' if not bad else '; '.join(bad)}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
