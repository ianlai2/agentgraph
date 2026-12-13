"""Notes and PR bodies against evidence: the run results and mutant counts they claim are checked against what
CI recorded (the GitHub API: the run, its jobs, the Linux graph job's log).

A claim is a line naming `CI run <id> on <sha>` (or `at <sha>`). On that line, "green", "success" or "passed"
claims the run succeeded with every job and its checking steps run (scripts/check_report.py); "red", "failed" or
"failure" (or "cancelled", "timed out") claims it did not succeed; both on one line claim it did not succeed. `<k>/<n> mutants` or `<k> of <n> mutants` claims
the mutant line of the graph (ubuntu-latest) job's log: killed=<k> ... of <n> mutants. A run that is still going
cannot back a result (C68). A run that cannot be read fails the claim. A green claim on a run that needed more
than one attempt always fails, whatever its line names (checklist item 26, as the owner decided after codex
round 11 row 4): the fix is pushed and a run of the new head green on attempt 1 is cited instead; each
claim's run is printed with its attempt.

Read: the PR body, and the lines the PR adds to any notes.md.

    (CI) python scripts/check_claims.py --base BASE --head HEAD    # PR_BODY, GITHUB_TOKEN, GITHUB_REPOSITORY

What it cannot observe: a claim outside that grammar (prose with no run id), a local result (CI has no record of
it), lines a PR did not add, and logs GitHub no longer keeps.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

_spec = importlib.util.spec_from_file_location("check_report", Path(__file__).resolve().parent / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)
_spec = importlib.util.spec_from_file_location("check_public_text", Path(__file__).resolve().parent / "check_public_text.py")
assert _spec and _spec.loader
check_public_text = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_public_text)

CLAIM = re.compile(r"\bCI run (\d{1,20}) (?:on|at) `?([0-9a-f]{7,40})\b`?", re.I)
GREEN = re.compile(r"\b(green|success|passed)\b", re.I)
RED = re.compile(r"\b(red|failed|failure|cancelled|timed out)\b", re.I)
MUTANTS = re.compile(r"\b(\d+)\s*(?:/|of)\s*(\d+) mutants\b")
LOG_JOB = "graph (ubuntu-latest)"
Fetch = Callable[[str, int], object]


@dataclass(frozen=True)
class Claim:
    run: int
    sha: str
    result: str | None  # green, red, mixed, or None
    mutants: int | None  # the total claimed
    killed: int | None
    line: str


def claims(text: str) -> list[Claim]:
    out = []
    for line in text.splitlines():
        m = CLAIM.search(line)
        if not m:
            continue
        g, r = bool(GREEN.search(line)), bool(RED.search(line))
        result = "mixed" if g and r else "green" if g else "red" if r else None
        mm = MUTANTS.search(line)
        out.append(
            Claim(int(m[1]), m[2].lower(), result, int(mm[2]) if mm else None, int(mm[1]) if mm else None, line[:160])
        )
    return out


def claims_in_diff(diff: str) -> list[Claim]:
    """Claims in the lines a unified diff adds to a notes.md."""
    out = []
    for path, _, text in check_public_text.added_lines(diff):  # row 6: headers read by place, not by prefix
        if path.endswith("notes.md"):
            out += claims(text)
    return out


def _failed(job: dict) -> bool:
    """Whether a job of the run ended failed, cancelled or timed out after it ran at least one step."""
    steps = [st for st in job.get("steps") or [] if isinstance(st, dict)]
    ran = any(st.get("conclusion") in ("success", "failure", "cancelled", "timed_out") for st in steps)
    return job.get("conclusion") in ("failure", "cancelled", "timed_out") and ran


def check(
    c: Claim, fetch: Fetch, need_at: Callable[[object], Mapping] | None = None
) -> list[str]:
    where = f"CI run {c.run}"
    try:
        run = fetch("run", c.run)
        jobs = fetch("jobs", c.run)
    except Exception as e:  # noqa: BLE001 - a claim that cannot be checked fails
        return [f"{where}: cannot read it from the API ({e.__class__.__name__}): {c.line}"]
    if not isinstance(run, dict) or not isinstance(jobs, list):
        return [f"{where}: the API gave no run or jobs: {c.line}"]
    out = []
    if run.get("path") != check_report.WORKFLOW:  # codex's whole-PR read of PR 5, row 3.5: another workflow's run
        out.append(f"{where} is not a run of {check_report.WORKFLOW} (it ran {run.get('path')!r}), so it backs no claim: {c.line}")
        return out
    if not str(run.get("head_sha", "")).startswith(c.sha):
        out.append(f"{where} ran at {str(run.get('head_sha'))[:7]}, not {c.sha}: {c.line}")
    if (c.result or c.mutants) and run.get("status", "completed") != "completed":
        out.append(f"{where} is still {run.get('status')}: no result can be claimed yet: {c.line}")
        return out
    concl = run.get("conclusion")
    if c.result == "green":
        try:  # codex round 11, row 1: the jobs ci.yml had at the run's commit, never a list kept here
            # a claim says what a run recorded on the CI it had: the judge's minimum backs "ready", not a claim
            need = need_at(run.get("head_sha")) if need_at else check_report.jobs_at(run.get("head_sha"), minimum={})
        except check_report.WorkflowError as e:
            return [f"{where}: {e}: {c.line}"]
        ran = {j.get("name") for j in jobs if j.get("name") in need and check_report.ran(j, need[j.get("name")])}
        unrun = sorted(set(need) - ran)
        if concl != "success" or unrun:
            out.append(f"{where} is claimed green; CI recorded {concl}, not run or not green: {unrun}: {c.line}")
        elif why := check_report.rerun_problem(run, where):
            out.append(f"{why}: {c.line}")
    elif c.result in ("red", "mixed") and (concl == "success" or not any(_failed(j) for j in jobs)):
        # codex round 8, row 8: a run whose jobs ran no step shows no failure, cancelled or not
        out.append(f"{where} is claimed to have failed; CI recorded {concl}, with no job that ran a step and failed: {c.line}")
    if c.mutants is not None:
        job = next((j for j in jobs if j.get("name") == LOG_JOB), None)
        try:
            log = str(fetch("log", int(job["id"]))) if job else ""
        except Exception:  # noqa: BLE001
            log = ""
        want = re.compile(rf"\bkilled={c.killed}\b.*\bof {c.mutants} mutants\b")
        if not any(want.search(x) for x in log.splitlines()):
            out.append(f"{where}: its {LOG_JOB} log does not show {c.killed} of {c.mutants} mutants killed: {c.line}")
    return out


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001
        return None


def api_fetch(repo: str, token: str) -> Fetch:
    base = f"https://api.github.com/repos/{repo}/actions"
    hdrs = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    cache: dict[tuple[str, int], object] = {}

    def get(url: str) -> bytes:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=60) as r:
            return r.read()

    def fetch(what: str, rid: int) -> object:
        if (what, rid) in cache:
            return cache[(what, rid)]
        if what == "run":
            got: object = json.loads(get(f"{base}/runs/{rid}"))
        elif what == "jobs":
            got = json.loads(get(f"{base}/runs/{rid}/jobs?per_page=100"))["jobs"]
        else:
            # the log is a redirect to storage that must not get the token
            opener = urllib.request.build_opener(_NoRedirect)
            try:
                with opener.open(urllib.request.Request(f"{base}/jobs/{rid}/logs", headers=hdrs), timeout=120) as r:
                    got = r.read().decode("utf-8", "replace")  # served directly, without a redirect
            except urllib.error.HTTPError as e:
                if e.code not in (301, 302, 303, 307, 308):
                    raise
                with urllib.request.urlopen(e.headers["Location"], timeout=120) as r:
                    got = r.read().decode("utf-8", "replace")
        cache[(what, rid)] = got
        return got

    return fetch


def main(argv: list[str]) -> int:
    args = argv[1:]
    base = args[args.index("--base") + 1] if "--base" in args[:-1] else None
    head = args[args.index("--head") + 1] if "--head" in args[:-1] else "HEAD"
    found = claims(os.environ.get("PR_BODY", ""))
    if base:
        diff = subprocess.run(
            ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", base, head],
            check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).stdout  # fmt: skip
        found += claims_in_diff(diff)
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if found and not (token and repo):
        print("claims: there are claims to check, and no GITHUB_TOKEN or GITHUB_REPOSITORY", file=sys.stderr)
        return 1
    fetch = api_fetch(str(repo), str(token)) if found else None
    bad = [p for c in found for p in check(c, fetch)] if fetch else []
    for c in found if fetch else []:  # the attempt of each run cited (C85): a re-run shows, whatever is claimed
        try:
            run = fetch("run", c.run)
            n = check_report.attempt(run) if isinstance(run, dict) else None
        except Exception:  # noqa: BLE001 - check() has already reported a run it cannot read
            n = None
        print(f"claims: CI run {c.run} on {c.sha}: attempt {n or 'unknown'}", file=sys.stderr)
    for p in bad:
        print(f"claims: {p}", file=sys.stderr)
    print(f"claims: {len(found)} checked, {len(bad)} problem(s)", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
