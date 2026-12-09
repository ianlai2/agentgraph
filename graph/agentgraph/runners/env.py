"""Child-process environment and output redaction (design D10).

Children get only allowlisted variables. A deny list always wins, so provider API keys (which
could move a CLI onto paid API billing) and agentgraph's own tokens never reach an agent.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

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
DENY = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "MONITOR_TOKEN",
        "NTFY_TOKEN",
        "CLAUDECODE",
        "AGENTGRAPH_CHILD_ENV_ALLOW",
    }  # fmt: skip
)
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


_TOKEN_SHAPES = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}"  # OpenAI / Anthropic style keys
    r"|(?<=Bearer )[A-Za-z0-9._\-]{8,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"  # GitHub tokens
    r"|AIza[0-9A-Za-z_\-]{20,}"  # Google API keys
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"  # Slack
    r"|\b[0-9a-f]{48,}\b"  # long hex (not 40-char git SHAs)
    r"|\b[A-Za-z0-9+/]{48,}={0,2})"  # long base64
)


# Secrets that live in files rather than the environment (the console token), registered by whoever loads them.
_SECRETS: set[str] = set()


def register_secret(value: str) -> None:
    """Have `redact` replace this value from now on, in this process."""
    if value and len(value) >= 6:
        _SECRETS.add(value)


def redact(text: str, env: Mapping[str, str] | None = None, limit: int = 500) -> str:
    """Cut to `limit` characters and replace token-shaped strings and deny-listed values."""
    env = os.environ if env is None else env
    out = text
    for name in DENY | {"MONITOR_TOKEN", "NTFY_TOKEN"}:
        val = env.get(name)
        if val and len(val) >= 6:
            out = out.replace(val, "[redacted]")
    for val in _SECRETS:
        out = out.replace(val, "[redacted]")
    out = _TOKEN_SHAPES.sub("[redacted]", out)
    if len(out) > limit:
        out = out[:limit] + f"...[{len(out) - limit} more chars]"
    return out
