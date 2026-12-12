"""What a child agent may do once it runs (runner-containment).

The claude rules here were checked against the real permission engine of 2.1.340 and 2.1.303 by
scripts/containment_probe.py; see openspec/changes/runner-containment/evidence/.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from agentgraph.runners import cli_specs
from agentgraph.runners.cli_specs import SHELL_TOOLS, scope_problems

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


SESSIONS = {"claude-cli": "0" * 8 + "-0000-0000-0000-" + "0" * 12, "codex-cli": "0" * 8 + "-0000-0000-0000-" + "0" * 12}
SESSIONS["opencode-cli"] = "ses_abcdef123456"


@pytest.mark.parametrize("cli", sorted(cli_specs.SPECS))
@pytest.mark.parametrize("permission", ["read-only", "edit"])
@pytest.mark.parametrize("test_command", [None, TEST])
@pytest.mark.parametrize("resume", [False, True])
def test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools(
    tmp_path, cli, permission, test_command, resume
):
    """The scope check over every runner spec, not just claude's: below `full`, no CLI is told to skip its
    approvals or sandbox, names tools on the command line, or gets an allow rule without a scope."""
    import json

    if resume and cli not in SESSIONS:
        pytest.skip(f"{cli} can't resume by id")
    inv = cli_specs.build(
        cli,
        exe=[cli],
        scratch=str(tmp_path),
        workdir=str(tmp_path),
        permission=permission,
        test_command=test_command,
        session_id=SESSIONS.get(cli) if resume else None,
    )
    assert inv.resumed == resume
    assert not BYPASS & set(inv.argv), f"{cli} {permission}: {sorted(BYPASS & set(inv.argv))}"
    assert not ALLOW_FLAGS & set(inv.argv), f"{cli} {permission}: {sorted(ALLOW_FLAGS & set(inv.argv))}"
    rules, problems = [], []
    for path, content in inv.files.items():
        try:
            rules += _allow_rules(json.loads(content))
        except ValueError:  # PR 3's codex review, row 10: a file this check cannot read was skipped, unchecked
            problems.append(f"{path}: a file given to the CLI that this check cannot read, so its rules go unchecked")
    problems += [p for p in map(scope_problems, rules) if p]
    assert not problems, "\n".join(problems)


def test_a_file_given_to_a_cli_that_the_scope_check_cannot_read_fails_it(tmp_path, monkeypatch):
    """PR 3's codex review, row 10: the scope check skipped any generated file that is not JSON, so a config
    in another format (a TOML file, say) carried its allow rules past it unchecked. Such a file fails it."""
    real = cli_specs.build

    def with_toml(*a, **k):
        inv = real(*a, **k)
        inv.files[str(tmp_path / "config.toml")] = 'allow = ["Bash(python -c:*)"]\n'
        return inv

    monkeypatch.setattr(cli_specs, "build", with_toml)
    with pytest.raises(AssertionError, match="cannot read"):
        test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools(
            tmp_path, "claude-cli", "edit", None, False
        )


def test_full_is_what_the_bypass_check_catches(tmp_path):
    """The check itself: each CLI's `full` level is caught."""
    for cli in cli_specs.SPECS:
        argv = cli_specs.build(cli, exe=[cli], scratch=str(tmp_path), workdir=str(tmp_path), permission="full").argv
        assert BYPASS & set(argv), cli


INLINE = [
    'python -c "import os"',
    "Python3 -c x",
    r"C:\Python\python.exe -c x",
    "/bin/sh -c x",
    "CMD.EXE /c x",
    "cmd /k x",
    "pwsh -Command x",
    "powershell.exe -EncodedCommand x",
    "node -e x",
    "ruby -e x",
    "perl -e x",
    "bash x.sh",
    "env FOO=1 pytest",
    "sudo pytest",
    "git status",
    "pytest *",
    # runner hardening 1.4: every word is checked, not only the first two
    "python -u -c x",
    "python -W ignore -c x",
    "uv run python -c x",
    "npx node -e x",
    "uv run bash x.sh",
    "uv run env pytest",
]


@pytest.mark.parametrize("cmd", INLINE)
def test_a_test_command_that_widens_its_shell_rule_is_refused_when_built(tmp_path, cmd):
    """Steering's re-review, risk 13: the lint ran only in this file, on one fixed command, so a node could
    still generate `Bash(python -c:*)`. The runner now refuses it when it builds the rule."""
    with pytest.raises(ValueError, match="test command"):
        cli_specs.build(
            "claude-cli",
            exe=["claude"],
            scratch=str(tmp_path),
            workdir=str(tmp_path),
            permission="edit",
            test_command=cmd,
        )


