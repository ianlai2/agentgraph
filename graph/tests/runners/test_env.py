"""4.3 Children get an allowlisted environment; secrets never pass; output is redacted."""

import json
import os
import sys
from pathlib import Path

import pytest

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


def test_any_process_running_agents_on_the_database_redacts_the_console_token(tmp_path):
    """Runner hardening 3.2: only `serve` registered the token, so a `verify_graph.py` run or a script driving the
    orchestrator on the same database stored it unredacted. The orchestrator registers it now."""
    import secrets

    from agentgraph.core import Orchestrator
    from agentgraph.core.redaction import redact

    tok = secrets.token_urlsafe(24)
    (tmp_path / "console_token").write_text(tok)
    orc = Orchestrator([], str(tmp_path / "m.db"))
    try:
        assert tok not in redact(f"the agent wrote {tok}", env={})
    finally:
        orc.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_the_token_file_is_private_from_the_moment_it_exists(tmp_path, monkeypatch):
    """Runner hardening 3.1: the file was written with the default mode and only then chmod-ed to 0600; a reader
    in between, or a failed chmod, saw it world-readable. It is created 0600."""
    from agentgraph.console.server import load_or_create_token

    monkeypatch.delenv("MONITOR_TOKEN", raising=False)
    monkeypatch.setattr(Path, "chmod", lambda self, mode: None)  # as if the chmod never came
    load_or_create_token(str(tmp_path))
    assert (tmp_path / "console_token").stat().st_mode & 0o777 == 0o600


def test_a_token_file_is_used_only_whole_and_long_enough(tmp_path, monkeypatch):
    """Codex round 3: the token file was created before its token was written, so a creator that died in
    between left an empty file, and an existing file was used without the length check: the next start
    signed in with an empty token. The file appears only with its token in it, and a file whose token is
    short is refused, its content never echoed."""
    import secrets

    from agentgraph.console.server import MIN_TOKEN, load_or_create_token

    monkeypatch.delenv("MONITOR_TOKEN", raising=False)

    def dies(n):
        raise KeyboardInterrupt

    with monkeypatch.context() as m:
        m.setattr(secrets, "token_urlsafe", dies)
        with pytest.raises(KeyboardInterrupt):
            load_or_create_token(str(tmp_path))
    assert list(tmp_path.iterdir()) == []  # nothing half made is left behind
    assert len(load_or_create_token(str(tmp_path))) >= MIN_TOKEN

    for short in ["", "abc123"]:
        (tmp_path / "console_token").write_text(short)
        with pytest.raises(ValueError, match=str(MIN_TOKEN)) as e:
            load_or_create_token(str(tmp_path))
        assert not short or short not in str(e.value)


@pytest.mark.parametrize("short", ["x", "a" * 23])
def test_a_short_monitor_token_is_refused_without_echoing_it(tmp_path, monkeypatch, short):
    """Runner hardening 3.3: any MONITOR_TOKEN was accepted, one character included."""
    from agentgraph.console.server import load_or_create_token

    monkeypatch.setenv("MONITOR_TOKEN", short)
    with pytest.raises(ValueError, match="24") as e:
        load_or_create_token(str(tmp_path))
    assert short not in str(e.value).replace("MONITOR_TOKEN", "")


def test_the_gate_backend_variable_never_reaches_a_child(monkeypatch):
    """Gate wiring 2.8, D1: `AGENTGRAPH_GATE_BACKEND` is the CLI's, read once when `start` or `serve` builds the
    choice: no child environment carries it, even when the operator's extra allowlist names it, and no other
    module of the package reads it."""
    from agentgraph.runners.env import EXTRA_VAR

    parent = {"PATH": "/bin", "AGENTGRAPH_GATE_BACKEND": "podman", EXTRA_VAR: "AGENTGRAPH_GATE_BACKEND"}
    assert "AGENTGRAPH_GATE_BACKEND" not in child_env(parent)
    assert "AGENTGRAPH_GATE_BACKEND" not in child_env(parent, extra=("AGENTGRAPH_GATE_BACKEND",))
    pkg = Path(__file__).resolve().parents[2] / "agentgraph"
    texts = {p.relative_to(pkg).as_posix(): p.read_text(encoding="utf-8") for p in pkg.rglob("*.py")}
    assert sorted(f for f, t in texts.items() if "AGENTGRAPH_GATE_BACKEND" in t) == ["cli.py", "runners/env.py"]
    readers = sorted(f for f, t in texts.items() if "GATE_BACKEND_VAR" in t and f != "runners/env.py")
    assert readers == ["cli.py"], readers
