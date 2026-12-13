"""Guardrails: no LLM SDK imports (ruff TID251) and core layering (import-linter)."""

import ast
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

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


def test_every_test_of_a_module_skipped_on_windows_is_declared():
    """G8: a test added to a module that skips on Windows as a whole (its `pytestmark`) passed every Linux
    run and failed only the Windows leg, as an undeclared skip. Each test function of such a module is
    declared for win32 in tests/strict_skips.py, checked here on any system."""
    import ast

    from tests.strict_skips import EXPECTED

    missing = []
    for path in sorted((GRAPH / "tests").rglob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        marks = [n for n in tree.body if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in n.targets)]  # fmt: skip
        if not any("win32" in ast.unparse(m.value) for m in marks):
            continue
        rel = path.relative_to(GRAPH).as_posix()
        tests = [fn.name for fn in tree.body if isinstance(fn, ast.FunctionDef) and fn.name.startswith("test_")]
        missing += [f"{rel}::{t}" for t in tests if "win32" not in EXPECTED.get(f"{rel}::{t}", ())]
    assert not missing, f"skipped on Windows by their module, and not declared: {missing}"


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


XFAIL = "@pytest.mark.xfail(reason='later')"


@pytest.mark.parametrize(
    ("source", "named"),
    [
        ("import pytest\n\npytest.skip('gone', allow_module_level=True)\n\n\ndef test_a():\n    pass\n", "test_x.py: "),
        (
            f"import pytest\n\n\n{XFAIL}\ndef test_a():\n    assert False\n",
            "test_x.py::test_a: ",
        ),
        (f"import pytest\n\n\n{XFAIL}\ndef test_a():\n    pass\n", "test_x.py::test_a: "),
        ("import pytest\n\n\ndef test_a():\n    pytest.xfail('later')\n", "test_x.py::test_a: "),
    ],
    ids=["module-skip", "xfail", "xpass", "imperative-xfail"],
)
def test_a_skip_at_collection_or_an_xfail_is_undeclared_too(tmp_path, source, named):
    """A module skipped while it is collected never ran a test, and an xfail is a test allowed to fail: both
    are skips by another name, so `--strict-skips` fails on them unless they are declared."""
    import os

    (tmp_path / "test_x.py").write_text(source)
    env = {**os.environ, "PYTHONPATH": str(GRAPH)}
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "tests.strict_skips", "-p", "no:cacheprovider", "test_x.py"]
    strict = subprocess.run([*cmd, "--strict-skips"], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert strict.returncode == 1 and named in strict.stderr, strict.stdout + strict.stderr


# Real-time calls in tests/, per file and kind. A test that waits a fixed time for something to happen is
# flaky on a slow runner (C37, C41, C47): wait on an event or drive a fixed clock instead. Each count is a
# reviewed budget, and it only goes down: a count below its budget fails too, so the budget is lowered in
# the same change, and `tests/repo/test_wait_budget.py` fails a PR that raises one against its base.
REAL_TIME: dict[str, dict[str, int]] = {
    "tests/cli/test_serve.py": {"clock": 4, "poll": 1},  # a real `graph serve` process: polls until it answers
    "tests/core/conftest.py": {"clock": 1, "timed-wait": 1},  # `drive`: the deadline for a run to end
    "tests/core/test_budgets.py": {"poll": 1},
    "tests/core/test_cancel.py": {"timed-wait": 1},  # C85 sweep: the heartbeat is scripted; one capped event wait
    "tests/core/test_control.py": {"poll": 1, "sleep": 1, "timed-wait": 2},
    "tests/core/test_human_gate.py": {"sleep": 1},
    "tests/core/test_idempotency.py": {"poll": 1, "sleep": 1},
    # the heartbeat's sleep and clock are scripted (C85): what is left is `_until`, one capped wait on an event
    "tests/core/test_leases.py": {"timed-wait": 1},
    "tests/core/test_retry.py": {"clock": 1, "timed-wait": 1},
    "tests/core/test_run_records.py": {"sleep": 3, "timed-wait": 3},
    "tests/fakes/replay.py": {"sleep": 1},  # fake CLIs: their own timing is what the runner tests observe
    "tests/fakes/spawner.py": {"sleep": 1},  # fake CLIs: their own timing is what the runner tests observe
    "tests/runners/test_job.py": {"clock": 2, "sleep": 2, "timed-wait": 2},  # real processes and GPU-hours by wall time
    "tests/runners/test_procs.py": {"clock": 4, "poll": 1, "sleep": 1},  # real process trees
    "tests/test_demo_scripted.py": {"timed-wait": 2},
    "tests/test_notify.py": {"sleep": 2},
}
_CLOCK_MODULES = {"time", "asyncio", "concurrent.futures"}
_SLEEPS = {("time", "sleep"), ("asyncio", "sleep")}
_CLOCKS = {
    ("time", "time"),
    ("time", "monotonic"),
    ("time", "perf_counter"),
    ("time", "time_ns"),
    ("time", "monotonic_ns"),
}
_TIMED = {"wait", "wait_for", "get", "join", "acquire", "result"}  # with a timeout: a wait bounded by real time
# Functions that wait bounded by a timeout, however they are named (codex's whole-PR read of PR 5, row 2.5)
_TIMED_FUNCS = {("asyncio", "wait_for"), ("asyncio", "wait"), ("concurrent.futures", "wait")}
KINDS = ("sleep", "poll", "clock", "timed-wait")


def _resolve(func, aliases: dict[str, tuple[str, str]], modules: dict[str, str]) -> tuple[str, str] | None:
    """What a call target is, as (module, name), through `import time as t`, `from time import sleep as s`,
    `from time import *` and `nap = time.sleep`."""
    import ast

    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id in modules:
        return modules[func.value.id], func.attr
    if isinstance(func, ast.Name) and func.id in aliases:
        return aliases[func.id]
    return None


def real_time_calls(tests: Path) -> dict[str, dict[str, int]]:
    """Per file under `tests`, per kind, the calls that wait on or read the real clock:
    - `sleep`: a fixed sleep outside a loop (C41's mistake: wait 0.2 s and hope the other side is ready);
    - `poll`: a sleep inside a loop (waits for a condition, still on real time);
    - `clock`: a read of the real clock;
    - `timed-wait`: a wait bounded by a timeout (`Event.wait(t)`, `wait_for(..., t)`, `q.get(timeout=t)`).
    Aliases count as the name they stand for, and a call through `from time import *` counts too."""
    import ast
    from collections import Counter

    found: dict[str, Counter[str]] = {}
    for f in sorted(tests.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        modules = {m: m for m in _CLOCK_MODULES}  # local name -> module
        aliases: dict[str, tuple[str, str]] = {}  # local name -> (module, name)
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name in _CLOCK_MODULES:
                        modules[a.asname or a.name] = a.name
            elif isinstance(n, ast.ImportFrom) and n.module in _CLOCK_MODULES:
                for a in n.names:
                    if a.name == "*":
                        names = [x for m, x in _SLEEPS | _CLOCKS | _TIMED_FUNCS if m == n.module]
                        aliases.update({x: (n.module, x) for x in names})
                    else:
                        aliases[a.asname or a.name] = (n.module, a.name)
        for n in ast.walk(tree):  # `nap = time.sleep` (a second pass: the imports are known now)
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                target = _resolve(n.value, aliases, modules)
                if target in _SLEEPS | _CLOCKS | _TIMED_FUNCS:
                    aliases[n.targets[0].id] = target
        counts: Counter[str] = Counter()
        loops = [n for n in ast.walk(tree) if isinstance(n, (ast.While, ast.For, ast.AsyncFor))]
        in_loop = {id(c) for loop in loops for c in ast.walk(loop) if c is not loop}
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            what = _resolve(n.func, aliases, modules)
            if what in _SLEEPS:
                counts["poll" if id(n) in in_loop else "sleep"] += 1
            elif what in _CLOCKS:
                counts["clock"] += 1
            elif what in _TIMED_FUNCS:  # by any name: `bounded = asyncio.wait_for`, `from asyncio import wait as w`
                timeout = any(k.arg == "timeout" for k in n.keywords)
                counts["timed-wait"] += timeout or (what[1] == "wait_for" and len(n.args) == 2)
            elif (
                isinstance(n.func, ast.Attribute)
                and n.func.attr in _TIMED
                and not isinstance(n.func.value, ast.Constant)  # C56: `"\n".join(x)` waits on nothing
            ):
                timeout = any(k.arg == "timeout" for k in n.keywords)
                positional = n.func.attr in ("wait", "join", "result") and len(n.args) == 1
                positional |= n.func.attr == "wait_for" and len(n.args) == 2
                counts["timed-wait"] += timeout or positional
        if counts := Counter({k: v for k, v in counts.items() if v}):
            found[f.relative_to(tests.parent).as_posix()] = counts
    return {k: dict(sorted(v.items())) for k, v in found.items()}


LIMIT_BUILDERS = ("Limits", "fast_limits", "make_orc")  # the ways a test builds a run's limits


def real_clock_runs(tests: Path) -> dict[str, int]:
    """Per file under `tests`, the calls that reach a run on the real clock:
    - a call that builds a run's limits (LIMIT_BUILDERS) naming no `clock`; one that passes `**` on is its
      caller's, so it is counted where the call names no clock;
    - an `Orchestrator(...)` given no limits;
    - a call of a test helper that makes either, at any depth, defined in the file or imported by name from
      another file under `tests`;
    - each under another name: an import's `as`, a module-level `x = name`, or a module's attribute (`m.Limits`);
    - a call whose `**` expansion the rule cannot read (anything but the enclosing function's own `**` parameter,
      which passes it on, or a dict literal with string keys) counts as one on the real clock (codex round 17).
    What no rule over tests can see: product code that reads the clock itself, whatever clock its run was
    given (a lock's wait, a process poll), and a helper reached other than by its name or one of those aliases
    (a fixture passed around, `getattr`, a lambda, an alias made inside a function).
    Stated limits (codex round 18, rows 3 and 4; the owner decided the rule stays as it is): a test helper
    called through a module's attribute (`m.helper()`) is not followed, and a function's own `**` parameter
    passed on is trusted even after the function removed `clock` from it. The rule guards against an accidental
    real-time wait, not against a helper written to hide one."""
    import ast

    trees = {f: ast.parse(f.read_text(encoding="utf-8")) for f in sorted(tests.rglob("*.py"))}
    by_module = {".".join(f.relative_to(tests.parent).with_suffix("").parts): f for f in trees}
    defs = {
        f: {n.name for n in t.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))} for f, t in trees.items()
    }
    imported: dict[Path, dict[str, tuple[Path, str]]] = {f: {} for f in trees}
    renamed: dict[Path, dict[str, str]] = {f: {} for f in trees}  # a local name for another: `as`, `x = name`
    passed_on: dict[int, str | None] = {}  # each call's enclosing function's `**` parameter
    in_builder: set[int] = set()  # calls inside a builder's own definition: its caller names the clock
    for f, t in trees.items():
        for n in ast.walk(t):
            if isinstance(n, ast.ImportFrom):
                renamed[f].update({a.asname: a.name for a in n.names if a.asname})
                if n.module in by_module:
                    imported[f].update({a.asname or a.name: (by_module[n.module], a.name) for a in n.names})
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):  # outer first, so the innermost wins
                kw = n.args.kwarg.arg if n.args.kwarg else None
                passed_on.update({id(c): kw for c in ast.walk(n) if isinstance(c, ast.Call)})
                if n.name in LIMIT_BUILDERS:
                    in_builder.update(id(c) for c in ast.walk(n) if isinstance(c, ast.Call))
        for n in t.body:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name):
                renamed[f].update({x.id: n.value.id for x in n.targets if isinstance(x, ast.Name)})

    def local(f: Path, name: str) -> str:
        seen = set()
        while name in renamed[f] and name not in seen and name not in imported[f]:
            seen.add(name)
            name = renamed[f][name]
        return name

    def named(f: Path, call: ast.Call) -> str | None:
        if isinstance(call.func, ast.Attribute):
            return call.func.attr
        if not isinstance(call.func, ast.Name):
            return None
        name = local(f, call.func.id)
        return imported[f][name][1] if name in imported[f] else renamed[f].get(name, name)

    def callee(f: Path, call: ast.Call) -> tuple[Path, str] | None:
        if not isinstance(call.func, ast.Name):
            return None
        name = local(f, call.func.id)
        return (f, name) if name in defs[f] else imported[f].get(name)

    passers: dict[tuple[Path, str], str] = {}  # helpers that pass `**` on to a builder, with what it must name

    def needs(f: Path, call: ast.Call) -> str | None:
        """What a call must name to give its run a clock, if it builds one."""
        name = named(f, call)
        if name in LIMIT_BUILDERS:
            return "clock"
        if name == "Orchestrator" and len(call.args) < 3:
            return "limits"
        return passers.get(callee(f, call))  # pyright: ignore[reportArgumentType]

    def keywords(call: ast.Call) -> tuple[set[str], bool]:
        """The keywords a call names (any other `**` names none) and whether it passes its function's `**` on."""
        names, passes = set(), False
        for k in call.keywords:
            v = k.value
            if k.arg is not None:
                names.add(k.arg)
            elif isinstance(v, ast.Name) and v.id == passed_on.get(id(call)):
                passes = True
            elif isinstance(v, ast.Dict) and all(
                isinstance(x, ast.Constant) and isinstance(x.value, str) for x in v.keys
            ):
                names |= {x.value for x in v.keys if isinstance(x, ast.Constant)}
        return names, passes

    def builds(f: Path, call: ast.Call) -> bool:
        need = needs(f, call)
        if need is None or id(call) in in_builder:
            return False
        names, passes = keywords(call)
        return not passes and need not in names  # passed on: the caller's call is the one counted

    def passes_on(f: Path, call: ast.Call) -> str | None:
        need = needs(f, call)
        names, passes = keywords(call)
        return need if need is not None and passes and need not in names else None

    helpers: set[tuple[Path, str]] = set()

    def reaching(f: Path, node: ast.AST) -> list[ast.Call]:
        return [c for c in ast.walk(node) if isinstance(c, ast.Call) and (builds(f, c) or callee(f, c) in helpers)]

    grew = True
    while grew:  # a helper that calls one, or passes `**` on to a builder, is one too, at any depth
        grew = False
        for f, t in trees.items():
            for d in t.body:
                if not isinstance(d, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                calls = [c for c in ast.walk(d) if isinstance(c, ast.Call)]
                passing = next((k for c in calls if (k := passes_on(f, c))), None)
                if (f, d.name) not in passers and passing:
                    passers[(f, d.name)] = passing
                    grew = True
                if (f, d.name) not in helpers and reaching(f, d):
                    helpers.add((f, d.name))
                    grew = True
    found = {f.relative_to(tests.parent).as_posix(): len(reaching(f, t)) for f, t in trees.items()}
    return {k: v for k, v in found.items() if v}


# C41's original steal, before its fix: wait a fixed 0.2 s and hope the worker holds the lease by then.
C41_STEAL = """

async def steal(orc, run_id):
    await asyncio.sleep(0.2)  # another worker takes the lease (simulated reclaim)
    orc.store.db.execute("UPDATE messages SET attempts=attempts+1 WHERE run_id=?", (run_id,))
"""
# Each way round a detector that matched names (steering's review of 9ab7eab, risk 6), with the kind it adds.
BYPASSES = {
    "import time as t\n\n\ndef f():\n    t.sleep(0.2)\n": "sleep",
    "from time import *\n\n\ndef f():\n    sleep(0.2)\n": "sleep",
    "from time import sleep as nap\n\n\ndef f():\n    nap(0.2)\n": "sleep",
    "import time\n\nnap = time.sleep\n\n\ndef f():\n    nap(0.2)\n": "sleep",
    "import asyncio\n\n\nasync def f(x):\n    await asyncio.wait_for(x, timeout=0.2)\n": "timed-wait",
    "def f(ev):\n    ev.wait(0.2)\n": "timed-wait",
    "def f(q):\n    q.get(timeout=0.2)\n": "timed-wait",
    "import time\n\n\ndef f(ready):\n    while not ready():\n        time.sleep(0.01)\n": "poll",
    "import time\n\n\ndef f():\n    return time.perf_counter()\n": "clock",
    # codex's whole-PR read of PR 5, row 2.5: a timed wait called by a bare name was not counted
    "from asyncio import wait_for as bounded\n\n\nasync def f(x):\n    await bounded(x, 0.2)\n": "timed-wait",
    "from asyncio import wait_for\n\n\nasync def f(x):\n    await wait_for(x, timeout=0.2)\n": "timed-wait",
    "from asyncio import *\n\n\nasync def f(x):\n    await wait_for(x, 0.2)\n": "timed-wait",
    "import asyncio\n\nbounded = asyncio.wait_for\n\n\nasync def f(x):\n    await bounded(x, 0.2)\n": "timed-wait",
    "from asyncio import wait as settle\n\n\nasync def f(xs):\n    await settle(xs, timeout=0.2)\n": "timed-wait",
    "from concurrent.futures import wait as settle\n\n\ndef f(xs):\n    settle(xs, timeout=0.2)\n": "timed-wait",
}


def test_tests_wait_on_real_time_only_within_their_budget(tmp_path):
    assert real_time_calls(GRAPH / "tests") == REAL_TIME, "a test waits on real time: use an event or a fixed clock"


def test_the_wait_budget_fails_on_the_original_flaky_test_and_every_bypass(tmp_path):
    """C41 and C47 (steering's F4): the lost-lease test stole the lease after a fixed sleep. Put back into
    today's file, that sleep is over budget. So is each way round the old name-matching detector."""
    leases = (GRAPH / "tests" / "core" / "test_leases.py").read_text(encoding="utf-8")
    copy = tmp_path / "tests" / "core" / "test_leases.py"
    copy.parent.mkdir(parents=True)
    copy.write_text(leases + C41_STEAL, encoding="utf-8")
    got = real_time_calls(tmp_path / "tests")["tests/core/test_leases.py"]
    assert got["sleep"] == REAL_TIME["tests/core/test_leases.py"].get("sleep", 0) + 1
    for i, (source, kind) in enumerate(BYPASSES.items()):
        f = tmp_path / "tests" / f"test_bypass_{i}.py"
        f.write_text(source, encoding="utf-8")
        assert real_time_calls(tmp_path / "tests").get(f"tests/test_bypass_{i}.py") == {kind: 1}, source


def test_a_string_join_is_not_a_wait_but_a_thread_join_is(tmp_path):
    """C56: `"\\n".join(lines)` was counted as a timed wait (a `join` with one argument), which made a
    test helper that waits on nothing look over budget. A literal's method is never a wait."""
    f = tmp_path / "tests" / "test_joins.py"
    f.parent.mkdir()
    f.write_text('def f(t, lines):\n    "\\n".join(lines)\n    ", ".join(lines)\n    t.join(5)\n')
    assert real_time_calls(tmp_path / "tests")["tests/test_joins.py"] == {"timed-wait": 1}


# Where a test reaches a run on the real clock, per file: the run's leases, polls, stall and retries then
# follow a loaded runner's real time (G9: the gate-reads tests at 7c3d147). Each count is a reviewed budget
# that only goes down, like REAL_TIME; `tests/repo/test_wait_budget.py` fails a PR that raises one.
REAL_CLOCK_RUNS: dict[str, int] = {
    "tests/cli/test_commands.py": 2,
    "tests/core/test_budgets.py": 14,
    "tests/core/test_control.py": 4,
    "tests/core/test_edges.py": 5,
    "tests/core/test_final_gate.py": 14,
    "tests/core/test_gate_isolation.py": 3,
    "tests/core/test_human_gate.py": 1,
    "tests/core/test_idempotency.py": 2,
    "tests/core/test_preconditions.py": 9,
    "tests/core/test_reserved_artifacts.py": 2,
    "tests/core/test_retry.py": 4,
    "tests/core/test_run_ends.py": 7,
    "tests/core/test_run_records.py": 7,
    "tests/core/test_vendor_gate.py": 7,
    "tests/runners/test_contract.py": 1,
    "tests/runners/test_env.py": 1,
    "tests/runners/test_handoff.py": 6,
    "tests/runners/test_job.py": 3,
    "tests/runners/test_permissions.py": 16,
    "tests/runners/test_vendor_from_model.py": 4,
    "tests/test_console_api.py": 1,
    "tests/test_demo_scripted.py": 2,
}


def test_tests_reach_a_run_on_the_real_clock_only_within_their_budget():
    assert real_clock_runs(GRAPH / "tests") == REAL_CLOCK_RUNS, "a test drives a run on the real clock: pass a clock"


GATE_READS_AT_7C3D147 = ", clock=StepClock()"  # what G9 added to each of the two runs in test_gate_reads.py

HELPER_BYPASSES = {
    # a helper imported from another test file, two calls deep
    "from tests.helpers import go\n\n\ndef test_x():\n    go()\n": 1,
    # a fixture-made run with no clock, and an orchestrator given no limits at all
    "def test_x(make_orc):\n    make_orc([])\n": 1,
    "from agentgraph.core import Orchestrator\n\n\ndef test_x():\n    Orchestrator([], 'm.db')\n": 1,
    # limits passed on with `**` are the caller's: counted where the call names no clock
    "from tests.core.conftest import fast_limits\n\n\ndef mk(**kw):\n    return fast_limits(**kw)\n\n\n"
    "def test_x():\n    mk()\n    mk(clock=lambda: 0.0)\n": 1,
    # codex round 17, row 2: an expansion the rule cannot read is a run on the real clock
    "from tests.core.conftest import fast_limits\n\n\ndef test_x():\n    fast_limits(**{})\n": 1,
    "from tests.core.conftest import fast_limits\n\n\ndef test_x(opts):\n    fast_limits(**opts)\n": 1,
    "from tests.core.conftest import fast_limits\n\n\ndef test_x():\n    fast_limits(**{'clock': lambda: 0.0})\n"
    "    fast_limits()\n": 1,
    # codex round 17, row 3: a builder or an orchestrator under another name, imported or assigned
    "from tests.core.conftest import fast_limits as limits\n\n\ndef test_x():\n    limits()\n": 1,
    "from agentgraph.core import Orchestrator as Orc\n\n\ndef test_x():\n    Orc([], 'm.db')\n": 1,
    "from tests.core.conftest import fast_limits\n\nlimits = fast_limits\n\n\ndef test_x():\n    limits()\n": 1,
    "import tests.core.conftest as c\n\n\ndef test_x():\n    c.fast_limits()\n": 1,
    "from tests.helpers import go as run\n\n\ndef test_x():\n    run()\n": 1,
}
HELPERS = "from tests.core.conftest import fast_limits\n\n\ndef build():\n    return fast_limits()\n\n\ndef go():\n    build()\n"


def test_the_real_clock_rule_fails_on_the_gate_reads_tests_as_they_were_at_7c3d147(tmp_path):
    """G9, steering after codex round 16: the gate-reads tests waited on 30 s of real time and the rule
    above let them. It counts the calls that read or wait on the clock where they are written: the tests
    called `drive`, a helper in `tests/core/conftest.py` whose one timed wait is budgeted there, on limits
    built with no clock, so the run's own waiting happened in product code and no line of the file waited.
    Put back as it was at 7c3d147, the file reaches two runs on the real clock, over its budget of none;
    so does each way of reaching one through a helper."""
    reads = (GRAPH / "tests" / "test_gate_reads.py").read_text(encoding="utf-8")
    assert reads.count(GATE_READS_AT_7C3D147) == 2
    copy = tmp_path / "tests" / "test_gate_reads.py"
    copy.parent.mkdir()
    copy.write_text(reads.replace(GATE_READS_AT_7C3D147, ""), encoding="utf-8")
    assert real_clock_runs(tmp_path / "tests")["tests/test_gate_reads.py"] > REAL_CLOCK_RUNS.get(
        "tests/test_gate_reads.py", 0
    )
    (tmp_path / "tests" / "helpers.py").write_text(HELPERS, encoding="utf-8")
    for i, (source, n) in enumerate(HELPER_BYPASSES.items()):
        f = tmp_path / "tests" / f"test_bypass_{i}.py"
        f.write_text(source, encoding="utf-8")
        assert real_clock_runs(tmp_path / "tests").get(f"tests/test_bypass_{i}.py") == n, source


def forks_without_exec(root: Path) -> list[str]:
    """Each place under `root` that forks with no exec (registry-os-lock, the owner's decision after codex round
    18 rows 1 and 2): the lock's at-fork cleanup is best effort, so product code does not fork. It finds
    `os.fork`, `os.forkpty` and `pty.fork` under any import name or `as`, and any import of `multiprocessing`
    (its start method is fork on Linux before Python 3.14, and a context can ask for it) or of a process pool.
    A fork followed by an exec (`subprocess`) is not one."""
    import ast

    forks = {"os": {"fork", "forkpty"}, "pty": {"fork"}}
    out: list[str] = []
    for f in sorted(root.rglob("*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8"))
        modules: dict[str, str] = {}  # a local name for a module: `import os`, `import os as o`

        def found(n: ast.AST, what: str, f: Path = f) -> None:
            out.append(f"{f.relative_to(root)}:{getattr(n, 'lineno', 0)}: {what}")

        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name.split(".")[0] == "multiprocessing" or a.name == "concurrent.futures.process":
                        found(n, f"imports {a.name}")
                    modules[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(n, ast.ImportFrom) and n.module:
                if n.module.split(".")[0] == "multiprocessing":
                    found(n, f"imports from {n.module}")
                for a in n.names:
                    if a.name in forks.get(n.module, ()) or a.name == "ProcessPoolExecutor":
                        found(n, f"imports {n.module}.{a.name}")
            elif isinstance(n, ast.Attribute):
                if n.attr == "ProcessPoolExecutor":
                    found(n, "uses ProcessPoolExecutor")
                elif isinstance(n.value, ast.Name) and n.attr in forks.get(modules.get(n.value.id, ""), ()):
                    found(n, f"calls {modules[n.value.id]}.{n.attr}")
    return out


FORKING = (
    "import os\nos.fork()\n",
    "import os as o\no.fork()\n",
    "import os.path\nos.forkpty()\n",
    "from os import fork\nfork()\n",
    "from os import forkpty as f\nf()\n",
    "import pty\npty.fork()\n",
    "from pty import fork as spawn\nspawn()\n",
    "import multiprocessing\n",
    "import multiprocessing.pool as mp\n",
    "from multiprocessing import get_context\nget_context('fork')\n",
    "from concurrent.futures import ProcessPoolExecutor\n",
    "import concurrent.futures\nconcurrent.futures.ProcessPoolExecutor()\n",
    "from concurrent import futures\nfutures.ProcessPoolExecutor()\n",
)
NOT_FORKING = (
    "import os\nos.register_at_fork(after_in_child=print)\n",
    "import subprocess\nsubprocess.run(['true'])\n",  # a fork followed by an exec
    "from concurrent.futures import ThreadPoolExecutor\n",
    "import os\nprint(os.getpid())\n",
)


def test_product_code_never_forks_without_exec():
    """What this rule cannot see: a dependency that forks (agentgraph has none at runtime, stdlib only), a
    program that vendors the graph and forks itself, and a fork reached by a name built at run time
    (`getattr(os, "fork")`, `__import__`)."""
    assert forks_without_exec(GRAPH / "agentgraph") == []


@pytest.mark.parametrize("source", FORKING + NOT_FORKING)
def test_the_fork_rule_finds_each_way_to_fork(tmp_path, source):
    (tmp_path / "m.py").write_text(source)
    found = forks_without_exec(tmp_path)
    assert bool(found) == (source in FORKING), (source, found)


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


WAIT_FLOOR = 10.0  # seconds: the least cap a test may put on waiting for an event (a run's end, a task)


# calls that wait for an event, whose `timeout=` is a cap; constructors that take one (a Barrier, a
# Condition) cap every wait on them (codex round 6, row 9)
EVENT_WAITS = ("drive", "wait", "join", "acquire", "get", "timeout", "Barrier", "Condition")


def _short_event_caps(path: Path) -> list[str]:
    """Calls that wait for an event with a cap under WAIT_FLOOR: `drive(..., timeout=N)`, `x.wait(timeout=N)`
    and `asyncio.wait_for(x, N)`."""
    import ast

    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        caps = [k.value for k in node.keywords if k.arg == "timeout" and name in EVENT_WAITS]
        if name == "wait_for" and len(node.args) > 1:
            caps.append(node.args[1])
        if name in ("wait", "timeout", "join", "acquire") and node.args:  # `ev.wait(2)`, `asyncio.timeout(2)`
            caps.append(node.args[-1] if name == "acquire" else node.args[0])  # (codex round 6, row 9)
        caps += [k.value for k in node.keywords if k.arg == "timeout" and name == "wait_for"]
        for cap in caps:
            if isinstance(cap, ast.Constant) and isinstance(cap.value, int | float) and cap.value < WAIT_FLOOR:
                out.append(f"{path.name}:{node.lineno}: {name}(..., {cap.value})")
    return out


def test_no_test_caps_a_wait_for_an_event_below_the_floor(tmp_path):
    """C71: two final-gate tests waited for a run's end with a 3 s cap, ten times what the run takes on Linux;
    a loaded Windows runner went past it and the leg went red with nothing wrong. A cap on waiting for an event
    is a safety net, so it is never under WAIT_FLOOR. What this cannot observe: a cap passed through a variable
    or computed, and waits through other helpers."""
    short = [s for f in sorted((GRAPH / "tests").rglob("*.py")) for s in _short_event_caps(f)]
    assert not short, "event waits capped under the floor:\n" + "\n".join(short)
    # the control: the original mistake is found
    bad = tmp_path / "t.py"
    bad.write_text(
        'row = drive(orc, "g", "c", timeout=3.0)\nawait asyncio.wait_for(ev.wait(), 5)\n'
        "ev.wait(2)\nb = threading.Barrier(2, timeout=1)\nasync with asyncio.timeout(3):\n    pass\nt.join(4)\n",
        encoding="utf-8",
    )
    assert len(_short_event_caps(bad)) == 6, _short_event_caps(bad)


def loop_rebinds(src: str) -> list[tuple[int, str]]:
    """Each `for` whose target rebinds a name its function bound before the loop and reads after it, before
    binding it again: the loop silently changes what the later read sees (codex's second review, row 1: a loop
    over file names replaced the cache build's container name). Nested functions are their own scope."""

    def own(fn: ast.AST):
        stack = list(ast.iter_child_nodes(fn))
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                continue
            yield n
            stack.extend(ast.iter_child_nodes(n))

    found = []
    for fn in ast.walk(ast.parse(src)):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nodes = list(own(fn))
        args = fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs
        binds = [(a.arg, fn.lineno) for a in args]
        binds += [(n.id, n.lineno) for n in nodes if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load)]
        loads = [(n.id, n.lineno) for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]
        for loop in (n for n in nodes if isinstance(n, (ast.For, ast.AsyncFor))):
            end = loop.end_lineno or loop.lineno
            for t in (x for x in ast.walk(loop.target) if isinstance(x, ast.Name)):
                if not any(i == t.id and line < loop.lineno for i, line in binds):
                    continue
                rebound = min((line for i, line in binds if i == t.id and line > end), default=10**9)
                if any(i == t.id and end < line < rebound for i, line in loads):
                    found.append((loop.lineno, t.id))
    return found


def test_no_loop_rebinds_a_name_read_after_it():
    planted = """
def build(files):
    name = "agentgraph-cache-1"
    for name in files:
        print(name)
    return name
"""
    assert loop_rebinds(planted) == [(4, "name")]
    fine = """
def walk(rows, more):
    name = "a"
    for name in rows:
        print(name)
    for name in more:
        print(name)
    name = "b"
    return name
"""
    assert loop_rebinds(fine) == [], "a loop name reused, or bound again before its next read, is fine"
    found = {
        f"{p.relative_to(GRAPH).as_posix()}:{line} {name}": None
        for p in sorted([*(GRAPH / "agentgraph").rglob("*.py"), *(GRAPH / "scripts").glob("*.py")])
        for line, name in loop_rebinds(p.read_text(encoding="utf-8"))
    }
    assert not found, list(found)
