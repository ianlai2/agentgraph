"""report-from-base: the report workflow judges a PR with the default branch's scripts, never the PR's.

`pull_request_target` runs the workflow file and the scripts of the default branch, whatever the PR's base. The
guard reads the parsed workflow against an allowlist: that trigger only; every permission read; no secrets; one
checkout, of the default branch (no `ref`, no `repository`), keeping no credentials; no other action; each `run`
one of a fixed set of whole commands, none with an expression in it (an event field reaches a command only
through `env`). Each rule has mutants. A run of the workflow's own commands on a scratch history, where the head
replaces a judging script with one that writes a canary, shows the head's code never runs, HEAD stays the
default branch, and a stacked PR's base is still there to diff against.

Cannot observe: that GitHub takes this event's workflow file and default checkout from the default branch (its
documented behaviour; a throwaway PR based on this change's branch got no run, as it says); whether an Actions
event policy lets the event run; `actions/checkout` itself (the scratch run clones the default branch instead);
a command that runs the head through a tool this machine lacks.
"""

from __future__ import annotations

import sys

import pytest
from conftest import ROOT
from report_guard import _run_the_workflow, problems

WORKFLOW = ROOT / ".github" / "workflows" / "report.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")


def test_the_report_workflow_judges_from_the_base_with_read_access_only():
    assert not problems(TEXT)


CHECKOUT_BLOCK = "      - uses: actions/checkout@v4\n        with:\n"
MUTANTS = {
    # the third read of PR 11, row 7: the trigger is the event and its exact list of types
    "synchronize dropped (a push no longer judged)": ("types: [opened, synchronize, reopened, edited]", "types: [opened, reopened, edited]"),
    "edited dropped (a body edit no longer judged)": ("types: [opened, synchronize, reopened, edited]", "types: [opened, synchronize, reopened]"),
    "the types left to GitHub's default": ("\n    types: [opened, synchronize, reopened, edited]", ""),
    "a type added": ("types: [opened, synchronize, reopened, edited]", "types: [opened, synchronize, reopened, edited, labeled]"),
    "pull_request as well": ("  pull_request_target:\n", "  pull_request:\n  pull_request_target:\n"),
    "pull_request instead": ("  pull_request_target:\n", "  pull_request:\n"),
    "a write permission": ("      pull-requests: read", "      pull-requests: write"),
    "write-all": ("permissions:\n  contents: read\n", "permissions: write-all\n"),
    "a secret": ("          GITHUB_TOKEN: ${{ github.token }}\n        run: python3 scripts/check_report.py",
                 "          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n        run: python3 scripts/check_report.py"),
    "checkout of the head sha": (CHECKOUT_BLOCK, CHECKOUT_BLOCK + "          ref: ${{ github.event.pull_request.head.sha }}\n"),
    "checkout of the head ref": (CHECKOUT_BLOCK, CHECKOUT_BLOCK + "          ref: ${{ github.head_ref }}\n"),
    "checkout of the pull ref": (CHECKOUT_BLOCK, CHECKOUT_BLOCK + "          ref: refs/pull/${{ github.event.number }}/merge\n"),
    "checkout of the head repository": (
        CHECKOUT_BLOCK, CHECKOUT_BLOCK + "          repository: ${{ github.event.pull_request.head.repo.full_name }}\n"
    ),
    "credentials kept": ("          persist-credentials: false\n", ""),
    "credentials kept, said": ("          persist-credentials: false\n", "          persist-credentials: true\n"),
    "a second action": (
        "      - name: fetch the PR's head",
        "      - uses: actions/setup-python@v5\n      - name: fetch the PR's head",
    ),
    "git checkout of the head": (
        'run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"',
        'run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head" && git checkout FETCH_HEAD',
    ),
    "git switch": ('run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"', "run: git switch --detach FETCH_HEAD"),
    "git worktree": ('run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"', "run: git worktree add head FETCH_HEAD"),
    "git merge": ('run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"', "run: git merge FETCH_HEAD"),
    "git pull": ('run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"', 'run: git pull origin "refs/pull/$PR_NUMBER/head"'),
    "an expression in a command": (
        'run: git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"',
        'run: git fetch --no-tags origin "refs/pull/${{ github.event.pull_request.number }}/head"',
    ),
    "a script of the head run": (
        "run: python3 scripts/check_report.py --online", "run: git show FETCH_HEAD:scripts/check_report.py | python3 -"
    ),
}


