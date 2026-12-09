"""4.4 Command builders: exact argv, prompt never on the command line, distinct permissions, valid sessions."""

import json

import pytest

from agentgraph.runners.cli_specs import PERMISSIONS, SPECS, build

S, W = "/s", "/w"
SID = "ee10c614-9b7d-4fbe-89be-7fbd188f33b8"


def posix(x):
    """The goldens use POSIX paths; on Windows the builder joins with backslashes."""
    return x.replace("\\", "/") if isinstance(x, str) else x


def files(inv) -> dict[str, str]:
    return {posix(k): v for k, v in inv.files.items()}


def argv(cli, **kw):
    kw.setdefault("platform", "linux")  # the Windows-only flags have their own test
    return [posix(a) for a in build(cli, exe=[SPECS[cli].exe], scratch=S, workdir=W, **kw).argv]


@pytest.mark.parametrize(("perm", "sid"), [("read-only", None), ("edit", None), ("edit", SID), ("full", None)])
def test_codex_on_windows_runs_in_the_elevated_sandbox(perm, sid):
    """Order C (the user's decision): without `windows.sandbox`, codex 0.175.0 runs Windows commands unsandboxed.
    Every contained level asks for the elevated sandbox; `full` bypasses the sandbox and asks for nothing."""
    win = argv("codex-cli", permission=perm, session_id=sid, platform="win32")
    other = argv("codex-cli", permission=perm, session_id=sid)
    flag = ["-c", "windows.sandbox=elevated"]
    has = any(win[i : i + 2] == flag for i in range(len(win)))
    assert has == (perm != "full"), win
    assert not any(other[i : i + 2] == flag for i in range(len(other)))
    if has:
        i = next(i for i in range(len(win)) if win[i : i + 2] == flag)
        win = win[:i] + win[i + 2 :]
    assert win == other  # nothing else differs


CASES = {
    ("claude-cli", "read-only", None): [
        "claude", "-p", "--output-format", "json", "--strict-mcp-config", "--settings", "/s/claude-settings.json",
        "--restricted", "--tools", "Read,Grep,Glob", "--permission-mode", "dontAsk",
    ],
    ("claude-cli", "edit", None): [
        "claude", "-p", "--output-format", "json", "--strict-mcp-config", "--settings", "/s/claude-settings.json",
        "--restricted", "--tools", "Read,Grep,Glob,Edit,Write,MultiEdit", "--permission-mode", "dontAsk",
        "--model", "sonnet",
    ],
    ("claude-cli", "full", SID): [
        "claude", "-p", "--output-format", "json", "--strict-mcp-config", "--settings", "/s/claude-settings.json",
        "--permission-mode", "bypassPermissions", "--resume", SID,
    ],
    ("codex-cli", "read-only", None): [
        "codex", "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
        "-o", "/s/last-message.txt", "--output-schema", "/s/action-schema.json", "-C", "/w", "-s", "read-only", "-",
    ],
    ("codex-cli", "edit", SID): [
        "codex", "exec", "resume", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
        "-o", "/s/last-message.txt", "--output-schema", "/s/action-schema.json",
        "-c", "sandbox_mode=workspace-write", SID, "-",
    ],
    ("codex-cli", "full", None): [
        "codex", "exec", "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
        "-o", "/s/last-message.txt", "--output-schema", "/s/action-schema.json", "-C", "/w",
        "--dangerously-bypass-approvals-and-sandbox", "-",
    ],
    ("gemini-cli", "read-only", SID): [
        "gemini", "-p", "Follow the instructions on stdin.", "-o", "json", "-e", "none",
        "--allowed-mcp-server-names", "none", "--approval-mode", "plan",
    ],
    ("gemini-cli", "edit", None): [
        "gemini", "-p", "Follow the instructions on stdin.", "-o", "json", "-e", "none",
        "--allowed-mcp-server-names", "none", "--approval-mode", "auto_edit",
    ],
    ("opencode-cli", "read-only", None): [
        "opencode", "run", "--pure", "--format", "json", "--dir", "/w", "--agent", "plan",
        "-f", "/s/prompt.md", "--", "Follow the instructions in the attached file.",
    ],
    ("opencode-cli", "full", "ses_abc123XYZ"): [
        "opencode", "run", "--pure", "--format", "json", "--dir", "/w", "--agent", "build", "--auto",
        "-s", "ses_abc123XYZ", "-f", "/s/prompt.md", "--", "Follow the instructions in the attached file.",
    ],
}  # fmt: skip


