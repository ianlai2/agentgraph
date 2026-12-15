"""4.5 Headless runner against recorded CLI output: valid, invalid, auth, rate limit, timeout, hostile goal."""

import json

import pytest

from agentgraph.core import InvalidAction, RunnerAuthError, RunnerRateLimited, RunnerTimeout
from agentgraph.runners.headless import HeadlessRunner

from .conftest import FIX, calls, ctx, fake_runner, inp, scenario

GOOD = {"notes": "planned", "send": [{"to": "coder", "content": "write it"}], "artifacts": [], "final": ""}


def test_claude_real_output_shape(tmp_path):
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok.json"), model="opus")
    res = r.run(inp(), ctx(tmp_path))
    assert res.action["final"] == "hello from probe"  # from the real recorded run
    assert res.meta["vendor"] == "anthropic" and res.meta["session_id"] == "ee10c614-9b7d-4fbe-89be-7fbd188f33b8"
    assert res.meta["tokens_out"] == 37 and res.meta["tokens_in"] > 0


@pytest.mark.parametrize(
    ("cli", "model", "sc", "vendor"),
    [
        ("claude-cli", "opus", {"stdout": "claude/ok_action.json"}, "anthropic"),
        ("claude-cli", "sonnet", {"stdout": "claude/prose_around_json.json"}, "anthropic"),
        ("codex-cli", "gpt-5", {"stdout": "codex/ok.stdout.jsonl", "last_message": "codex/ok.last.txt"}, "openai"),
        ("gemini-cli", "gemini-2.5-pro", {"stdout": "gemini/ok.stdout.json"}, "google"),
        # the vendor is the model's, not the CLI's: opencode driving an Anthropic model is anthropic
        ("opencode-cli", "anthropic/claude-sonnet-4-5", {"stdout": "opencode/ok.stdout.jsonl"}, "anthropic"),
    ],
)
def test_valid_output_becomes_an_action(tmp_path, cli, model, sc, vendor):
    r, _ = fake_runner(tmp_path, cli, scenario(tmp_path, **sc), model=model)
    res = r.run(inp(), ctx(tmp_path))
    assert res.action == GOOD and res.meta["vendor"] == vendor
    assert res.meta["tokens_in"] and res.meta["tokens_out"]


def test_unparseable_output_is_an_invalid_action(tmp_path, monkeypatch):
    monkeypatch.setenv("MONITOR_TOKEN", "the-monitor-secret")
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/invalid.json"))
    with pytest.raises(InvalidAction) as e:
        r.run(inp(), ctx(tmp_path))
    assert "claude" in str(e.value) and "data loader" in str(e.value) and len(str(e.value)) < 700


@pytest.mark.parametrize(
    ("cli", "sc"),
    [
        ("claude-cli", {"stdout": "claude/auth_error.json", "exit": 1}),
        ("codex-cli", {"stdout": "codex/auth_error.stdout.jsonl", "stderr": "codex/auth_error.stderr.txt", "exit": 1}),
        ("gemini-cli", {"stderr": "gemini/auth_error.stderr.txt", "exit": 41}),
    ],
)
def test_auth_failures_are_classified(tmp_path, cli, sc):
    r, _ = fake_runner(tmp_path, cli, scenario(tmp_path, **sc))
    with pytest.raises(RunnerAuthError):
        r.run(inp(), ctx(tmp_path))


def test_rate_limits_are_classified(tmp_path):
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/rate_limited.json", exit=1))
    with pytest.raises(RunnerRateLimited):
        r.run(inp(), ctx(tmp_path))


def test_timeout_kills_and_raises(tmp_path):
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok.json", sleep=30), timeout=1)
    with pytest.raises(RunnerTimeout):
        r.run(inp(), ctx(tmp_path))


@pytest.mark.parametrize("cli", ["claude-cli", "codex-cli", "gemini-cli"])
def test_hostile_goal_goes_on_stdin_only(tmp_path, cli):
    goal = '--dangerously-bypass-approvals-and-sandbox "; rm -rf ~ & echo ' + "x" * 20_000
    sc = scenario(tmp_path, stdout="claude/ok_action.json")
    r, log = fake_runner(tmp_path, cli, sc)
    built = r.command(ctx(tmp_path), "<scratch>").argv
    try:
        r.run(inp(goal), ctx(tmp_path))
    except Exception:  # noqa: BLE001 - only the argv and stdin matter here
        pass
    (call,) = calls(log)
    assert goal in call["stdin"]
    assert not any("rm -rf" in a or "x" * 100 in a for a in call["argv"])
    fixed = [a for a in built[4:] if "<scratch>" not in a]  # drop the fake exe prefix (4 items)
    assert [a for a in call["argv"] if "agentgraph-" not in a] == fixed


def test_opencode_prompt_is_an_attached_file(tmp_path):
    r, log = fake_runner(tmp_path, "opencode-cli", scenario(tmp_path, stdout="opencode/ok.stdout.jsonl"))
    r.run(inp("--auto please"), ctx(tmp_path))
    (call,) = calls(log)
    assert call["stdin"] == "" and "--auto please" not in " ".join(call["argv"])
    assert call["argv"][-2:] == ["--", "Follow the instructions in the attached file."]