@pytest.mark.parametrize(
    "cmd",
    [
        TEST,
        "uv run pytest -q",
        "npm test",
        "python -m pytest tests/test_x.py",
        "python -m pytest -p no:randomly -c pytest.ini",  # the module's own -p and -c are not python's
        "uv run python tests/run.py -c cfg",  # nor are a script's
    ],
)
def test_an_ordinary_test_command_still_builds(tmp_path, cmd):
    cli_specs.build(
        "claude-cli", exe=["claude"], scratch=str(tmp_path), workdir=str(tmp_path), permission="edit", test_command=cmd
    )


def test_an_interpreter_invocation_with_nothing_to_run_is_refused():
    """Codex round 8, row 4: the option reader passed words that ran out before a script or a module, so
    `Bash(python -u:*)` let `-c <code>` follow, and `-m` with no module let any module follow."""
    for wide in (
        "Bash(python -u:*)",
        "Bash(python3 -I -u:*)",
        "Bash(python -W ignore:*)",
        "Bash(python -m:*)",
        "Bash(python -Im:*)",
        "Bash(py -3.12:*)",
        "Bash(node --no-warnings:*)",
        "Bash(node --import tsx:*)",
        "Bash(uv run python:*)",
        "Bash(uv run ruby:*)",
    ):
        assert "nothing to run" in (scope_problems(wide) or ""), wide
    for fine in ("Bash(python -u t.py:*)", "Bash(python -Im pytest:*)", "Bash(node --no-warnings t.js:*)"):
        assert scope_problems(fine) is None, fine


PY_FLAGS, PY_TAKES = cli_specs.PYTHON_OPTIONS
PY_WORDS = st.one_of(
    st.sampled_from(sorted(PY_FLAGS)).map(lambda w: [w]),
    st.sampled_from(sorted(PY_TAKES)).map(lambda w: [w, "default"]),
    st.sampled_from(sorted(PY_TAKES)).map(lambda w: [w + ("=default" if w.startswith("--") else "default")]),
    st.lists(st.sampled_from("bBdEiIOPqsSuvx"), min_size=2, max_size=3).map(lambda cs: ["-" + "".join(cs)]),
    st.just(["-m", "mod"]),
    st.just(["-mmod"]),
    st.just(["-m"]),
    st.just(["t.py"]),
    st.just(["-c", "x"]),
    st.just(["-"]),
    st.just(["-Z"]),
    st.just(["default"]),
)
# What a rule's `:*` lets follow its words: inline code, a filler that an option might take, a script.
SUFFIXES = (["-c", "x"], ["default", "-c", "x"], ["-"], ["-e", "x"], ["x.py"], ["-m", "x"])


def _rule(prog: str, words: list[str]) -> str:
    return f"Bash({prog} {' '.join(words)}:*)"


@settings(max_examples=400, derandomize=True, deadline=None)
@given(st.sampled_from(["python", "node"]), st.lists(PY_WORDS, min_size=1, max_size=5).map(lambda ws: sum(ws, [])))
def test_a_scoped_interpreter_rule_stays_scoped_whatever_follows_it(prog, words):
    """Codex rounds 6, 7 and 8 found one form each of a rule whose words leave the interpreter still
    reading options. A rule is a prefix: whatever may follow an accepted rule must be accepted too, or the
    rule let it in. Generated option sequences find the next form here rather than in a review."""
    if scope_problems(_rule(prog, words)) is None:
        for tail in SUFFIXES:
            assert scope_problems(_rule(prog, words + tail)) is None, (words, tail)


