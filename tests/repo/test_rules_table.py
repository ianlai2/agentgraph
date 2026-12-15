"""7.1: every rule in AGENTS.md's table names an enforcement that exists."""

from __future__ import annotations

import ast
import re
import tomllib

import pytest
from inventory import discovered

from conftest import ROOT

TOKEN = re.compile(r"`(test|ruff|importlinter|ci|script):([^`]+)`")


def table_rows(text: str) -> list[tuple[str, str]]:
    section = text.split("### Rules and their enforcement", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] not in ("Rule", "---") and not set(cells[0]) <= {"-"}:
            rows.append((cells[0], cells[1]))
    return rows


def ci_jobs() -> set[str]:
    """The jobs of every workflow (the report check has its own, C59)."""
    jobs: set[str] = set()
    for wf in discovered(sorted(p for p in (ROOT / ".github/workflows").iterdir() if p.suffix in (".yml", ".yaml")), "the workflows"):
        inside = False
        for line in wf.read_text(encoding="utf-8").splitlines():
            if line.startswith("jobs:"):
                inside = True
            elif inside and re.match(r"^  ([\w-]+):\s*$", line):
                jobs.add(line.strip()[:-1])
            elif inside and line and not line.startswith(" "):
                inside = False
    return jobs


def missing(kind: str, ref: str) -> str | None:
    """None if the enforcement exists, else why not."""
    if kind == "test":
        path, _, name = ref.partition("::")
        f = ROOT / path
        if not f.is_file():
            return f"no file {path}"
        names = {n.name for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))) if isinstance(n, ast.FunctionDef)}
        return None if name in names else f"no test {name} in {path}"
    if kind == "script":
        return None if (ROOT / ref).is_file() else f"no file {ref}"
    if kind == "ci":
        return None if ref in ci_jobs() else f"no CI job {ref!r}"
    py = tomllib.loads((ROOT / "graph/pyproject.toml").read_text(encoding="utf-8"))
    if kind == "ruff":
        lint = py["tool"]["ruff"]["lint"]
        selected = any(ref.startswith(prefix) for prefix in lint.get("select", []))
        if ref == "TID251" and not lint.get("flake8-tidy-imports", {}).get("banned-api"):
            return "TID251 selected but no banned-api configured"
        return None if selected else f"ruff rule {ref} not selected"
    if kind == "importlinter":
        names = [c["name"] for c in py["tool"]["importlinter"]["contracts"]]
        return None if any(n.startswith(ref) for n in names) else f"no import-linter contract named {ref!r}"
    return f"unknown kind {kind}"


ROWS = table_rows((ROOT / "AGENTS.md").read_text(encoding="utf-8"))


def test_the_table_has_rows():
    assert len(ROWS) >= 10


@pytest.mark.parametrize("rule,enforcement", ROWS, ids=[r[0][:50] for r in ROWS])
def test_every_enforcement_exists(rule, enforcement):
    tokens = TOKEN.findall(enforcement)
    assert tokens, f"rule has no enforcement: {rule}"
    problems = [p for kind, ref in tokens if (p := missing(kind, ref))]
    assert not problems, f"{rule}: {problems}"


@pytest.mark.parametrize(
    "kind,ref",
    [
        ("test", "graph/tests/test_guardrails.py::test_does_not_exist"),
        ("test", "graph/tests/nope.py::test_x"),
        ("script", "graph/scripts/nope.sh"),
        ("ci", "no-such-job"),
        ("ruff", "ZZZ999"),
        ("importlinter", "no such contract"),
    ],
)
def test_the_checker_reports_a_missing_enforcement(kind, ref):
    assert missing(kind, ref)
