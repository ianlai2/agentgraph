"""4.3 Children get an allowlisted environment; secrets never pass; output is redacted."""

import json
import sys
from pathlib import Path

from agentgraph.runners.env import DENY, child_env, redact
from agentgraph.runners.procs import run_tree

FAKES = Path(__file__).resolve().parents[1] / "fakes"

PARENT = {
    "PATH": "/usr/bin",
    "HOME": "/home/u",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
    "XDG_CONFIG_HOME": "/home/u/.config",
    "HTTPS_PROXY": "http://proxy:1",
    "MONITOR_TOKEN": "mon-secret-123",
    "NTFY_TOKEN": "tk_ntfysecret",
    "ANTHROPIC_API_KEY": "sk-ant-api03-abcdefghijklmnop",
    "OPENAI_API_KEY": "sk-proj-abcdefghijklmnop",
    "CLAUDECODE": "1",
    "RANDOM_APP_SETTING": "x",
    "AGENTGRAPH_CHILD_ENV_ALLOW": "ANTHROPIC_API_KEY,MY_TOOL_HOME",
    "MY_TOOL_HOME": "/opt/tool",
}


def test_secrets_are_not_inherited_even_when_allowlisted():
    env = child_env(PARENT)
    for name in ("MONITOR_TOKEN", "NTFY_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "CLAUDECODE"):
        assert name not in env
    assert env["PATH"] == "/usr/bin" and env["HOME"] == "/home/u"
    assert env["LC_ALL"] == "C.UTF-8" and env["XDG_CONFIG_HOME"] == "/home/u/.config"
    assert env["HTTPS_PROXY"] == "http://proxy:1"
    assert env["MY_TOOL_HOME"] == "/opt/tool"  # the extra allowlist works for non-secrets
    assert "RANDOM_APP_SETTING" not in env and "AGENTGRAPH_CHILD_ENV_ALLOW" not in env


def test_deny_list_covers_the_known_secrets():
    assert {
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "MONITOR_TOKEN",
        "NTFY_TOKEN",
    } <= DENY


def test_a_real_child_sees_only_the_allowlist(monkeypatch):
    for k, v in PARENT.items():
        if k != "PATH":
            monkeypatch.setenv(k, v)
    res = run_tree([sys.executable, str(FAKES / "echo_stdin.py"), "--env"], env=child_env(), timeout=30)
    assert res.returncode == 0, res.stderr
    seen = json.loads(res.stdout)["env"]
    assert "MONITOR_TOKEN" not in seen and "ANTHROPIC_API_KEY" not in seen and "NTFY_TOKEN" not in seen
    assert "PATH" in seen


def test_redaction_of_token_shapes_and_secret_values():
    text = (
        "auth failed for sk-ant-api03-abcdefghijklmnopqrstuv; header Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.x.y "
        "token ghp_0123456789abcdefghij0123456789abcdef and mon-secret-123 leaked"
    )
    out = redact(text, env=PARENT)
    for secret in ("sk-ant-api03", "eyJhbGciOiJIUzI1NiJ9", "ghp_0123456789", "mon-secret-123"):
        assert secret not in out
    assert out.count("[redacted]") >= 4
    assert "auth failed for" in out


def test_redaction_truncates():
    assert len(redact("x" * 5000, env={})) <= 520


def test_the_console_token_is_redacted(tmp_path, monkeypatch):
    """Review defect 2 asked for it: the token lives in a file, not the environment, so redacting deny-listed
    variables never covered it."""
    from agentgraph.console.server import load_or_create_token
    from agentgraph.runners.env import redact

    monkeypatch.delenv("MONITOR_TOKEN", raising=False)
    tok = load_or_create_token(str(tmp_path))
    assert tok not in redact(f"the agent wrote {tok} into a message", env={})
    assert load_or_create_token(str(tmp_path)) == tok  # read back from the file: registered again
