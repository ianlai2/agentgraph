"""Runner specs (design D3): `claude-cli:<model>`, `codex-cli:<model>`, `gemini-cli:<model>`,
`opencode-cli:<provider/model>`. Validated when the graph loads: the runner must exist, its CLI must
be on PATH, and a version that differs from the pin is reported as unpinned. A version the containment
probe did not cover runs only `read-only` unless the graph is started with --allow-unprobed (checked by
`check_graph` through `HeadlessRunner.unprobed`).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass

from .cli_specs import SPECS
from .env import child_env
from .headless import HeadlessRunner
from .procs import run_tree

LEGACY = {"claude": "claude-cli", "openai": "codex-cli", "gemini": "gemini-cli"}
VERSION = re.compile(r"(\d+\.\d+\.\d+)")


@dataclass
class CliCheck:
    exe: str
    version: str | None
    warning: str | None


def check_cli(agent: str, runner: str, path: str | None = None) -> CliCheck:
    spec = SPECS[runner]
    exe = shutil.which(spec.exe, path=path)
    if not exe:
        raise ValueError(f"agent {agent!r}: runner {runner} needs the `{spec.exe}` CLI, which is not on PATH")
    res = run_tree([exe, "--version"], timeout=20, env=child_env())  # never your whole environment
    m = VERSION.search(res.stdout + res.stderr)
    version = m.group(1) if m else None
    warning = None
    if version != spec.pin:
        warning = (
            f"agent {agent!r}: `{spec.exe}` is version {version or 'unknown'}, pinned {spec.pin}; "
            "running unpinned (flags were checked against the pinned version; above read-only it needs a probed "
            "version or --allow-unprobed)"
        )
    return CliCheck(exe, version, warning)


def parse_spec(agent: str, spec: str) -> tuple[str, str | None]:
    """Check a spec's form (no PATH lookup): `<runner>:<model>` with a known runner."""
    kind, _, model = spec.partition(":")
    if kind in LEGACY:
        raise ValueError(
            f"agent {agent!r}: {spec!r} is an SDK provider spec, removed in terminal-runners. "
            f"agentgraph drives terminal agents now: use {LEGACY[kind]}:<model>, e.g. {LEGACY[kind]}:opus"
        )
    if kind not in SPECS:
        raise ValueError(f"agent {agent!r}: unknown runner {kind!r} in {spec!r}; known: {sorted(SPECS)}")
    return kind, model or None


def make_runner(
    agent: str,
    spec: str,
    permission: str = "read-only",
    *,
    timeout: float = 1800.0,
    test_command: str | None = None,
    path: str | None = None,
    warnings: list[str] | None = None,
) -> HeadlessRunner:
    """Build and validate the runner for one agent from its spec string."""
    kind, model = parse_spec(agent, spec)
    check = check_cli(agent, kind, path)
    if check.warning and warnings is not None:
        warnings.append(check.warning)
    return HeadlessRunner(
        kind,
        model,
        permission,
        exe=[check.exe],
        timeout=timeout,
        test_command=test_command,
        cli_version=check.version,
    )
