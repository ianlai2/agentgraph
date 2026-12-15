"""7.2: features/ maps every spec requirement to code and tests that exist."""

from __future__ import annotations

import ast
import re

import pytest
from inventory import discovered

from conftest import ROOT

FEATURES = ROOT / "features"
PATH = re.compile(r"`([^`]+)`")


def rows() -> list[tuple[str, list[str], list[str], str]]:
    out = []
    for f in discovered(sorted(FEATURES.glob("*.md")), "the feature files"):
        for line in f.read_text(encoding="utf-8").splitlines():
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) == 4 and cells[0] != "Feature" and not set(cells[0]) <= {"-"}:
                out.append((f"{f.name}: {cells[0]}", PATH.findall(cells[1]), PATH.findall(cells[2]), cells[3]))
    return out


def requirements() -> set[str]:
    specs = discovered(
        [*(ROOT / "openspec/specs").glob("*/spec.md"),
         *(p for p in (ROOT / "openspec/changes").glob("*/specs/*/spec.md") if "archive" not in p.parts)],
        "the spec files",
    )
    return {m for p in specs for m in re.findall(r"^### Requirement: (.+?)\s*$", p.read_text(encoding="utf-8"), re.M)}


def missing_path(ref: str) -> str | None:
    path, _, name = ref.partition("::")
    f = ROOT / path
    if not f.exists():
        return f"no {path}"
    if name:
        names = {n.name for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef)}
        if name not in names:
            return f"no {name} in {path}"
    return None


ROWS = rows()


def test_there_is_a_map():
    assert len(ROWS) >= 20


@pytest.mark.parametrize("row", ROWS, ids=[r[0][:60] for r in ROWS])
def test_every_path_exists(row):
    name, code, tests, _ = row
    assert code and tests, f"{name}: needs both code and tests"
    problems = [p for ref in code + tests if (p := missing_path(ref))]
    assert not problems, f"{name}: {problems}"


def test_every_requirement_is_mapped():
    reqs = requirements()
    assert reqs, "no spec requirements found"
    mapped = {r[3] for r in ROWS}
    assert not reqs - mapped, f"requirements with no feature row: {sorted(reqs - mapped)}"
    assert not mapped - reqs, f"feature rows naming no current requirement: {sorted(mapped - reqs)}"


def test_the_checks_catch_breakage():
    assert missing_path("graph/agentgraph/nope.py")
    assert missing_path("graph/tests/core/test_leases.py::test_nope")
    assert missing_path("graph/tests/core/test_leases.py::test_lost_lease_cancels_the_runner") is None
