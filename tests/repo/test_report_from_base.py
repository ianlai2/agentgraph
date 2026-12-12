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
    jobs = wf.get("jobs") or {}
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


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_each_rule_of_the_guard_fails_on_its_mutant(name):
    old, new = MUTANTS[name]
    assert TEXT.count(old) == 1, f"{name}: its anchor is not in report.yml exactly once"
    assert problems(TEXT.replace(old, new)), f"{name}: the guard passed it"


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(cwd)}
    return subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.skipif(shutil.which("git") is None or shutil.which("bash") is None, reason="needs git and bash")
def test_the_workflows_commands_never_run_the_heads_code(tmp_path):
    """The default branch holds the real judging scripts. The PR is stacked: its base is another branch, and its
    head replaces each script with one that writes a canary. Every command of the workflow runs, as its step
    would, in a clone of the default branch whose origin holds the head as `refs/pull/1/head`. No canary is
    written, HEAD is still the default branch, and the PR's base and head are both there as commits."""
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
    (origin / "stacked.txt").write_text("the base PR's change\n", encoding="utf-8")
    _git(origin, "add", "stacked.txt")
    _git(origin, "commit", "-q", "-m", "base PR")
    base = _git(origin, "rev-parse", "HEAD")
    canary = tmp_path / "canary"
    for name in JUDGES:
        (origin / "scripts" / name).write_text(f"open({str(canary)!r}, 'a').write({name!r})\n", encoding="utf-8")
    _git(origin, "commit", "-q", "-am", "head")
    head = _git(origin, "rev-parse", "HEAD")
    _git(origin, "update-ref", "refs/pull/1/head", head)
    _git(origin, "reset", "-q", "--hard", base)
    _git(origin, "switch", "-q", "main")
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_"))}
    env |= {"PR_NUMBER": "1", "PR_BODY": "Ready to merge: no\n", "BASE_SHA": base, "HEAD_SHA": head,
            "BASE_REF": "stack", "GITHUB_TOKEN": "", "PATH": f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"}
    steps = [s for j in yaml.safe_load(TEXT)["jobs"].values() for s in j["steps"] if "run" in s]
    assert len(steps) == len(RUNS), "every command of the workflow runs here"
    for s in steps:
        subprocess.run(["bash", "-c", s["run"]], cwd=work, env=env, capture_output=True, text=True, timeout=60)
    assert not canary.exists(), f"the head's code ran: {canary.read_text()}"
    assert _git(work, "rev-parse", "HEAD") == main, "the checkout moved off the default branch"
    assert _git(work, "cat-file", "-t", base) == "commit", "the stacked PR's base is there to diff against"
    assert _git(work, "cat-file", "-t", head) == "commit", "the head was fetched as git data"
