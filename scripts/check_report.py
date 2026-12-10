"""A PR report may say "Ready to merge: yes" only beside a green CI run of the PR's head, every job in it (C46).

Every PR push runs all five jobs, the Windows leg among them (the user's order B); a run missing any of
them (cancelled, skipped after a docs-only push, or from before the change) does not count. The report
names the run on a line `Full CI: run <id> ...`. In CI (the `report` job) this script reads the PR body
from the event, then asks the GitHub API for that run and its jobs: it must be for the PR's head commit,
have concluded `success`, and have every job in FULL_JOBS green. A report that says "ready" without such
a run fails the check. Without a token (locally) it checks only that the line is there. Only the PR body
is checked: a "ready" in a comment is not.

    python scripts/check_report.py body.md            # offline: the line is there
    (CI) python scripts/check_report.py --online      # PR_BODY, HEAD_SHA, GITHUB_REPOSITORY and
                                                      # GITHUB_TOKEN must be set; the run is checked
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

# Only a verdict line counts, at the start of a line, and the last one wins (C49): prose that quotes
# the phrase is not a verdict. A run is cited the same way, and exactly one run may be cited.
VERDICT = re.compile(r"^[*_ \t]*ready to merge:[*_ \t]*(yes|no)\b", re.IGNORECASE | re.MULTILINE)
RUN = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+)", re.IGNORECASE | re.MULTILINE)
RUN_LINE = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+).*$", re.IGNORECASE | re.MULTILINE)
# C85 (checklist item 26): a green that needed a re-run is not proof unless the line citing it names the
# attempt and the flake's Corrections id (`attempt 2 ... C85`). check_claims.py applies the same rule.
ATTEMPT = re.compile(r"\battempt (\d+)\b", re.IGNORECASE)
FLAKE = re.compile(r"\bC\d+\b")
WORKFLOW = ".github/workflows/ci.yml"
FULL_JOBS = frozenset({"graph (ubuntu-latest)", "graph (windows-latest)", "vendored", "docker", "openspec"})
# The steps of each job that check something: ci.yml's named `run` steps (tests/repo/test_check_report.py reads
# them off ci.yml). A job counts as run only when every one of them ran and succeeded (checklist item 31): a job
# whose set-up ran and whose checks were skipped by a step-level condition is "not run".
_GRAPH = ("install", "checks (ruff, format, pyright, import-linter, pytest, mutants)")
CHECK_STEPS = {
    "graph (ubuntu-latest)": _GRAPH,
    "graph (windows-latest)": _GRAPH,
    "vendored": ("copy graph/ alone", "checks in the copy"),
    "docker": ("build and smoke-test the image",),
    "openspec": ("validate changes and specs", "repo-level tests (AGENTS.md, features/, skills)"),
}


def problems(body: str, run: dict | None = None, jobs: list[dict] | None = None, head: str | None = None) -> list[str]:
    """Why `body` may not say it is ready to merge; empty if it may, or if its verdict is no."""
    if not VERDICT.search(body):
        return ["the report has no 'Ready to merge: yes' or 'Ready to merge: no' line"]
    if not ready(body):
        return []
    runs = cited_runs(body)
    if not runs:
        return ["the report says 'Ready to merge: yes' without a 'Full CI: run <id>' line"]
    if len(runs) > 1:
        return [f"the report cites several full CI runs ({', '.join(runs)}); cite the one for the head"]
    if run is None:
        return []
    rid, out = runs[0], []
    if not head:
        out.append("no PR head commit to check the run against")
    elif run.get("head_sha") != head:
        out.append(f"full CI run {rid} is for {str(run.get('head_sha'))[:7]}, not the PR head {head[:7]}")
    if run.get("path") != WORKFLOW:
        out.append(f"run {rid} is from {run.get('path')!r}, not {WORKFLOW}")
    if run.get("conclusion") != "success":
        out.append(f"full CI run {rid} concluded {run.get('conclusion')!r}, not 'success'")
    # C59 and item 31: a job counts only if it ran at this head: concluded success, and every checking step
    # ran and succeeded. A job skipped on an event (such as an edit of the PR text) has no steps.
    green = {name for j in jobs or [] if (name := j.get("name")) in FULL_JOBS and ran(j)}
    if missing := sorted(FULL_JOBS - green):
        out.append(f"full CI run {rid} has no green {', '.join(missing)}")
    line = next(m[0] for m in RUN_LINE.finditer(body) if m[1] == rid)
    if why := rerun_problem(run, line, f"full CI run {rid}"):
        out.append(why)
    return out


def attempt(run: dict) -> int | None:
    """The attempt of the run the API returned, or None when it does not say."""
    n = run.get("run_attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def rerun_problem(run: dict, line: str, where: str) -> str | None:
    """Why a green `run` cannot back `line` because it needed a re-run (C85, checklist item 26); None if it can."""
    n = attempt(run)
    if n is None:
        return f"{where}: the API does not say which attempt it is, so it cannot back a green"
    named = ATTEMPT.search(line)
    if n > 1 and not (named and int(named[1]) == n and FLAKE.search(line)):
        return (
            f"{where} was green only on attempt {n}: a re-run is not proof (checklist item 26) unless the line "
            f"names attempt {n} and the flake's Corrections id (C<n>)"
        )
    return None


def ran(job: dict) -> bool:
    """Whether a job of the run concluded success with every one of its checking steps run and succeeded."""
    steps = {st.get("name"): st.get("conclusion") for st in job.get("steps") or [] if isinstance(st, dict)}
    need = CHECK_STEPS.get(str(job.get("name")), ())
    return job.get("conclusion") == "success" and bool(need) and all(steps.get(n) == "success" for n in need)


def ready(body: str) -> bool:
    """Whether the last verdict line says yes."""
    verdicts = VERDICT.findall(body)
    return bool(verdicts) and verdicts[-1].lower() == "yes"


def cited_runs(body: str) -> list[str]:
    return sorted(set(RUN.findall(body)))


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main(argv: list[str]) -> int:
    online = "--online" in argv  # CI: a ready report that can't be checked against the API is refused
    args = [a for a in argv[1:] if a != "--online"]
    body = Path(args[0]).read_text(encoding="utf-8") if args else os.environ.get("PR_BODY", "")
    token, repo, head = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY"), os.environ.get("HEAD_SHA")
    found = problems(body)
    if not found and ready(body) and online and not (token and repo and head):
        missing = [n for n, v in (("GITHUB_TOKEN", token), ("GITHUB_REPOSITORY", repo), ("HEAD_SHA", head)) if not v]
        found = [f"the report says ready, and CI cannot check its run: {', '.join(missing)} not set"]
    elif not found and ready(body) and token and repo:
        api = f"https://api.github.com/repos/{repo}/actions/runs/{cited_runs(body)[0]}"
        run = _get(api, token)
        print(f"report: full CI run {cited_runs(body)[0]}: attempt {attempt(run) or 'unknown'}", file=sys.stderr)
        found = problems(body, run, _get(api + "/jobs?per_page=100", token)["jobs"], head)
    for p in found:
        print(f"report: {p}", file=sys.stderr)
    print("report: ok" if not found else "report: not ready", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
