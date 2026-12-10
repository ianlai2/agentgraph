"""Guardrails: no LLM SDK imports (ruff TID251) and core layering (import-linter)."""

import shutil
import subprocess
import sys
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
BIN = Path(sys.executable).parent
FIX_MSG = "agentgraph never calls LLM APIs"


def _ruff(*args: str, cwd: Path = GRAPH) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(BIN / "ruff"), *args], cwd=cwd, capture_output=True, text=True)


def test_sdk_import_banned(tmp_path):
    for mod in ("anthropic", "openai", "google.genai", "google.generativeai"):
        bad = GRAPH / "agentgraph" / f"_tmp_banned_{mod.replace('.', '_')}.py"
        bad.write_text(f"import {mod}\n")
        try:
            r = _ruff("check", "--select", "TID251", "--output-format", "concise", str(bad))
        finally:
            bad.unlink()
        assert r.returncode != 0, mod
        assert FIX_MSG in r.stdout, r.stdout


def test_sdk_ban_proven_on_real_case(tmp_path):
    """The real legacy provider module fails the ban once its ignore is removed."""
    legacy = GRAPH / "agentgraph" / "legacy_providers.py"
    if not legacy.exists():  # task 4.11 deleted it; the ignore list must then be empty
        text = (GRAPH / "pyproject.toml").read_text()
        assert "legacy_providers" not in text
        return
    r = _ruff("check", "--select", "TID251", "--isolated", "--config", _ban_only_config(), str(legacy))
    assert r.returncode != 0 and FIX_MSG in r.stdout, r.stdout


def _ban_only_config() -> str:
    import tomllib

    cfg = tomllib.loads((GRAPH / "pyproject.toml").read_text())
    banned = cfg["tool"]["ruff"]["lint"]["flake8-tidy-imports"]["banned-api"]
    items = ", ".join(f'"{k}" = {{ msg = "{v["msg"]}" }}' for k, v in banned.items())
    return f"lint.flake8-tidy-imports.banned-api = {{ {items} }}"


def test_core_layering(tmp_path):
    work = tmp_path / "graph"
    shutil.copytree(GRAPH, work, ignore=shutil.ignore_patterns(".venv", "__pycache__", ".*_cache"))
    ok = subprocess.run([str(BIN / "lint-imports")], cwd=work, capture_output=True, text=True)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    for target in ("runners", "console", "cli", "notify", "serve", "examples"):
        mod = work / "agentgraph" / "core" / "_tmp_violation.py"
        mod.write_text(f"import agentgraph.{target}\n")
        r = subprocess.run([str(BIN / "lint-imports")], cwd=work, capture_output=True, text=True)
        assert r.returncode != 0, f"core importing {target} was not caught"
        assert "BROKEN" in r.stdout
