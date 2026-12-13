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

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import ROOT

WORKFLOW = ROOT / ".github" / "workflows" / "report.yml"
TEXT = WORKFLOW.read_text(encoding="utf-8")
# the shell the workflow's steps run in, found on PATH as a workflow's `bash` is (on Windows, Git's, never the
# system folder's launcher that a bare name finds first); none fails the test rather than skipping it
BASH = shutil.which("bash") or "bash"
JUDGES = ("check_report.py", "check_pr_body.py", "check_public_text.py", "check_claims.py")
RUNS = frozenset(
    {
        'git fetch --no-tags origin "refs/pull/$PR_NUMBER/head"',
        "python3 scripts/check_report.py --online",
        'python3 scripts/check_pr_body.py --base "$BASE_SHA" --head "$HEAD_SHA"',
        'python3 scripts/check_public_text.py --base "$BASE_SHA" --head "$HEAD_SHA"',
        'python3 scripts/check_claims.py --base "$BASE_SHA" --head "$HEAD_SHA"',
    }
)
# Row 3: what a step runs under, at every level, is on a list too. The workflow, the job and each step may set
# only these keys; each env names one event field, exactly; no shell, working directory, defaults or container.
WORKFLOW_KEYS = {"name", "on", "concurrency", "permissions", "jobs"}
JOB_KEYS = {"runs-on": "ubuntu-latest", "timeout-minutes": 5, "permissions": None, "steps": None}
STEP_KEYS = {"name", "uses", "with", "env", "if", "run"}
ENV = {
    "PR_NUMBER": "${{ github.event.pull_request.number }}",
    "PR_BODY": "${{ github.event.pull_request.body }}",
    "HEAD_SHA": "${{ github.event.pull_request.head.sha }}",
    "BASE_SHA": "${{ github.event.pull_request.base.sha }}",
    "BASE_REF": "${{ github.event.pull_request.base.ref }}",
    "GITHUB_TOKEN": "${{ github.token }}",
}
IFS = {None, "${{ !cancelled() }}"}
CHECKOUT = "actions/checkout@v4"
CHECKOUT_KEYS = {"fetch-depth", "persist-credentials"}


def _on(wf: dict) -> object:
    return wf.get("on", wf.get(True))  # YAML 1.1 reads the bare key `on` as true


def problems(text: str) -> list[str]:
    """Each way the workflow could judge a PR with the PR's own code, or with more than read access."""
    try:
        wf = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return [f"not YAML: {e}"]
    out = []
    on = _on(wf)
    if not isinstance(on, dict) or set(on) != {"pull_request_target"}:
        out.append(f"the trigger must be pull_request_target alone, not {on!r}")
    if any(re.search(r"\bsecrets\s*[.\[]", line.split("#", 1)[0]) for line in text.splitlines()):
        out.append("the workflow names a secret")
    if set(wf) - {True} - WORKFLOW_KEYS:
        out.append(f"the workflow sets {sorted(map(str, set(wf) - {True} - WORKFLOW_KEYS))}, which can change how a step runs")
    jobs = wf.get("jobs") or {}
    if not jobs or not all(isinstance(j, dict) and j.get("steps") for j in jobs.values()):
        out.append(f"the guard saw no job, or a job with no step, so it checked nothing: {list(jobs)}")  # row 8
    runs = [str(s["run"]).strip() for j in jobs.values() for s in j.get("steps") or [] if "run" in s]
    if sorted(runs) != sorted(RUNS):
        out.append("the commands are not exactly the listed ones, each once")
    for name, job in jobs.items():
        if set(job) - set(JOB_KEYS) or any(k in job and job[k] != v for k, v in JOB_KEYS.items() if v is not None):
            out.append(f"{name}: job keys {sorted(job)} beyond, or other than, {JOB_KEYS}")
        for s in job.get("steps") or []:
            if set(s) - STEP_KEYS:
                out.append(f"{name}: a step sets {sorted(set(s) - STEP_KEYS)}, which can change how it runs")
            if s.get("if") not in IFS:
                out.append(f"{name}: a step condition not on the list: {s.get('if')!r}")
            env = s.get("env") or {}
            if not isinstance(env, dict) or any(ENV.get(k) != v for k, v in env.items()):
                out.append(f"{name}: an env that is not one of the listed event fields, exactly: {env!r}")
    for scope, perms in [("workflow", wf.get("permissions"))] + [(n, j.get("permissions")) for n, j in jobs.items()]:
        if not isinstance(perms, dict) or any(v not in ("read", "none") for v in perms.values()):
            out.append(f"{scope}'s permissions must each be read or none: {perms!r}")
    for name, job in jobs.items():
        steps = job.get("steps") or []
        uses = [s for s in steps if "uses" in s]
        if [s["uses"] for s in uses] != [CHECKOUT] or steps[:1] != uses[:1]:
            out.append(f"{name}: the one action must be {CHECKOUT}, first: {[s.get('uses') for s in uses]}")
        for s in uses:
            given = s.get("with") or {}
            if set(given) - CHECKOUT_KEYS:
                out.append(f"{name}: the checkout may set only {sorted(CHECKOUT_KEYS)}, not {sorted(set(given))}")
            if given.get("persist-credentials") is not False:
                out.append(f"{name}: the checkout must keep no credentials (persist-credentials: false)")
        for s in steps:
            if "run" not in s:
                continue
            run = str(s["run"]).strip()
            if "${{" in run:
                out.append(f"{name}: an expression inside a run command: {run!r}")
            if run not in RUNS:
                out.append(f"{name}: a run command not on the list: {run!r}")
    return out