def test_child_gets_the_allowlisted_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("NTFY_TOKEN", "tk_x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    r, log = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok_action.json"))
    r.run(inp(), ctx(tmp_path))
    keys = calls(log)[0]["env_keys"]
    assert "NTFY_TOKEN" not in keys and "ANTHROPIC_API_KEY" not in keys


def test_generated_settings_reach_the_cli(tmp_path):
    seen = {}
    r, log = fake_runner(
        tmp_path,
        "claude-cli",
        scenario(tmp_path, stdout="claude/ok_action.json"),
        permission="edit",
        test_command="pytest -q",
    )

    real_run = r.run

    def spy(i, c):
        res = real_run(i, c)
        argv = calls(log)[0]["argv"]
        seen["settings_arg"] = argv[argv.index("--settings") + 1]
        return res

    spy(inp(), ctx(tmp_path))
    assert seen["settings_arg"].endswith("claude-settings.json")
    assert json.dumps("pytest -q")[1:-1] not in " ".join(calls(log)[0]["argv"])


def test_raw_output_is_kept_redacted_when_asked(tmp_path, monkeypatch):
    """AGENTGRAPH_RAW_DIR keeps each invocation's raw stdout, so fixtures can be refreshed from a real run."""
    secret = "sk-ant-api03-" + "x" * 40
    out = tmp_path / "out.json"
    real = json.loads((FIX / "claude" / "ok_action.json").read_text(encoding="utf-8"))
    real["note"] = f"leaked {secret} here"
    out.write_text(json.dumps(real), encoding="utf-8")
    raw = tmp_path / "raw"
    monkeypatch.setenv("AGENTGRAPH_RAW_DIR", str(raw))
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout=str(out)))
    r.run(inp(), ctx(tmp_path))
    r.run(inp(), ctx(tmp_path))
    files = sorted(p.name for p in raw.iterdir())
    assert files == ["claude-cli-planner-a1-001.stdout", "claude-cli-planner-a1-002.stdout"]
    text = (raw / files[0]).read_text(encoding="utf-8")
    assert secret not in text and json.loads(text)["session_id"] == real["session_id"]


def test_no_raw_output_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_RAW_DIR", raising=False)
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok_action.json"))
    r.run(inp(), ctx(tmp_path))
    assert not (tmp_path / "raw").exists()


@pytest.mark.parametrize(
    ("fixture", "session", "sends"),
    [
        ("claude/real_run1_coordinator.json", "9ce96a86-3b54-47ca-b67e-2ca340c785bb", ["implementer", "verifier"]),
        ("claude/real_run1_implementer.json", "45dfb892-2e49-4f5a-8a86-8439c828a195", ["verifier", "coordinator"]),
    ],
)
def test_real_agent_turns_from_the_first_real_run_parse(tmp_path, fixture, session, sends):
    """Whole real `claude -p` replies from 8.2 run 1 (one with a permission denial in it)."""
    r, _ = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout=fixture))
    res = r.run(inp(), ctx(tmp_path))
    assert [s["to"] for s in res.action["send"]] == sends
    assert res.meta["session_id"] == session
    assert res.meta["tokens_in"] > 10_000 and res.meta["tokens_out"] > 500


@pytest.mark.parametrize("char", ["&", "%", "^", "!"])
@pytest.mark.parametrize("shim", ["claude.cmd", "CLAUDE.BAT"])
def test_a_cmd_shim_is_refused_a_workdir_cmd_would_reparse(tmp_path, char, shim):
    """Runner hardening 1.5: Windows runs a `.cmd` or `.bat` through cmd.exe, which re-parses `&`, `%`, `^` and
    `!` in its working directory and arguments. A workdir holding one is refused before anything starts."""
    from agentgraph.core import RunnerError
    from agentgraph.runners.procs import ProcResult

    work = tmp_path / f"a{char}b"
    work.mkdir()
    started = []

    def fake(*a, **k):  # an ended process, so a start that was not refused runs on to its own error
        started.append(a)
        return ProcResult(1, "", "boom", 0.0)

    runner = HeadlessRunner("claude-cli", exe=[str(tmp_path / shim)], cli_version="2.1.340")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr("agentgraph.runners.headless.run_tree", fake)
    try:
        with pytest.raises(RunnerError, match="cmd.exe"):
            runner.run(inp(), ctx(work))
    finally:
        monkeypatch.undo()
    assert started == []


def test_a_cmd_shim_runs_in_an_ordinary_workdir(tmp_path, monkeypatch):
    from agentgraph.runners.procs import ProcResult

    started = []

    def fake(argv, **kw):
        started.append(argv)
        return ProcResult(1, "", "boom", 0.0)

    monkeypatch.setattr("agentgraph.runners.headless.run_tree", fake)
    runner = HeadlessRunner("claude-cli", exe=[str(tmp_path / "claude.cmd")], cli_version="2.1.340")
    with pytest.raises(Exception, match="boom"):
        runner.run(inp(), ctx(tmp_path))
    assert started
