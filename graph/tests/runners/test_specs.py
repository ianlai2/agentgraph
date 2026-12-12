"""4.8 Runner specs are validated before anything runs: unknown runner, missing CLI, version pin."""

import os
import sys

import pytest

from agentgraph.runners.specs import make_runner


def fake_cli(tmp_path, name: str, version_line: str) -> str:
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    if sys.platform == "win32":
        (d / f"{name}.cmd").write_text(f"@echo {version_line}\r\n")
    else:
        p = d / name
        p.write_text(f"#!/bin/sh\necho '{version_line}'\n")
        p.chmod(0o755)
    return str(d)


def test_missing_cli_fails_naming_agent_and_cli(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises((ValueError, OSError)) as e:
        make_runner("researcher", "gemini-cli:gemini-2.5-pro", path=str(empty))
    # refused by name before anything starts, not an error from starting a CLI that is not there
    assert e.type is ValueError and "researcher" in str(e.value) and "`gemini`" in str(e.value), e.value


def test_unknown_runner(tmp_path):
    with pytest.raises(ValueError, match="unknown runner 'cursor-cli'"):
        make_runner("a", "cursor-cli:x")


def test_pinned_version_has_no_warning(tmp_path):
    path = fake_cli(tmp_path, "claude", "2.1.340 (Claude Code)")
    warnings: list[str] = []
    r = make_runner("planner", "claude-cli:opus", "edit", path=path, warnings=warnings)
    assert warnings == [] and r.cli_version == "2.1.340" and r.model == "opus" and r.permission == "edit"
    assert os.path.dirname(r.exe[0]) == path


def test_other_version_runs_unpinned_with_a_warning(tmp_path):
    path = fake_cli(tmp_path, "claude", "2.1.303 (Claude Code)")
    warnings: list[str] = []
    r = make_runner("planner", "claude-cli:opus", path=path, warnings=warnings)
    assert r.cli_version == "2.1.303"
    assert len(warnings) == 1 and "unpinned" in warnings[0] and "2.1.340" in warnings[0]
