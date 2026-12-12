"""C47, steering's F4: the real-time wait budget in graph/tests/test_guardrails.py only goes down.

The guardrail test there fails when a count differs from its budget, so a new wait needs a raised budget.
This fails a change that raises one against its base commit: CI passes the PR's base (or the push's
previous head) in WAIT_BUDGET_BASE; locally the merge base with origin/main is used. A base with no
per-kind budget yet (before the ratchet, or the first flat budget, which counted fewer kinds) constrains
nothing.
"""

from __future__ import annotations

import ast
import os
import subprocess

import pytest

from conftest import ROOT

FILE = "graph/tests/test_guardrails.py"


def budget(source: str) -> dict[str, dict[str, int]] | None:
    """REAL_TIME from a test_guardrails.py source; None if it has none or only the old flat one."""
    for node in ast.parse(source).body:
        target = node.target if isinstance(node, ast.AnnAssign) else (node.targets[0] if isinstance(node, ast.Assign) else None)
        if isinstance(target, ast.Name) and target.id == "REAL_TIME" and node.value is not None:
            raw = ast.literal_eval(node.value)
            return raw if all(isinstance(v, dict) for v in raw.values()) else None
    return None


def clock_runs(source: str) -> dict[str, dict[str, int]] | None:
    """REAL_CLOCK_RUNS from a test_guardrails.py source, as one kind per file; None if it has none (a base from
    before the rule, which constrains nothing)."""
    for node in ast.parse(source).body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "REAL_CLOCK_RUNS":
            return {f: {"real-clock-run": n} for f, n in ast.literal_eval(node.value).items()} if node.value else None
    return None


def raised(old: dict[str, dict[str, int]], new: dict[str, dict[str, int]]) -> list[str]:
    out = []
    for f, kinds in sorted(new.items()):
        before = old.get(f)
        if before is None:
            out.append(f"{f}: a new file waits on real time ({kinds})")
        else:
            out += [f"{f}: {k} {n}, up from {before.get(k, 0)}" for k, n in sorted(kinds.items()) if n > before.get(k, 0)]
    return out


def _base() -> str | None:
    if base := os.environ.get("WAIT_BUDGET_BASE"):
        return base
    r = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=ROOT, capture_output=True, text=True)
    return r.stdout.strip() or None


def _at_base() -> str | None:
    """test_guardrails.py at the base, or None where the base has no such file; a base that cannot be read fails."""
    base = _base()
    if not base:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI must say which commit the wait budget is compared with (WAIT_BUDGET_BASE)")
        pytest.skip("no base commit to compare the wait budget with")
    shown = subprocess.run(["git", "show", f"{base}:{FILE}"], cwd=ROOT, capture_output=True, text=True)
    absent = "does not exist" in shown.stderr or "exists on disk, but not in" in shown.stderr
    if shown.returncode != 0 and not absent:  # an unknown commit, or no history: say so, don't pass
        pytest.fail(f"can't read {FILE} at {base[:12]}: {shown.stderr.strip()}")
    return shown.stdout if shown.returncode == 0 else None


def test_the_wait_budget_never_rises_against_the_base():
    source = _at_base()
    old = budget(source) if source is not None else None
    new = budget((ROOT / FILE).read_text(encoding="utf-8"))
    assert new is not None, f"{FILE} has no REAL_TIME budget"
    if old is not None:
        assert raised(old, new) == [], "the real-time wait budget may only go down"


def test_the_real_clock_runs_never_rise_against_the_base():
    """G9 (steering after codex round 16): the runs a test reaches on the real clock, per file, only go down."""
    source = _at_base()
    old = clock_runs(source) if source is not None else None
    new = clock_runs((ROOT / FILE).read_text(encoding="utf-8"))
    assert new is not None, f"{FILE} has no REAL_CLOCK_RUNS budget"
    if old is not None:
        assert raised(old, new) == [], "the runs on the real clock may only go down"


def test_the_ratchet_catches_a_raise():
    old = {"tests/a.py": {"sleep": 1, "poll": 2}, "tests/b.py": {"clock": 3}}
    assert raised(old, {"tests/a.py": {"sleep": 1, "poll": 1}, "tests/b.py": {"clock": 3}}) == []
    assert raised(old, {"tests/a.py": {"sleep": 2, "poll": 2}})  # one fixed sleep more
    assert raised(old, {"tests/a.py": {"sleep": 1, "poll": 1, "clock": 1}})  # a kind it didn't have
    assert raised(old, {"tests/b.py": {"clock": 4}})
    assert raised(old, {"tests/c.py": {"sleep": 1}})  # a new file


def test_the_ratchet_reads_the_real_clock_runs_it_compares():
    old = clock_runs('REAL_CLOCK_RUNS: dict[str, int] = {"tests/a.py": 2}\n')
    assert old == {"tests/a.py": {"real-clock-run": 2}}
    assert raised(old, clock_runs('REAL_CLOCK_RUNS: dict[str, int] = {"tests/a.py": 3}\n') or {})
    assert raised(old, clock_runs('REAL_CLOCK_RUNS: dict[str, int] = {"tests/a.py": 1}\n') or {}) == []
    assert clock_runs("REAL_TIME: dict = {}\n") is None  # a base from before the rule constrains nothing


def test_the_ratchet_reads_the_budget_it_compares():
    assert budget('REAL_TIME: dict = {"tests/a.py": {"sleep": 1}}\n') == {"tests/a.py": {"sleep": 1}}
    assert budget('REAL_TIME = {"tests/a.py": 2}\n') is None  # the first, flat budget counted fewer kinds
    assert budget("X = 1\n") is None
    with pytest.raises(SyntaxError):
        budget("REAL_TIME = {")  # unparseable fails, it doesn't pass
