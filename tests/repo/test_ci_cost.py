"""C48 and the user's order B: the CI rules in .github/workflows/ci.yml, read from the parsed YAML.

C48: Actions stopped when the minutes ran out, so superseded runs are cancelled and push runs only for
`main`. Order B: every PR push runs every job, the Windows leg among them, drafts included (the repo is
public, so standard runners cost nothing), so a Windows-only failure shows on the push that made it
(C46, C50). C59: an edit of the PR text ran ci.yml with every job but `report` skipped, and those skipped
check runs, named like the real jobs, replaced a red head's results on the PR; so the report check is its
own workflow and ci.yml never runs on an edit. C61: a PR push took its changed files from the previous
push, so a docs-only push right after a code push (which cancels the code push's run) left the head with
no code run; the changes job's real script is now run here on a git history that does exactly that. Each
rule has a mutant below: the workflows with that rule broken must fail it.
"""

from __future__ import annotations

import copy
import functools
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from conftest import ROOT

CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
REPORT = yaml.safe_load((ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8"))
BOTH = {"ci": CI, "report": REPORT}
CODE_JOBS = ("graph", "graph-slow", "vendored", "docker", "proofs")
EVERY_JOB = (*CODE_JOBS, "changes", "openspec")
DOCS_ONLY = "openspec/*|*.md) ;;"
# Measured job durations in minutes (C54: the Windows leg ran past its limit once the mutants grew).
# Run 48393203305: ubuntu 6.0, vendored 6.1, Windows 5.1 up to the mutant step (then all 225 mutants,
# cancelled at 20). Each job's timeout must leave at least twice its measured time; update these numbers
# when a run measures longer. Run 48564345181 (1e2291e, 345 mutants): ubuntu 10.4, vendored 10.7.
# Run-ends 3.5, after the Windows split: runs 48687960810 (cold cache), 48691286685 and 48692646960: Windows
# graph 3.5, 3.7 and 4.2, its slow tests 4.9, 4.2 and 5.4, ubuntu 10.2, 7.8 and 8.9, vendored 10.3, 9.1 and
# 7.6. Re-measured at the round 11 to 13 heads, runs 48695452434, 48698550273 and 48700862460: Windows graph
# 4.0, 4.4 and 4.4, its slow tests 5.8, 5.1 and 5.4, ubuntu 7.7, 7.9 and 7.5, vendored 7.5, 7.6 and 7.6,
# openspec 0.5, 0.3 and 0.3. After the harness sweep runs each target unchanged first, run 48881937841
# (1cb42ba, 447 mutants): ubuntu 11.2, vendored 13.3, Windows graph 5.0, its slow tests 3.7; run 48887332499
# (ab49ddf, the first green one): ubuntu 13.1, vendored 11.1, Windows graph 5.2, its slow tests 3.9, docker
# 0.2, openspec 0.3. At the stack's heads, the highest of each job over the six branches' green runs:
# ubuntu 15.2 (run 48908248482, 1ce1e4f, 643 mutants), vendored 15.1 (runs 48906382293 and 48910120774),
# Windows graph 5.9 (run 48906382293, 73bf8a1), its slow tests 5.2, docker 0.3, openspec 0.5. A matrix
# job gives its time per system; each entry is the highest seen.
MEASURED = {
    "graph": {"ubuntu-latest": 15.2, "windows-latest": 5.9},
    "graph-slow": 5.8,
    "vendored": 15.1,
    "docker": 0.3,
    "proofs": 2.0,  # its checking steps took under 1 min locally, set-up allowed for; not yet measured on CI
    "openspec": 0.5,
    "changes": 0.1,
    "report": 0.1,
}
# A per-system limit is written in exactly this form; any other expression is refused, not evaluated.
PER_OS_LIMIT = re.compile(r"\$\{\{ matrix\.os == '([\w-]+)' && (\d+) \|\| (\d+) \}\}")


def limits(job: dict) -> dict[str, float] | None:
    """A job's time limit on each system it runs on; None when written in a form this check cannot read."""
    raw = job.get("timeout-minutes")
    oses = ((job.get("strategy") or {}).get("matrix") or {}).get("os") or [str(job.get("runs-on"))]
    if isinstance(raw, int):
        return dict.fromkeys(oses, raw)
    m = PER_OS_LIMIT.fullmatch(str(raw))
    if not m or m[1] not in oses:
        return None
    return {o: int(m[2]) if o == m[1] else int(m[3]) for o in oses}


MARGIN = 2  # the changes job's case arm: a docs-only file leaves code=false


def _on(wf: dict) -> dict:
    return wf.get("on", wf.get(True)) or {}  # YAML 1.1 reads the key `on` as True


def _runs(job: dict) -> str:
    return "\n".join(str(s.get("run", "")) for s in (job or {}).get("steps") or [])


EXPR = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")


class _Unknown(Exception):
    pass


def _resolve(value: str, ctx: dict[str, str]) -> str:
    """The step's env value with each `${{ a || b }}` replaced; a name the test does not model is refused."""

    def one(m: re.Match) -> str:
        for name in (n.strip() for n in m.group(1).split("||")):
            if name not in ctx:
                raise _Unknown(name)
            if ctx[name]:
                return ctx[name]
        return ""

    return EXPR.sub(one, value)


def _git(repo: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(repo),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }
    return subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True).stdout.strip()


@functools.cache
def _history() -> tuple[Path, dict[str, str]]:
    """base, then a commit that changes code, then one that changes only docs (C61's order of pushes)."""
    repo = Path(tempfile.mkdtemp(prefix="ci-history-"))
    _git(repo, "init", "-q")
    shas = {}
    for name, path, text in (
        ("base", "graph/a.py", "x = 1\n"),
        ("code", "graph/a.py", "x = 2\n"),
        ("docs", "openspec/n.md", "n\n"),
    ):
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", name)
        shas[name] = _git(repo, "rev-parse", "HEAD")
    return repo, shas


def decide(wf: dict, event: str, before: str, base: str, head: str) -> str:
    """Run the changes job's own decide step for one event and return what it says about code."""
    steps = ((wf.get("jobs") or {}).get("changes") or {}).get("steps") or []
    step = next((s for s in steps if s.get("id") == "decide"), None)
    if not step or "run" not in step:
        return "no decide step"
    if not shutil.which("bash") or not shutil.which("git"):
        return "bash and git are needed to run the decide step"
    repo, _ = _history()
    ctx = {
        "github.event_name": event,
        "github.event.action": "synchronize" if event == "pull_request" else "",
        "github.event.before": before,
        "github.event.pull_request.base.sha": base if event == "pull_request" else "",
        "github.event.pull_request.head.sha": head if event == "pull_request" else "",
        "github.sha": head,
    }
    try:
        env = {k: _resolve(str(v), ctx) for k, v in (step.get("env") or {}).items()}
    except _Unknown as e:
        return f"unmodelled expression {e}"
    out = repo / "github-output"
    out.write_text("", encoding="utf-8")
    env.update(
        PATH=os.environ.get("PATH", ""), GITHUB_OUTPUT=str(out), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull
    )
    # what a Windows process needs to start (judges-windows, PR 13); none of it is set on Linux
    env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP") if k in os.environ})
    # the bash on PATH, as CI's steps run it: a bare "bash" finds System32's (WSL) first on Windows
    r = subprocess.run(
        [shutil.which("bash") or "bash", "-eo", "pipefail", "-c", step["run"]], cwd=repo, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode:
        return f"exit {r.returncode}: {' '.join(r.stderr.split())[-200:]}"
    found = re.findall(r"^code=(\w+)$", out.read_text(encoding="utf-8"), re.MULTILINE)
    return found[-1] if found else "no code output"


def range_problems(wf: dict) -> list[str]:
    """C61, on the changes job's real script: what it decides for each order of pushes."""
    _, sha = _history()
    out = []
    got = decide(wf, "pull_request", before=sha["code"], base=sha["base"], head=sha["docs"])
    if got != "true":
        out.append(
            "a PR push must take its changed files from the PR base: a docs-only push right after a code push "
            f"must still run the code jobs (C61; got code={got})"
        )
    got = decide(wf, "pull_request", before=sha["code"], base=sha["code"], head=sha["docs"])
    if got != "false":
        out.append(f"a PR that changes only docs against its base must skip the code jobs (got code={got})")
    got = decide(wf, "push", before=sha["code"], base="", head=sha["docs"])
    if got != "true":
        out.append(
            "a push to main must always run the code jobs: a newer push cancels the older run, so the pushed "
            f"range alone can leave main's head with no code run (C61; got code={got})"
        )
    return out


# Codex round 11, row 5: the Windows split is proven by what each job runs, not by the text of its settings.
# Every job that runs check.sh lists, through check.sh's own pytest line, the test ids its shard runs on each
# system it runs on; on each system their union must be the whole suite. GRAPH_SHARD is a plain shard or one
# expression read by this table (no expression is evaluated): any other form is refused.
SHARD_FORMS = {"${{ matrix.os == 'windows-latest' && 'fast' || 'all' }}": {"windows-latest": "fast", "ubuntu-latest": "all"}}


@functools.cache
def listed(shard: str) -> frozenset[str]:
    """The test ids check.sh runs with this GRAPH_SHARD."""
    env = {**os.environ, "GRAPH_LIST_TESTS": "1", "GRAPH_SHARD": shard}
    # through the bash on PATH, as CI's steps run it: Windows cannot start a shell script as a program, and its
    # System32 bash (WSL), which a bare "bash" finds first there, is not the step's (judges-windows, PR 13)
    bash = shutil.which("bash")
    assert bash, "no bash on PATH to run check.sh with"
    res = subprocess.run([bash, str(ROOT / "graph" / "scripts" / "check.sh")], env=env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    assert res.returncode == 0, f"check.sh could not list shard {shard!r}"
    return frozenset(line for line in res.stdout.splitlines() if line.startswith("tests/") and "::" in line)


@functools.cache
def whole_suite() -> frozenset[str]:
    res = subprocess.run(["uv", "run", "-q", "pytest", "--collect-only", "-p", "no:cacheprovider"], cwd=ROOT / "graph", capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    assert res.returncode == 0, "the suite could not be collected"
    return frozenset(line for line in res.stdout.splitlines() if line.startswith("tests/") and "::" in line)


# Codex's whole-PR read of PR 5, row 3.2: a step is credited with the suite only when check.sh is a whole
# command of its own, read line by line: only the set-up lines below may come with it, and the step has no
# `if` and may not fail. Any other step that names check.sh (`true || ...`, a branch, an echo) is refused.
CHECK_LINE = re.compile(r'(?:[A-Z_]+=(?:"[^"$`\\]*(?:\$[A-Z_]+[^"$`\\]*)*"|[\w./-]+) )*(?:graph/)?scripts/check\.sh')
SETUP_LINE = re.compile(r'cd (?:"\$[A-Z_]+"|[\w./-]+)|git init -q \.|uv sync --locked')


def runs_check(step: dict, job: dict | None = None, wf: dict | None = None) -> bool | None:
    """True when the step runs check.sh as a whole command, False when it does not name it, None when it
    names it in a form this check cannot read as run: under a condition, allowed to fail (the step or its job),
    or in a shell other than plain bash (the step's, its job's default or the workflow's)."""
    run = str(step.get("run", ""))
    if "check.sh" not in run:
        return False
    if "if" in step or any(x.get("continue-on-error") not in (None, False) for x in (step, job or {})):
        return None
    shells = [step.get("shell"), *(((x.get("defaults") or {}).get("run") or {}).get("shell") for x in (job or {}, wf or {}))]
    if any(sh not in (None, "bash") for sh in shells):
        return None
    lines = [re.sub(r"\s+#.*$", "", line).strip() for line in run.splitlines()]
    lines = [line for line in lines if line]
    checks = [line for line in lines if CHECK_LINE.fullmatch(line)]
    if len(checks) != 1 or not all(CHECK_LINE.fullmatch(line) or SETUP_LINE.fullmatch(line) for line in lines):
        return None
    return True


def shard_problems(
    jobs: dict, listed: Callable[[str], frozenset[str]] = listed, whole: Callable[[], frozenset[str]] = whole_suite, wf: dict | None = None
) -> list[str]:
    out, per_os = [], {}
    for job_id, job in jobs.items():
        steps = []
        for st in (job or {}).get("steps") or []:
            got = runs_check(st, job or {}, wf)
            if got is None:
                out.append(f"job {job_id}: a step names check.sh but is not read as running it: {st.get('name', '')!r} (row 3.2)")
            elif got:
                steps.append(st)
        if not steps:
            continue
        runs_on = str(job.get("runs-on", ""))
        oses = ((job.get("strategy") or {}).get("matrix") or {}).get("os") or [] if "matrix.os" in runs_on else [runs_on]
        for step in steps:
            raw = str({**(job.get("env") or {}), **(step.get("env") or {})}.get("GRAPH_SHARD", "all"))
            for system in oses:
                shard = raw if raw in ("all", "fast", "slow") else SHARD_FORMS.get(raw, {}).get(system)
                if shard is None:
                    out.append(f"job {job_id}: a GRAPH_SHARD this check cannot read on {system}: {raw!r}")
                    continue
                per_os.setdefault(system, set()).update(listed(shard))
    if "windows-latest" not in per_os:
        out.append("no job runs the tests on Windows")
    for system, ran in sorted(per_os.items()):
        if missing := whole() - ran:
            out.append(f"on {system} no job runs {len(missing)} tests, e.g. {sorted(missing)[:2]}")
    return out


def problems(both: dict) -> list[str]:
    wf, rep = both.get("ci") or {}, both.get("report") or {}
    out = []
    on, jobs = _on(wf), wf.get("jobs") or {}
    if (on.get("push") or {}).get("branches") != ["main"]:
        out.append("push must run for main only")
    types = set((on.get("pull_request") or {}).get("types") or [])
    if not {"opened", "synchronize", "reopened"} <= types:
        out.append("every PR push must run (pull_request types opened, synchronize, reopened)")
    if "edited" in types or "edited" in yaml.safe_dump(wf):
        out.append(
            "ci.yml must not run on an edit of the PR text: its skipped jobs carry the real jobs' names and "
            "replace a red head's results (C59); the report check has its own workflow"
        )
    conc = wf.get("concurrency") or {}
    group = str(conc.get("group", ""))
    if conc.get("cancel-in-progress") is not True or "github.workflow" not in group or "github.ref" not in group:
        out.append("a newer push must cancel the older run (concurrency on workflow and ref, cancel-in-progress)")
    if "report" in jobs:
        out.append("the report check must not be a ci.yml job (C59): it lives in report.yml")
    # report-from-base: the report runs from the default branch, on pull_request_target
    rtypes = set((_on(rep).get("pull_request_target") or {}).get("types") or [])
    if not {"opened", "synchronize", "reopened", "edited"} <= rtypes:
        out.append("report.yml must run on every PR push and on every edit of the PR text")
    if set(rep.get("jobs") or {}) != {"report"}:
        out.append("report.yml must hold the report job and nothing else (no job named like a ci.yml job)")
    rjob = (rep.get("jobs") or {}).get("report")
    if "scripts/check_report.py --online" not in _runs(rjob):
        out.append("the report job must check the PR report online")
    elif "timeout-minutes" not in rjob:
        out.append("job report needs timeout-minutes")
    matrix = ((jobs.get("graph") or {}).get("strategy") or {}).get("matrix") or {}
    if matrix.get("os") != ["ubuntu-latest", "windows-latest"]:
        out.append("the graph job must run on Linux and Windows on every event (a fixed matrix)")
    out += shard_problems(jobs, wf=wf)
    for name in CODE_JOBS:
        cond = str((jobs.get(name) or {}).get("if", "")).strip()
        if cond != "needs.changes.outputs.code == 'true'":
            out.append(f"{name} must run on every code push, gated only by the docs-only check (got if: {cond!r})")
    text = yaml.safe_dump(wf)
    for word in ("draft", "full-ci", "labeled"):
        if word in text:
            out.append(f"nothing may depend on {word!r}: every PR push runs every job")
    if DOCS_ONLY not in _runs(jobs.get("changes")):
        out.append("a docs-only push must skip the code jobs (the changes job's case on openspec/* and *.md)")
    if "changes" in jobs:
        out += range_problems(wf)
    if (jobs.get("openspec") or {}).get("if"):
        out.append("openspec must run on every push, docs-only included")
    for name in EVERY_JOB:
        if name not in jobs:
            out.append(f"job {name} is missing")
        elif "timeout-minutes" not in jobs[name]:
            out.append(f"job {name} needs timeout-minutes")
        elif (per_os := limits(jobs[name])) is None:
            out.append(f"job {name}: a timeout this check cannot read: {jobs[name]['timeout-minutes']!r}")
        else:
            for system, limit in per_os.items():
                took = MEASURED.get(name, 0)
                took = took.get(system, max(took.values())) if isinstance(took, dict) else took
                if limit < MARGIN * took:
                    out.append(f"job {name} on {system}: timeout {limit} min is under {MARGIN}x its measured {took} min")
    return out


def test_ci_keeps_its_cost_rules():
    assert problems(BOTH) == []


_DELETE = object()


def _set(path: list, value, where: str = "ci") -> Callable[[dict], None]:
    def mutate(both: dict) -> None:
        node = both[where]
        for key in path[:-1]:
            node = node[key]
        if value is _DELETE:
            del node[path[-1]]
        else:
            node[path[-1]] = value

    return mutate


def _decide_env(name: str, value: str) -> Callable[[dict], None]:
    def mutate(both: dict) -> None:
        for step in both["ci"]["jobs"]["changes"]["steps"]:
            if step.get("id") == "decide":
                step["env"][name] = value

    return mutate


def _both(*mutations: Callable[[dict], None]) -> Callable[[dict], None]:
    def mutate(both: dict) -> None:
        for m in mutations:
            m(both)

    return mutate


def _edit_runs(job: str, old: str, new: str, where: str = "ci") -> Callable[[dict], None]:
    def mutate(both: dict) -> None:
        for step in both[where]["jobs"][job]["steps"]:
            if "run" in step:
                step["run"] = step["run"].replace(old, new)

    return mutate


ON = True  # PyYAML's key for `on`
MUTANTS: dict[str, Callable[[dict], None]] = {
    "push-for-every-branch": _set([ON, "push", "branches"], ["main", "feature"]),
    "no-synchronize": _set([ON, "pull_request", "types"], ["opened", "reopened"]),
    "edits-run-ci-again": _set([ON, "pull_request", "types"], ["opened", "synchronize", "reopened", "edited"]),
    "report-ignores-edits": _set([ON, "pull_request_target", "types"], ["opened", "synchronize", "reopened"], "report"),
    "report-back-in-ci": _set(["jobs", "report"], {"runs-on": "ubuntu-latest", "timeout-minutes": 5}),
    "report-workflow-runs-a-ci-job": _set(["jobs", "graph"], {"runs-on": "ubuntu-latest"}, "report"),
    "no-cancel": _set(["concurrency", "cancel-in-progress"], False),
    "group-without-ref": _set(["concurrency", "group"], "${{ github.workflow }}"),
    "windows-only-sometimes": _set(
        ["jobs", "graph", "strategy", "matrix", "os"], "${{ fromJSON(needs.changes.outputs.os) }}"
    ),
    "linux-only": _set(["jobs", "graph", "strategy", "matrix", "os"], ["ubuntu-latest"]),
    "vendored-gated-on-full": _set(
        ["jobs", "vendored", "if"], "needs.changes.outputs.code == 'true' && needs.changes.outputs.full == 'true'"
    ),
    "docker-on-docs-only-pushes": _set(["jobs", "docker", "if"], _DELETE),
    "draft-gate-back": _set(
        ["jobs", "graph", "if"], "needs.changes.outputs.code == 'true' && !github.event.pull_request.draft"
    ),
    "label-gate-back": _set([ON, "pull_request", "types"], ["opened", "synchronize", "reopened", "edited", "labeled"]),
    "docs-only-runs-the-code-jobs": _edit_runs("changes", DOCS_ONLY, ""),
    # C61: the original mistake, a PR push's range taken from the previous push
    "pr-range-from-the-previous-push": _decide_env("PR_BASE", "${{ github.event.before }}"),
    # C61's sweep: a push to main deciding from its pushed range alone
    "push-skips-code-on-a-docs-push": _both(
        _decide_env("PR_BASE", "${{ github.event.pull_request.base.sha || github.event.before }}"),
        _edit_runs("changes", '[ "$EVENT" = pull_request ] && ', ""),
    ),
    "docs-pr-runs-the-code-jobs": _edit_runs("changes", "code=false", "code=true"),
    "openspec-skipped-on-docs": _set(["jobs", "openspec", "if"], "needs.changes.outputs.code == 'true'"),
    "report-offline": _edit_runs("report", " --online", "", "report"),
    "report-job-gone": _set(["jobs", "report"], _DELETE, "report"),
    "no-timeout": _set(["jobs", "docker", "timeout-minutes"], _DELETE),
    "the-slow-tests-run-on-linux": _set(["jobs", "graph-slow", "runs-on"], "ubuntu-latest"),
    "the-slow-tests-job-is-gone": _set(["jobs", "graph-slow"], _DELETE),
    "the-windows-graph-job-runs-only-the-slow-tests": _set(["jobs", "graph", "env", "GRAPH_SHARD"], "slow"),
    "the-slow-tests-are-left-out-and-not-run": _set(["jobs", "graph-slow", "env", "GRAPH_SHARD"], "fast"),
    "linux-leaves-out-the-slow-tests": _set(
        ["jobs", "graph", "env", "GRAPH_SHARD"], "${{ matrix.os == 'ubuntu-latest' && 'fast' || 'all' }}"
    ),
    "timeout-under-the-measured-time": _set(["jobs", "graph", "timeout-minutes"], 10),
    "windows-timeout-under-the-measured-time": _set(
        ["jobs", "graph", "timeout-minutes"], "${{ matrix.os == 'windows-latest' && 8 || 25 }}"
    ),
    "linux-gets-the-windows-timeout": _set(
        ["jobs", "graph", "timeout-minutes"], "${{ matrix.os == 'ubuntu-latest' && 9 || 25 }}"
    ),
    "a-timeout-in-another-form": _set(["jobs", "graph", "timeout-minutes"], "${{ 25 }}"),
    "slow-tests-timeout-under-the-measured-time": _set(["jobs", "graph-slow", "timeout-minutes"], 10),
    # Codex's whole-PR read of PR 5, row 3.2: a step was credited with the suite when its text named check.sh
    "the-slow-tests-step-runs-nothing-behind-an-or": _set(["jobs", "graph-slow", "steps", 3, "run"], "true || graph/scripts/check.sh"),
    "the-slow-tests-step-runs-it-only-under-a-false-branch": _set(
        ["jobs", "graph-slow", "steps", 3, "run"], "if false; then\n  graph/scripts/check.sh\nfi\n"
    ),
    "the-slow-tests-step-only-echoes-it": _set(["jobs", "graph-slow", "steps", 3, "run"], "echo graph/scripts/check.sh"),
    "the-slow-tests-step-is-skipped": _set(["jobs", "graph-slow", "steps", 3, "if"], "false"),
    "the-slow-tests-step-may-fail": _set(["jobs", "graph-slow", "steps", 3, "continue-on-error"], True),
    "the-slow-tests-step-only-parses-it": _set(["jobs", "graph-slow", "steps", 3, "shell"], "bash -n {0}"),
    "the-slow-tests-job-only-parses-its-steps": _set(["jobs", "graph-slow", "defaults"], {"run": {"shell": "bash -n {0}"}}),
    # the workflow sets no `defaults` (the judge from the base reads none), so this adds one
    "every-job-only-parses-its-steps": _set(["defaults"], {"run": {"shell": "bash -n {0}"}}),
    "the-slow-tests-job-may-fail": _set(["jobs", "graph-slow", "continue-on-error"], True),
}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_each_rule_fails_on_its_mutant(name):
    both = copy.deepcopy(BOTH)
    MUTANTS[name](both)
    assert problems(both), f"mutant {name!r} broke a rule and the check still passed"


def test_an_edit_of_the_pr_text_can_no_longer_turn_a_red_head_green():
    """C59, on the workflow that did it: ci.yml as of b875e3b ran on `edited`, with the report job in it."""
    old = copy.deepcopy(BOTH)
    old["ci"][ON]["pull_request"]["types"] = ["opened", "synchronize", "reopened", "edited"]
    old["ci"]["jobs"]["report"] = copy.deepcopy(REPORT["jobs"]["report"])
    old["report"] = {}
    found = " ".join(problems(old))
    assert "C59" in found and "report.yml" in found


def test_the_rules_catch_the_workflow_that_ran_out_of_minutes():
    old = yaml.safe_load(
        "on:\n  push:\n    branches: [main, terminal-runners]\n  pull_request:\n"
        "jobs:\n  graph:\n    strategy:\n      matrix:\n        os: [ubuntu-latest, windows-latest]\n"
    )
    assert len(problems({"ci": old, "report": REPORT})) >= 4


def test_empty_or_unparseable_workflows_fail():
    assert problems({})  # empty workflows keep no rule
    assert problems({"ci": CI, "report": {}})
    with pytest.raises(yaml.YAMLError):
        yaml.safe_load("on: [unclosed")


def test_the_windows_split_runs_every_test_on_each_system():
    """Codex round 11, rows 1 and 5: the split was checked by the text of GRAPH_SHARD, which proves nothing
    about what runs. Here check.sh itself lists what each job runs: on each system the union is the whole
    suite (both shards non-empty), and the check fails when a shard leaves out a file (a stand-in listing)."""
    jobs = CI["jobs"]
    assert shard_problems(jobs) == []
    assert listed("slow") and listed("fast") and not listed("slow") & listed("fast")
    one = sorted(listed("slow"))[0]
    short = lambda shard: listed(shard) - {one} if shard == "slow" else listed(shard)  # noqa: E731
    assert "on windows-latest no job runs 1 tests" in " ".join(shard_problems(jobs, short))
