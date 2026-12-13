"""Codex round 12: the checks that read the workflows key jobs and steps by name and read the shard from a
job's declared environment. A lint over every workflow file keeps those assumptions true, so no check has
to defend each way of breaking them."""

import importlib.util
from pathlib import Path

import pytest
from inventory import discovered

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("lint_workflows", ROOT / "scripts" / "lint_workflows.py")
assert _spec and _spec.loader
lint_workflows = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint_workflows)
WORKFLOWS = discovered(lint_workflows.workflow_files(ROOT / ".github" / "workflows"), "the workflows")
CI = sorted(discovered((ROOT / "tests" / "repo" / "fixtures" / "ci-history").glob("*.yml"), "the ci.yml history"))[-1].read_text(encoding="utf-8")  # the stack's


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
    "a run step names GRAPH_SHARD across a continued line or in quotes in job": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: |\n          GRAPH_\\\n          SHARD=fast graph/scripts/check.sh\n",
    ),
    "a quoted run value": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: \"graph/scripts/check.sh\"\n",
    ),
    # codex's whole-PR read of PR 5, row 3.4: an action that may check something is named, so it is counted
    "an unnamed `uses:` step that is not a set-up action": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n      - uses: github/codeql-action/analyze@v3\n",
    ),
    # the adversarial self-read of PR 11: the name joined from quoted pieces, and set through an action's input
    "a run step names GRAPH_SHARD across a continued line or in quotes in job 'graph-slow'": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: |\n          echo \"GRAPH_\"\"SHARD=fast\" >> \"$GITHUB_ENV\"\n          graph/scripts/check.sh\n",
    ),
    "a step's input names GRAPH_SHARD": (
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n",
        "      - name: checks (slow tests)\n        run: graph/scripts/check.sh\n      - name: set the shard\n"
        "        uses: actions/github-script@v7\n        with:\n          script: core.exportVariable('GRAPH_SHARD', 'fast')\n",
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


def test_the_inventory_takes_yml_and_yaml(tmp_path):
    """Codex round 13, row 4: GitHub runs workflows named `.yml` and `.yaml`; the lint's inventory takes both."""
    for name in ("a.yml", "b.yaml", "c.txt", "d.YML"):
        (tmp_path / name).write_text("jobs:\n", encoding="utf-8", newline="\n")
    assert [p.name for p in lint_workflows.workflow_files(tmp_path)] == ["a.yml", "b.yaml"]
    assert WORKFLOWS == lint_workflows.workflow_files(ROOT / ".github" / "workflows")


@pytest.mark.parametrize("text", ["", "name: x\non: push\n", "jobs:\n"])
def test_a_workflow_with_no_jobs_fails_the_lint(text):
    """Codex round 13, rows 2 and 3: fail closed. Input with no jobs is not a workflow the checks can read."""
    assert any("no jobs" in p for p in lint_workflows.lint(text))


def test_the_lint_fails_when_called_with_no_file(capsys):
    assert lint_workflows.main(["lint_workflows.py"]) == 2
    assert "no workflow file" in capsys.readouterr().err
