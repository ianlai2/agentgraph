"""What a child agent may do once it runs (runner-containment).

The claude rules here were checked against the real permission engine of 2.1.340 and 2.1.303 by
scripts/containment_probe.py; see openspec/changes/runner-containment/evidence/.
"""

from __future__ import annotations

import re

import pytest

from agentgraph.runners import cli_specs

FILE_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob", "LS"}
SHELL_TOOLS = {"Bash", "PowerShell"}
# A program whose first argument can widen what it does (`git -c`, `sh -c`, `python -c`) is no scope.
NO_SCOPE_PROGRAMS = {"git", "sh", "bash", "zsh", "cmd", "pwsh", "powershell", "env", "sudo"}
RULE = re.compile(r"^(?P<tool>[A-Za-z]+)(?:\((?P<scope>.*)\))?$")
TEST = "python -m pytest -q tests/test_x.py"


def _claude_settings(permission: str, test_command: str | None, tmp_path) -> tuple[list[str], dict]:
    inv = cli_specs.build(
        "claude-cli",
        exe=["claude"],
        scratch=str(tmp_path),
        workdir=str(tmp_path),
        permission=permission,
        test_command=test_command,
    )
    import json

    return inv.argv, json.loads(next(iter(inv.files.values())))


def scope_problems(rule: str) -> str | None:
    """Why an allow rule is too wide, or None. Used on every allow rule every runner generates."""
    m = RULE.match(rule)
    if not m:
        return f"{rule!r} is not a rule this check understands"
    tool, scope = m["tool"], m["scope"]
    if tool in FILE_TOOLS:
        if not scope or not scope.startswith("./") or ".." in scope:
            return f"{rule!r}: a file tool needs a path scope inside the working directory (./...)"
        return None
    if tool in SHELL_TOOLS:
        words = (scope or "").removesuffix(":*").removesuffix(" *").split()
        if len(words) < 2 or words[0] in NO_SCOPE_PROGRAMS or "*" in " ".join(words):
            return f"{rule!r}: a shell tool needs a fixed program and subcommand, not a bare or widening one"
        return None
    return f"{rule!r}: {tool} is neither a file nor a shell tool; allow it only with a reviewed scope check"


@pytest.mark.parametrize("permission", ["read-only", "edit"])
@pytest.mark.parametrize("test_command", [None, TEST])
def test_no_allow_rule_without_a_scope(tmp_path, permission, test_command):
    _, settings = _claude_settings(permission, test_command, tmp_path)
    allow = settings["permissions"]["allow"]
    assert allow, "every contained level allows at least reading its working directory"
    problems = [p for p in map(scope_problems, allow) if p]
    assert not problems, "\n".join(problems)


def test_the_scope_check_catches_the_phase_1_rules():
    """The check itself, on the rules the review found (cli_specs.py:62-64 at aa0732e)."""
    for wide in ["Read", "Grep", "Edit", "Write", "MultiEdit", "Bash(git:*)", "Bash", "Read(**)", "Edit(/**)"]:
        assert scope_problems(wide), wide
    for wide in ["Read(../**)", "Bash(sh -c:*)", "Bash(python *:*)", "WebFetch"]:
        assert scope_problems(wide), wide
    for fine in ["Read(./**)", "Edit(./**)", f"Bash({TEST}:*)"]:
        assert scope_problems(fine) is None, fine


@pytest.mark.parametrize("permission", ["read-only", "edit"])
def test_claude_children_load_no_settings_files_and_ask_nothing(tmp_path, permission):
    """`--restricted` ignores user, project and local settings and confines the file tools (defects 2, 4)."""
    argv, _ = _claude_settings(permission, None, tmp_path)
    assert "--restricted" in argv
    assert "--setting-sources" not in argv  # project settings come from a checkout an agent wrote
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"


def test_an_edit_agent_gets_no_git(tmp_path):
    """`git -c core.fsmonitor=...` runs a command and `git push` uses the user's credentials (defect 1).
    The implementer handoff commits for the agent, so the agent needs no git."""
    _, settings = _claude_settings("edit", TEST, tmp_path)
    assert not [r for r in settings["permissions"]["allow"] if r.startswith(("Bash(git", "Bash(git:"))]


def test_a_test_command_is_the_only_shell_an_edit_agent_gets(tmp_path):
    argv, settings = _claude_settings("edit", TEST, tmp_path)
    shell = [r for r in settings["permissions"]["allow"] if r.split("(")[0] in SHELL_TOOLS]
    assert shell == [f"Bash({TEST}:*)"]
    assert argv[argv.index("--tools") + 1].split(",").count("Bash") == 1
    argv, settings = _claude_settings("edit", None, tmp_path)
    assert not [r for r in settings["permissions"]["allow"] if r.split("(")[0] in SHELL_TOOLS]
    assert "Bash" not in argv[argv.index("--tools") + 1].split(",")


def test_full_is_not_restricted(tmp_path):
    """`full` is the explicit opt-in for no sandbox; it must still differ from the contained levels."""
    argv, settings = _claude_settings("full", None, tmp_path)
    assert "--restricted" not in argv and argv[argv.index("--permission-mode") + 1] == "bypassPermissions"


# What makes a vendor CLI skip its own approvals or sandbox, or allow tools by name without a scope.
BYPASS = {"bypassPermissions", "--dangerously-bypass-approvals-and-sandbox", "yolo", "--yolo", "--auto"}
BYPASS |= {"--full-auto", "danger-full-access", "sandbox_mode=danger-full-access", "--dangerously-skip-permissions"}
ALLOW_FLAGS = {"--allowedTools", "--allowed-tools", "--allowedtools"}


def _allow_rules(blob) -> list[str]:
    """Every string under an `allow` key, anywhere in a generated config file."""
    if isinstance(blob, dict):
        found = [r for k, v in blob.items() if k == "allow" for r in (v if isinstance(v, list) else [v])]
        return found + [r for v in blob.values() for r in _allow_rules(v)]
    if isinstance(blob, list):
        return [r for v in blob for r in _allow_rules(v)]
    return []


@pytest.mark.parametrize("cli", sorted(cli_specs.SPECS))
@pytest.mark.parametrize("permission", ["read-only", "edit"])
@pytest.mark.parametrize("test_command", [None, TEST])
def test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools(tmp_path, cli, permission, test_command):
    """The scope check over every runner spec, not just claude's: below `full`, no CLI is told to skip its
    approvals or sandbox, names tools on the command line, or gets an allow rule without a scope."""
    import json

    inv = cli_specs.build(
        cli, exe=[cli], scratch=str(tmp_path), workdir=str(tmp_path), permission=permission, test_command=test_command
    )
    assert not BYPASS & set(inv.argv), f"{cli} {permission}: {sorted(BYPASS & set(inv.argv))}"
    assert not ALLOW_FLAGS & set(inv.argv), f"{cli} {permission}: {sorted(ALLOW_FLAGS & set(inv.argv))}"
    rules = []
    for content in inv.files.values():
        try:
            rules += _allow_rules(json.loads(content))
        except ValueError:
            continue
    problems = [p for p in map(scope_problems, rules) if p]
    assert not problems, "\n".join(problems)


def test_full_is_what_the_bypass_check_catches(tmp_path):
    """The check itself: each CLI's `full` level is caught."""
    for cli in cli_specs.SPECS:
        argv = cli_specs.build(cli, exe=[cli], scratch=str(tmp_path), workdir=str(tmp_path), permission="full").argv
        assert BYPASS & set(argv), cli