STEP = "      - name: check the report against its CI run\n        env:\n"
MUTANTS |= {  # the other vendor's whole read of PR 11, row 3: what a step runs under, at every level
    "an env for the workflow": ("jobs:\n", "env:\n  BASH_ENV: scripts/check_report.py\njobs:\n"),
    "an env for the job": ("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    env:\n      BASH_ENV: x\n"),
    "an env for a step": (STEP, STEP + "          BASH_ENV: ${{ github.workspace }}/scripts/check_report.py\n"),
    "an env value from elsewhere": (
        "          PR_NUMBER: ${{ github.event.pull_request.number }}\n", "          PR_NUMBER: ${{ github.head_ref }}\n"
    ),
    "defaults for the workflow": ("jobs:\n", "defaults:\n  run:\n    shell: sh\njobs:\n"),
    "defaults for the job": ("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    defaults:\n      run:\n        working-directory: x\n"),
    "a shell for a step": (STEP, STEP.replace("        env:\n", "        shell: python {0}\n        env:\n")),
    "a working directory for a step": (STEP, STEP.replace("        env:\n", "        working-directory: head\n        env:\n")),
    "a step that may fail": (STEP, STEP.replace("        env:\n", "        continue-on-error: true\n        env:\n")),
    "a condition on the first check": (STEP, STEP.replace("        env:\n", "        if: false\n        env:\n")),
    "another runner": ("    runs-on: ubuntu-latest\n", "    runs-on: self-hosted\n"),
    "a container": ("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    container: python:3\n"),
    # row 8: a guard that saw nothing passed it
    "no job at all": (TEXT[TEXT.index("jobs:\n"):], "jobs: {}\n"),
    "a job with no step": (TEXT[TEXT.index("    steps:\n"):], "    steps: []\n"),
    "a command dropped": ("        run: python3 scripts/check_claims.py --base \"$BASE_SHA\" --head \"$HEAD_SHA\"\n", "        run: true\n"),
}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_each_rule_of_the_guard_fails_on_its_mutant(name, monkeypatch):
    """Item 35: the target, the guard's own test, passes on report.yml unchanged and fails by its assertion on
    the mutant workflow, run as it is (not its diagnostics read)."""
    old, new = MUTANTS[name]
    assert TEXT.count(old) == 1, f"{name}: its anchor is not in report.yml exactly once"
    test_the_report_workflow_judges_from_the_base_with_read_access_only()
    monkeypatch.setattr(sys.modules[__name__], "TEXT", TEXT.replace(old, new))
    with pytest.raises(AssertionError):
        test_the_report_workflow_judges_from_the_base_with_read_access_only()


def test_the_workflows_commands_never_run_the_heads_code(tmp_path):
    """Every judge ran and said it passed, from the default branch's scripts; none of the head's ran. Needs git
    and bash, which CI has; without them this fails rather than skips (row 4: it was allowed to skip)."""
    assert _run_the_workflow(tmp_path, TEXT) == []


def test_the_execution_proof_fails_when_a_judge_runs_the_heads_script(tmp_path):
    """Row 4's control: a workflow whose report check runs the head's copy of the script writes the canary, and
    the proof says so; so does one whose judge never runs at all."""
    head_run = TEXT.replace(
        "run: python3 scripts/check_report.py --online", "run: git show FETCH_HEAD:scripts/check_report.py | python3 -"
    )
    assert any("the head's code ran" in p for p in _run_the_workflow(tmp_path / "a", head_run))
    no_judge = TEXT.replace("run: python3 scripts/check_report.py --online", "run: true")
    assert any("without saying" in p for p in _run_the_workflow(tmp_path / "b", no_judge))