@pytest.mark.parametrize("key", list(CASES), ids=lambda k: "-".join(str(x) for x in k))
def test_exact_argv(key):
    cli, perm, sid = key
    model = "sonnet" if (cli, perm) == ("claude-cli", "edit") else None
    assert argv(cli, permission=perm, session_id=sid, model=model) == CASES[key]


@pytest.mark.parametrize("cli", list(SPECS))
def test_permission_levels_are_distinct(cli):
    got = {p: tuple(argv(cli, permission=p)) for p in PERMISSIONS}
    assert len(set(got.values())) == 3, got


@pytest.mark.parametrize("cli", list(SPECS))
def test_prompt_goes_on_stdin_or_an_attached_file(cli):
    inv = build(cli, exe=["x"], scratch=S, workdir=W)
    if cli == "opencode-cli":
        assert inv.stdin_path is None and "/s/prompt.md" in [posix(a) for a in inv.argv]
    else:
        assert posix(inv.stdin_path) == "/s/prompt.md"


def test_builders_take_no_prompt_and_reject_hostile_models():
    with pytest.raises(TypeError):
        build("claude-cli", exe=["claude"], scratch=S, workdir=W, prompt="--yolo")  # type: ignore[call-arg]
    with pytest.raises(ValueError, match="model"):
        build("claude-cli", exe=["claude"], scratch=S, workdir=W, model="--dangerously-skip-permissions")
    with pytest.raises(ValueError, match="model"):
        build("codex-cli", exe=["codex"], scratch=S, workdir=W, model="gpt; rm -rf ~")


@pytest.mark.parametrize("cli", ["claude-cli", "codex-cli", "opencode-cli"])
def test_malformed_session_id_starts_fresh(cli):
    inv = build(cli, exe=["x"], scratch=S, workdir=W, session_id="--yolo")
    assert not inv.resumed and inv.rejected_session == "--yolo" and "--yolo" not in inv.argv


def test_claude_permissions_live_in_the_settings_file():
    inv = build("claude-cli", exe=["claude"], scratch=S, workdir=W, permission="edit", test_command="uv run pytest -q")
    settings = json.loads(files(inv)["/s/claude-settings.json"])
    assert "Bash(uv run pytest -q:*)" in settings["permissions"]["allow"]
    assert not any("pytest" in a for a in inv.argv)
    ro = json.loads(files(build("claude-cli", exe=["c"], scratch=S, workdir=W))["/s/claude-settings.json"])
    assert ro["permissions"]["allow"] == ["Read(./**)"]


def test_unknown_cli_and_permission():
    with pytest.raises(ValueError, match="unknown CLI"):
        build("cursor-cli", exe=["x"], scratch=S, workdir=W)
    with pytest.raises(ValueError, match="permission"):
        build("claude-cli", exe=["x"], scratch=S, workdir=W, permission="admin")


def test_gemini_trusts_its_folder_only_with_the_unprobed_opt_in(tmp_path):
    """Runner hardening 1.1: `--skip-trust` makes gemini load the folder's own settings and keep the approval mode
    in a folder nobody trusted. That is part of running an unprobed CLI, so it needs --allow-unprobed."""
    from agentgraph.core import Node
    from agentgraph.core.types import RunContext
    from agentgraph.runners import cli_specs
    from agentgraph.runners.handoff import VerifierHandoff
    from agentgraph.runners.headless import HeadlessRunner, grant_unprobed

    def argv(**kw):
        return cli_specs.build("gemini-cli", exe=["gemini"], scratch=str(tmp_path), workdir=str(tmp_path), **kw).argv

    assert "--skip-trust" not in argv()
    assert "--skip-trust" in argv(trust_workdir=True)
    inner = HeadlessRunner("gemini-cli", exe=["gemini"])
    node = Node("v", VerifierHandoff(inner, change_id="c"), "")
    ctx = RunContext("r", "v", 1, str(tmp_path))
    assert "--skip-trust" not in inner.command(ctx, str(tmp_path)).argv
    grant_unprobed([node])  # what `--allow-unprobed` does, through the wrapper
    assert "--skip-trust" in inner.command(ctx, str(tmp_path)).argv