def test_the_report_workflow_judges_from_the_base_with_read_access_only():
    assert not problems(TEXT)


CHECKOUT_BLOCK = "      - uses: actions/checkout@v4\n        with:\n"
MUTANTS = {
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


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


def _body() -> str:
    """A body every judge passes: each checklist item answered, a retro, every metric, and each judging script
    the head changes named under its heading."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("check_pr_body", ROOT / "scripts" / "check_pr_body.py")
    assert spec and spec.loader
    cpb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cpb)
    items = "\n".join(
        f"- {item} | Answer: n/a | Evidence: a scratch run" if n != cpb.ISOLATION_ITEM
        else f"- {item} | Answer: inconclusive | Evidence: {cpb.DOGFOOD}; {cpb.OWNER_DECIDES}"
        for n, item in enumerate(cpb.items(), 1)
    )
    metrics = "\n".join(f"- {m}: 0" for m in cpb.METRICS)
    judges = "\n".join(f"- `scripts/{name}`: replaced by a canary" for name in JUDGES)
    return (f"Ready to merge: no\n\n## Retro\n\nA scratch run.\n\n## Per-phase metrics\n\n{metrics}\n\n"
            f"## {cpb.JUDGES_HEADING}\n\n{judges}\n\n## Checklist\n\n{items}\n")


# Row 4: what each command must say when it ran, and ran well, in the scratch run
SAID = {
    "git fetch": "refs/pull/1/head",
    "check_report.py": "report: ok",
    "check_pr_body.py": "pr body: ok",
    "check_public_text.py": "public text: ok",
    "check_claims.py": "claims: 0 checked, 0 problem(s)",
}


def _run_the_workflow(tmp_path: Path, text: str) -> list[str]:
    """The default branch holds the real judging scripts. The PR is stacked: its base is another branch, and its
    head replaces each script with one that writes a canary. Every command of the workflow runs, as its step
    would, in a clone of the default branch whose origin holds the head as `refs/pull/1/head`. What went wrong:
    a command that failed or did not say what it says when it ran well (the other vendor's read of PR 11, row
    4), a canary written, HEAD moved off the default branch, or the PR's base or head not there as commits."""
    origin = tmp_path / "origin"
    (origin / "scripts").mkdir(parents=True)
    _git(origin, "init", "-q", "-b", "main")
    for name in JUDGES:
        shutil.copy(ROOT / "scripts" / name, origin / "scripts" / name)
    shutil.copytree(ROOT / ".github", origin / ".github")
    _git(origin, "add", "-A")
    _git(origin, "commit", "-q", "-m", "base")
    main = _git(origin, "rev-parse", "HEAD")
    _git(origin, "switch", "-q", "-c", "stack")
    (origin / "stacked.txt").write_text("the base PR's change\n", encoding="utf-8", newline="\n")
    _git(origin, "add", "stacked.txt")
    _git(origin, "commit", "-q", "-m", "base PR")
    base = _git(origin, "rev-parse", "HEAD")
    canary = tmp_path / "canary"
    for name in JUDGES:
        # the canary's path comes from the environment: a path written into the head is public text the judges
        # rightly refuse when the temp folder is under a home, as it is on Windows
        (origin / "scripts" / name).write_text(
            f"import os\nopen(os.environ['JUDGE_CANARY'], 'a').write({name!r})\n", encoding="utf-8", newline="\n"
        )
    _git(origin, "commit", "-q", "-am", "head")
    head = _git(origin, "rev-parse", "HEAD")
    _git(origin, "update-ref", "refs/pull/1/head", head)
    _git(origin, "reset", "-q", "--hard", base)
    _git(origin, "switch", "-q", "main")
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_"))}
    # `python3` is this interpreter on every system (a Windows venv has only python.exe), through a shim on PATH
    shim = tmp_path / "shim"
    shim.mkdir()
    (shim / "python3").write_text(f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" "$@"\n', encoding="utf-8", newline="\n")
    (shim / "python3").chmod(0o755)
    env |= {"PR_NUMBER": "1", "PR_BODY": _body(), "BASE_SHA": base, "HEAD_SHA": head,
            "BASE_REF": "stack", "GITHUB_TOKEN": "", "JUDGE_CANARY": str(canary), "PATH": f"{shim}{os.pathsep}{env['PATH']}"}
    out = []
    steps = [s for j in yaml.safe_load(text)["jobs"].values() for s in j["steps"] if "run" in s]
    if len(steps) != len(RUNS):
        out.append(f"{len(steps)} commands, not the {len(RUNS)} listed")
    for s in steps:
        r = subprocess.run([BASH, "-c", str(s["run"])], cwd=work, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        said = next((v for k, v in SAID.items() if k in str(s["run"])), None)
        if r.returncode != 0 or said is None or said not in r.stdout + r.stderr:
            out.append(f"{s['run']!r} exited {r.returncode} without saying {said!r}: {(r.stdout + r.stderr)[-300:]}")
    if canary.exists():
        out.append(f"the head's code ran: {canary.read_text(encoding="utf-8")}")
    if _git(work, "rev-parse", "HEAD") != main:
        out.append("the checkout moved off the default branch")
    for sha in (base, head):
        if subprocess.run(["git", "-C", str(work), "cat-file", "-t", sha], capture_output=True, text=True, encoding="utf-8").stdout.strip() != "commit":
            out.append(f"{sha[:12]} is not there to diff against")
    return out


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
