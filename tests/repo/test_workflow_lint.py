"""Codex round 12: the checks that read the workflows key jobs and steps by name and read the shard from a
job's declared environment. A lint over every workflow file keeps those assumptions true, so no check has
to defend each way of breaking them."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("lint_workflows", ROOT / "scripts" / "lint_workflows.py")
assert _spec and _spec.loader
lint_workflows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint_workflows)
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def test_every_workflow_keeps_what_the_checks_assume():
    assert WORKFLOWS
    for path in WORKFLOWS:
        assert lint_workflows.lint(path.read_text(encoding="utf-8")) == [], path.name


# One mutant workflow per rule (old text, new text), each a ci.yml the lint must refuse, by its rule.
MUTANTS = {
    "two jobs share the name": ("  docker:\n", "  docker:\n    name: vendored\n"),
    "two steps of job 'vendored' share the name": (
        "      - name: checks in the copy\n",
        "      - name: copy graph/ alone\n",
    ),
    "a run step with no name": ("      - name: checks in the copy\n        run: |\n", "      - run: |\n"),
    "a run step names GRAPH_SHARD": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: GRAPH_SHARD=fast graph/scripts/check.sh\n",
    ),
    "a run step names GRAPH_LIST_TESTS": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: |\n          export GRAPH_LIST_TESTS=1\n          graph/scripts/check.sh\n",
    ),
}


@pytest.mark.parametrize("rule", sorted(MUTANTS))
def test_each_rule_of_the_lint_fails_on_its_mutant(rule):
    old, new = MUTANTS[rule]
    assert CI.count(old) == 1, old
    found = lint_workflows.lint(CI.replace(old, new, 1))
    assert any(rule in p for p in found), found


def test_a_workflow_the_reader_cannot_read_is_a_lint_failure():
    assert lint_workflows.lint("jobs:\n  a:\n\tname: x\n")
