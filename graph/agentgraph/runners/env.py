"""Child-process environment and output redaction (design D10).

Children get only allowlisted variables. A deny list always wins, so provider API keys (which
could move a CLI onto paid API billing) and agentgraph's own tokens never reach an agent.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from agentgraph.core.redaction import SECRET_ENV, redact, register_secret

__all__ = ["ALLOW", "DENY", "GATE_BACKEND_VAR", "child_env", "redact", "register_secret"]

ALLOW = frozenset(
    {
        # basics
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "SHELL",
        "LANG",
        "TERM",
        "TZ",
        "TMPDIR",
        "TEMP",
        "TMP",
        # network through the user's proxy and CA bundle
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
        "REQUESTS_CA_BUNDLE",
        # where each CLI keeps its own login and config
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "GEMINI_CLI_HOME",
        "OPENCODE_CONFIG_DIR",
        # Windows essentials
        "SYSTEMROOT",
        "SystemRoot",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "APPDATA",
        "LOCALAPPDATA",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "ProgramFiles",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
    }  # fmt: skip
)
ALLOW_PREFIXES = ("LC_", "XDG_")
# Gate wiring D1: the gate backend is the CLI's to read, once; no child carries it, even if the operator names it
GATE_BACKEND_VAR = "AGENTGRAPH_GATE_BACKEND"
DENY = SECRET_ENV | {"CLAUDECODE", "AGENTGRAPH_CHILD_ENV_ALLOW", GATE_BACKEND_VAR}
EXTRA_VAR = "AGENTGRAPH_CHILD_ENV_ALLOW"


def child_env(parent: Mapping[str, str] | None = None, extra: tuple[str, ...] = ()) -> dict[str, str]:
    """The environment for an agent CLI or job: allowlist + `extra` + AGENTGRAPH_CHILD_ENV_ALLOW, minus DENY."""
    parent = os.environ if parent is None else parent
    wanted = set(extra) | {n.strip() for n in parent.get(EXTRA_VAR, "").split(",") if n.strip()}
    env = {}
    for k, v in parent.items():
        if k in DENY:
            continue
        if k in ALLOW or k in wanted or k.startswith(ALLOW_PREFIXES):
            env[k] = v
    return env
