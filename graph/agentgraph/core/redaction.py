"""Redaction of secrets from text agentgraph stores, logs or shows (design D10).

In `core`, stdlib only, so the orchestrator can redact a runner's exception text without importing runners
(runner hardening 4.1). `agentgraph.runners.env` re-exports both functions.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

# Variables whose values are secrets wherever they appear: provider API keys and agentgraph's own tokens.
SECRET_ENV = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "MONITOR_TOKEN",
        "NTFY_TOKEN",
    }  # fmt: skip
)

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


TOKEN_FILE = "console_token"  # the console's token, next to the mailbox database when MONITOR_TOKEN is unset
MIN_TOKEN = 24  # characters a console token needs (runner hardening 3.3)


def register_secret_file(path: str) -> None:
    """Have `redact` replace the secret in this file, if it exists and can be read: every process that runs
    agents next to the console's token redacts it, not only the one serving the console (runner hardening 3.2)."""
    try:
        with open(path, encoding="utf-8") as f:
            register_secret(f.read().strip())
    except OSError:
        pass


def register_secret(value: str) -> None:
    """Have `redact` replace this value from now on, in this process."""
    if value and len(value) >= 6:
        _SECRETS.add(value)


def redact(text: str, env: Mapping[str, str] | None = None, limit: int | None = 500) -> str:
    """Replace token-shaped strings and deny-listed values, then cut to `limit` characters (`None`: no cut)."""
    env = os.environ if env is None else env
    out = text
    for name in SECRET_ENV:
        val = env.get(name)
        if val and len(val) >= 6:
            out = out.replace(val, "[redacted]")
    for val in _SECRETS:
        out = out.replace(val, "[redacted]")
    out = _TOKEN_SHAPES.sub("[redacted]", out)
    return out if limit is None else cut(out, limit)


def cut(text: str, limit: int) -> str:
    """The first `limit` characters, and how many more there were."""
    return text if len(text) <= limit else text[:limit] + f"...[{len(text) - limit} more chars]"
