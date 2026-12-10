"""Review risk 15: the `--version` probe ran the CLI with your whole environment, tokens included."""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

from agentgraph.runners.specs import check_cli

GRAPH = Path(__file__).resolve().parents[2]
SECRETS = {"ANTHROPIC_API_KEY": "sk-ant-probe-0123456789", "SOME_SERVICE_TOKEN": "tok-0123456789abcdef"}


def fake_claude(tmp_path: Path) -> Path:
    """A `claude` on PATH that records the environment it was started with."""
    seen = tmp_path / "seen.json"
    script = tmp_path / "probe.py"
    script.write_text(
        f"import json, os\njson.dump(dict(os.environ), open({str(seen)!r}, 'w'))\nprint('2.1.340 (Claude Code)')\n"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if sys.platform == "win32":
        (bin_dir / "claude.cmd").write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = bin_dir / "claude"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        exe.chmod(0o755)
    return bin_dir


def test_check_cli_probes_with_the_child_environment(tmp_path, monkeypatch):
    bin_dir = fake_claude(tmp_path)
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    res = check_cli("planner", "claude-cli", path=str(bin_dir))
    assert res.version == "2.1.340"
    leaked = sorted(set(SECRETS) & set(json.loads((tmp_path / "seen.json").read_text())))
    assert not leaked, f"the version probe saw {leaked}"  # names only: never print an environment


def test_verify_graphs_doctor_probes_with_the_child_environment(tmp_path, monkeypatch):
    bin_dir = fake_claude(tmp_path)
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ["PATH"])
    spec = importlib.util.spec_from_file_location("verify_graph_under_test", GRAPH / "scripts" / "verify_graph.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.doctor()
    leaked = sorted(set(SECRETS) & set(json.loads((tmp_path / "seen.json").read_text())))
    assert not leaked, f"verify_graph's doctor saw {leaked}"
