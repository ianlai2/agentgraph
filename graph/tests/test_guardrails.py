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


def test_an_undeclared_skip_fails_the_run(tmp_path):
    """C46: Windows CI failed a test no Linux run could reach, and 8 tests skipped there unremarked. A skip
    means a platform never ran the test, so `--strict-skips` (used by check.sh) fails on any skip not
    declared, with its platforms, in tests/strict_skips.py."""
    import os

    from tests.strict_skips import EXPECTED, undeclared

    (tmp_path / "test_x.py").write_text("import pytest\n\n\ndef test_skips():\n    pytest.skip('surprise')\n")
    env = {**os.environ, "PYTHONPATH": str(GRAPH)}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "tests.strict_skips", "-p", "no:cacheprovider", "test_x.py"]
    assert subprocess.run(cmd, cwd=tmp_path, env=env, capture_output=True, text=True).returncode == 0
    strict = subprocess.run([*cmd, "--strict-skips"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert strict.returncode == 1 and "test_x.py::test_skips: Skipped: surprise" in strict.stderr, strict.stderr
    # a declared skip passes only on its own platforms; parameters don't matter
    assert undeclared([("tests/x.py::t[a-1]", "r")], "win32", {"tests/x.py::t": {"win32"}}) == []
    assert undeclared([("tests/x.py::t[a-1]", "r")], "linux", {"tests/x.py::t": {"win32"}}) != []
    for nodeid in EXPECTED:  # every declaration names a real test
        path, _, name = nodeid.partition("::")
        assert f"def {name}(" in (GRAPH / path).read_text(encoding="utf-8"), nodeid


# Real-time calls in tests/, per file. A test that waits a fixed time for something to happen is flaky on a
# slow runner (C41, C47): wait on an event or drive a fixed clock instead. Each count here is a reviewed
# budget; a new sleep or clock read fails until it is replaced, or the budget is raised in review.
REAL_TIME = {
    "tests/cli/test_serve.py": 5,  # a real `graph serve` process: polls until it answers
    "tests/core/conftest.py": 1,  # `drive`: the deadline for a run to end
    "tests/core/test_budgets.py": 1,
    "tests/core/test_cancel.py": 3,
    "tests/core/test_control.py": 2,
    "tests/core/test_human_gate.py": 1,
    "tests/core/test_idempotency.py": 2,
    "tests/core/test_leases.py": 21,  # leases expire in real time; each wait is past a lease, not a race
    "tests/core/test_retry.py": 1,
    "tests/core/test_run_records.py": 3,
    "tests/core/test_stall.py": 1,
    "tests/fakes/replay.py": 1,  # fake CLIs: their own timing is what the runner tests observe
    "tests/fakes/spawner.py": 1,
    "tests/runners/test_job.py": 4,  # real processes and GPU-hours by wall time
    "tests/runners/test_procs.py": 6,  # real process trees
    "tests/runners/test_worktree.py": 1,
    "tests/test_notify.py": 2,
}
_CLOCK = {("time", "sleep"), ("asyncio", "sleep"), ("time", "time"), ("time", "monotonic")}


def real_time_calls(tests: Path) -> dict[str, int]:
    """Per file under `tests`, the calls that read the real clock or wait on it. `from time import sleep`
    counts too: each imported name is one more way to call it."""
    import ast
    from collections import Counter

    found: Counter[str] = Counter()
    for f in sorted(tests.rglob("*.py")):
        key = f.relative_to(tests.parent).as_posix()
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                found[key] += (n.func.value.id, n.func.attr) in _CLOCK
            elif isinstance(n, ast.ImportFrom) and n.module in ("time", "asyncio"):
                found[key] += sum((n.module, a.name) in _CLOCK for a in n.names)
    return {k: v for k, v in found.items() if v}


def test_tests_wait_on_real_time_only_within_their_budget(tmp_path):
    assert real_time_calls(GRAPH / "tests") == REAL_TIME, "a test waits on real time: use an event or a fixed clock"
    # The original mistake (C41): the lost-lease test stole the lease after a fixed 0.2 s sleep.
    leases = (GRAPH / "tests" / "core" / "test_leases.py").read_text(encoding="utf-8")
    copy = tmp_path / "tests" / "core" / "test_leases.py"
    copy.parent.mkdir(parents=True)
    copy.write_text(leases + "\n\ndef test_steal():\n    time.sleep(0.2)\n", encoding="utf-8")
    assert real_time_calls(tmp_path / "tests") == {"tests/core/test_leases.py": 22}
    copy.write_text(leases + "\nfrom time import sleep\n", encoding="utf-8")
    assert real_time_calls(tmp_path / "tests") == {"tests/core/test_leases.py": 22}


def _type_checks(check_sh: str) -> set[str]:
    """The platforms `check.sh` type-checks for (a run with no platform checks only the host's)."""
    found = set()
    for line in check_sh.splitlines():
        words = line.split("#", 1)[0].split()
        if "pyright" in words:
            i = words.index("pyright")
            found.add(words[i + 2] if words[i + 1 : i + 2] == ["--pythonplatform"] else "host")
    return found


def test_types_are_checked_for_every_os_on_any_os():
    """C50: `os.killpg` behind a `hasattr` check passed pyright on Linux and failed the Windows job,
    which then never ran its tests. Each OS's type errors must show on the other OS too."""
    assert {"Linux", "Windows"} <= _type_checks((GRAPH / "scripts" / "check.sh").read_text(encoding="utf-8"))
    assert _type_checks("run uv run pyright\n") == {"host"}  # the check.sh that let C50 through