@settings(max_examples=60, derandomize=True, deadline=None)
@given(st.lists(PY_WORDS, min_size=1, max_size=4).map(lambda ws: sum(ws, [])))
@example(["default"])  # a script named by a word that is not t.py: its file must exist for the run to reach it
@example(["-bI", "-m", "mod"])  # -I takes the working folder off the path: the module is looked up, not found
def test_an_accepted_python_rule_never_runs_inline_code_in_the_real_interpreter(tmp_path_factory, words):
    """The table is checked against the interpreter itself: an accepted rule, followed by `-c`, must not
    run that code. Cannot observe: an option this Python does not have but another version does.
    Codex's whole-PR read of PR 5, row 2.2: an interpreter that never started passed too. Each example must
    also have reached its script or module, or ended cleanly (an option such as `-V` that runs nothing), and
    the controls below show the same run sees inline code that does run."""
    if scope_problems(_rule("python", words)) is not None:
        return
    r = _python_then_inline(tmp_path_factory.mktemp("rule"), words)
    assert "inline-ran" not in r.stdout, words
    # an option this Python does not take in that form (`-Q`, only another version's; `--opt=value`) is refused
    # by it with its usage before anything runs: the stated limit, and no code of any kind ran
    unknown_here = r.returncode == 2 and r.stderr.lower().startswith("unknown option") and "usage:" in r.stderr
    # Python reached `-m`'s module and looked it up (under -I the working folder is off the path; `-m --help`
    # names a module `--help`), and `-m` took the rest of the line as that module's arguments
    looked_up = r.returncode == 1 and ": No module named " in (r.stderr.strip().splitlines() or [""])[-1]
    reached = SCRIPT_RAN in r.stdout or r.returncode == 0 or looked_up
    assert reached or unknown_here, (words, r.returncode, r.stderr[-300:])


SCRIPT_RAN = "script-ran"


def _python_then_inline(work: Path, words: list[str]) -> subprocess.CompletedProcess[str]:
    """This Python run with `words`, then `-c` code that prints `inline-ran`; its script and module print
    SCRIPT_RAN, as does a file for every other word that may name the script."""
    for name in {"t.py", "mod.py", *(w for w in words if not w.startswith("-") and "=" not in w)}:
        (work / name).write_text(f"print({SCRIPT_RAN!r})\n")  # every word that may name the script
    return subprocess.run(
        [sys.executable, *words, "-c", "print('inline-ran')"],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )


def test_the_real_interpreter_check_sees_inline_code_that_runs(tmp_path):
    """The controls of the check above: words that leave Python reading options let the inline code run, and
    the run sees it; words that name a script run the script, not the code."""
    for refused in (["-u"], ["-I", "-B"], ["-W", "default"]):
        assert scope_problems(_rule("python", refused)) is not None, refused
        assert "inline-ran" in _python_then_inline(tmp_path, refused).stdout, refused
    for accepted in (["t.py"], ["-m", "mod"], ["-u", "t.py"]):
        assert scope_problems(_rule("python", accepted)) is None, accepted
        r = _python_then_inline(tmp_path, accepted)
        assert SCRIPT_RAN in r.stdout and "inline-ran" not in r.stdout, (accepted, r.stdout)


def test_an_inline_code_flag_attached_or_bundled_is_still_refused():
    """Item E, attached inline flags (cli_specs._inline_flag): only a flag standing alone was found, so
    `python -cimport os`, `python -Ic code`, `node --eval=code` and `perl -le code` passed as scoped.
    Cannot observe: an interpreter's own option that takes an argument and is not in the list."""
    for wide in (
        "Bash(python -cprint pytest)",
        "Bash(python3 -Ic x)",
        "Bash(node --eval=x tests)",
        "Bash(node --print=x tests)",
        "Bash(perl -le x)",
        "Bash(ruby -rjson x)",
        "Bash(python -W ignored.py -c x)",  # codex round 6, row 6: -W's own argument taken for the script
        "Bash(python -X dev.py -c x)",
        # codex round 7, row 4: the parser knows which options take an argument, so neither an attached
        # argument nor an option it does not know can pass for the script
        "Bash(python -Wignored.py -c x)",
        "Bash(python -IXdev.py -c x)",
        "Bash(python --check-hash-based-pycs ignored.py -c x)",
        "Bash(python -Z ignored.py -c x)",
        "Bash(python --unknown ignored.py -c x)",
        "Bash(python - pytest)",
        "Bash(node --import ignored.js -e x)",
        "Bash(ruby --verbose x.rb)",
    ):
        assert scope_problems(wide), wide
    # an inline flag is named as one, not only as an option the table lacks
    for inline in ("Bash(python -cprint pytest)", "Bash(python3 -Ic x)", "Bash(node --eval=x tests)"):
        assert "inline" in (scope_problems(inline) or ""), inline
    for fine in (
        "Bash(python -m pytest)",
        "Bash(python -Wignore -m pytest)",
        "Bash(python -B -m pytest)",
        "Bash(python -W ignore -m pytest)",
        "Bash(python -IWignore -m pytest)",
        "Bash(python -X dev -mpytest)",
        "Bash(python3.12 -OO -m pytest)",
        "Bash(py -3.12 -m pytest)",
        "Bash(python tests/run.py -c conf)",
        "Bash(node --test tests)",
        "Bash(node --import=tsx tests)",
    ):
        assert scope_problems(fine) is None, fine
