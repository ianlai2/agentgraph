"""The sandbox a test gate runs agent-written code in (gate isolation, D1 and D5).

A backend runs a command in a copy of the checkout and names itself. Whether a gate counts as isolated is
decided by the orchestrator from that name (`ISOLATED_GATES`), never by the backend; the host backend, which is
today's gate, is never isolated.
"""

from __future__ import annotations

import platform
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .env import child_env
from .procs import ProcResult, run_tree

# Where a process finds your home, logins and config by default. The gate points each at a throwaway
# directory (D3). Mitigation, not containment: absolute paths still open; hence the --allow-full gate.
GATE_HOMES = (
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "GEMINI_CLI_HOME", "OPENCODE_CONFIG_DIR",
)  # fmt: skip
GATE_DROPS = ("HOMEDRIVE", "HOMEPATH")  # Windows builds a home from these when USERPROFILE is unset


def gate_env(home: str) -> dict[str, str]:
    """The test gate's environment: the child allowlist, with every home and CLI config dir throwaway and
    no other `XDG_*` (they name config dirs, data dirs and the runtime dir with your sockets)."""
    env = {k: v for k, v in child_env().items() if k not in GATE_DROPS and not k.startswith("XDG_")}
    for var in GATE_HOMES:
        env[var] = str(Path(home, var.lower()))
        Path(env[var]).mkdir()
    return env


@dataclass(frozen=True)
class Identity:
    """What an `ISOLATED_GATES` entry pins (D4): the backend and its mode, the engine's version, the OS, and
    the toolchain image's digest. Any part that differs from an entry makes the gate not isolated."""

    backend: str
    version: str
    os: str
    image: str = ""

    def key(self) -> str:
        return " | ".join((self.backend, self.version, self.os, self.image))


class GateSandbox(Protocol):
    def identity(self) -> Identity: ...

    def run(
        self, command: Sequence[str], checkout_copy: Path, *, timeout: float, cap: int, cancelled: Callable[[], bool]
    ) -> ProcResult: ...


class HostSandbox:
    """Today's gate: the host user, the child allowlist and a throwaway home (D3). Mitigation, not
    containment: an absolute path still opens, so it is never isolated."""

    def identity(self) -> Identity:
        return Identity("host", "", f"{platform.system()} {platform.release()}")

    def run(
        self, command: Sequence[str], checkout_copy: Path, *, timeout: float, cap: int, cancelled: Callable[[], bool]
    ) -> ProcResult:
        with tempfile.TemporaryDirectory(prefix="agentgraph-gate-") as home:
            return run_tree(
                list(command),
                cwd=str(checkout_copy),
                env=gate_env(home),
                timeout=timeout,
                cancelled=cancelled,
                cap=cap,
            )
