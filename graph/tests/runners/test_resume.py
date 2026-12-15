"""4.6 Sessions resume per (run, agent); gemini always starts fresh; bad ids start fresh."""

from .conftest import calls, ctx, fake_runner, inp, scenario

SID = "ee10c614-9b7d-4fbe-89be-7fbd188f33b8"


def test_second_claude_invocation_resumes(tmp_path):
    r, log = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok.json"))
    r.run(inp(), ctx(tmp_path))
    r.run(inp(), ctx(tmp_path))
    first, second = calls(log)
    assert "--resume" not in first["argv"]
    assert "--resume" in second["argv"], "the second call did not resume"  # asserted, so a lost session fails here
    assert second["argv"][second["argv"].index("--resume") + 1] == SID


def test_sessions_are_per_agent_and_run(tmp_path):
    r, log = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok.json"))
    r.run(inp(agent="planner"), ctx(tmp_path, agent="planner"))
    r.run(inp(agent="coder"), ctx(tmp_path, agent="coder"))
    assert all("--resume" not in c["argv"] for c in calls(log))


def test_codex_resumes_with_exec_resume(tmp_path):
    sc = scenario(tmp_path, stdout="codex/ok.stdout.jsonl", last_message="codex/ok.last.txt")
    r, log = fake_runner(tmp_path, "codex-cli", sc, permission="edit")
    r.run(inp(), ctx(tmp_path))
    r.run(inp(), ctx(tmp_path))
    second = calls(log)[1]["argv"]
    assert second[0:2] == ["exec", "resume"] and "0198f1c2-7a55-7d20-9a3b-1f2e3d4c5b6a" in second
    assert "sandbox_mode=workspace-write" in second


def test_opencode_resumes_with_session_flag(tmp_path):
    r, log = fake_runner(tmp_path, "opencode-cli", scenario(tmp_path, stdout="opencode/ok.stdout.jsonl"))
    r.run(inp(), ctx(tmp_path))
    r.run(inp(), ctx(tmp_path))
    second = calls(log)[1]["argv"]
    assert second[second.index("-s") + 1] == "ses_7f3a9b2c1d4e"


def test_gemini_always_starts_fresh(tmp_path):
    r, log = fake_runner(tmp_path, "gemini-cli", scenario(tmp_path, stdout="gemini/ok.stdout.json"))
    r.run(inp(), ctx(tmp_path))
    r.run(inp(), ctx(tmp_path))
    assert calls(log)[0]["argv"] == calls(log)[1]["argv"]


def test_malformed_session_id_is_never_used(tmp_path):
    r, log = fake_runner(tmp_path, "claude-cli", scenario(tmp_path, stdout="claude/ok.json"))
    r._sessions[("run1", "planner")] = "--yolo"
    r.run(inp(), ctx(tmp_path))
    assert "--yolo" not in calls(log)[0]["argv"] and "--resume" not in calls(log)[0]["argv"]
    assert any("rejected session id" in n for n in r.notices)
