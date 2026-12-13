"""Notes and PR bodies against evidence: the run results and mutant counts they claim are checked against what
CI recorded (the GitHub API: the run, its jobs, their logs).

A claim is a line naming `CI run <id> on <sha>` (or `at <sha>`). On that line, "green", "success" or "passed"
claims the run succeeded with every job and its checking steps run (scripts/check_report.py); "red", "failed" or
"failure" (or "cancelled", "timed out") claims it did not succeed; both on one line claim it did not succeed. `<k>/<n> mutants` or `<k> of <n> mutants` claims
a harness's own line in the run's job logs, read only from the jobs whose steps run that harness: the judges'
(`prove-judges: <k> of <n> mutants killed`), which every such job prints once, the same in each; or the graph's
(`killed=<k> survived=0 ... of <n> mutants`, from graph/scripts/check.sh), whose legs prove different sets, so the
claim names the largest set a leg printed and every leg that printed one killed all of its own. Every job that
runs a harness must have succeeded. A run that is still going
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
# The third read of PR 11, row 6: one reader, for the line the harness prints (scripts/prove_judges.py), as a
# job's log keeps it (a timestamp first). The adversarial self-read: a job the head added could print the line
# while the real harness crashed, so only the jobs whose steps run the harness (in ci.yml at the run's commit)
# are read, each must have succeeded and printed it, and all must print the count claimed.
HARNESS = "scripts/prove_judges.py"
HARNESS_LINE = re.compile(r"^(?:\S+ )?prove-judges: (\d+) of (\d+) mutants killed\s*$", re.M)
# The stack's claims count the graph's harness (graph/scripts/prove_tests.py, run by check.sh, the vendored copy's
# `scripts/check.sh` included): `killed=K survived=0 not-caught=0 missing=0 error=0 of N mutants`. A shard that
# runs no mutants (the slow tests) prints none, so its legs are read as a set, never each required to print.
GRAPH_HARNESS = re.compile(r"(?:^|[\s/])scripts/(?:check\.sh|prove_tests\.py)\b")
GRAPH_LINE = re.compile(r"^(?:\S+ )?killed=(\d+)((?: [a-z-]+=\d+)*) of (\d+) mutants\s*$", re.M)
Fetch = Callable[[str, int], object]


@dataclass(frozen=True)
class Claim:
    run: int
    sha: str
    result: str | None  # green, red, mixed, or None
    mutants: int | None  # the total claimed first
    killed: int | None
    line: str
    counts: tuple[tuple[int, int], ...] = ()  # every (killed, total) the claim gives, in order


def harness_counts(log: str) -> list[tuple[int, int]]:
    """Each (killed, total) the harness's own line in a log reports."""
    return [(int(k), int(n)) for k, n in HARNESS_LINE.findall(log)]


def graph_counts(log: str) -> list[tuple[int, int, bool]]:
    """Each (killed, total, clean) the graph harness's line in a log reports; clean: every other count is 0."""
    return [(int(k), int(n), all(x.endswith("=0") for x in rest.split())) for k, rest, n in GRAPH_LINE.findall(log)]


def claims(text: str) -> list[Claim]:
    """Every claim in the text. A line may hold several: each is read from its own words, from where it starts
    (the line's start, for the first) to where the next starts (the adversarial self-read: only the first
    claim on a line was read)."""
    out = []
    for line in text.splitlines():
        found = list(CLAIM.finditer(line))
        for i, m in enumerate(found):
            words = line[0 if i == 0 else m.start() : found[i + 1].start() if i + 1 < len(found) else len(line)]
            g, r = bool(GREEN.search(words)), bool(RED.search(words))
            result = "mixed" if g and r else "green" if g else "red" if r else None
            counts = tuple((int(k), int(n)) for k, n in MUTANTS.findall(words))  # every count, not the first only
            first = counts[0] if counts else (None, None)
            out.append(Claim(int(m[1]), m[2].lower(), result, first[1], first[0], words[:160], counts))
    return out


def harness_jobs(text: str) -> dict[str, str]:
    """The jobs of a workflow, by the names GitHub lists them by, whose steps run a mutant harness: "judges" or
    "graph" (a job that runs both is read as the judges')."""
    jobs, out = check_report.parse_jobs(text), {}
    for job_id, name, _ in check_report.workflow_jobs(text):
        runs = [str(st.get("run") or "") for st in jobs[job_id]["steps"]]
        if any(HARNESS in r for r in runs):
            out[name] = "judges"
        elif any(GRAPH_HARNESS.search(r) for r in runs):
            out[name] = "graph"
    return out


def harness_jobs_at(sha: object) -> dict[str, str]:
    """harness_jobs of ci.yml as it was at commit `sha`; raises WorkflowError if it cannot be read."""
    if not isinstance(sha, str) or not check_report.COMMIT.fullmatch(sha):
        raise check_report.WorkflowError(f"no workflow to read at {str(sha)[:40]!r}")
    res = subprocess.run(["git", "show", f"{sha}:{check_report.WORKFLOW}"], capture_output=True, text=True, encoding="utf-8")
    if res.returncode != 0:
        raise check_report.WorkflowError(f"cannot read {check_report.WORKFLOW} at {sha[:12]}")
    return harness_jobs(res.stdout)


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


def _count_problem(kind: str, logs: Mapping[str, tuple[str, object] | None], claimed: tuple) -> str:
    """Why the jobs that run one harness (each name to its log and conclusion, None if the run lists it not)
    do not back the counts a claim gives, or "" when they do. The judges' jobs print one count, which each
    claimed count must be; the graph's legs prove different sets: the first count claimed is the largest set a
    leg printed, and each other one a set some leg printed."""
    failed = sorted(n for n, got in logs.items() if got is None or got[1] != "success")
    if failed:
        return f"not every job that runs a harness ({kind}: {sorted(logs)}) succeeded ({failed})"
    if kind == "judges":
        counts = {n: harness_counts(got[0]) for n, got in logs.items() if got}
        if silent := sorted(n for n, x in counts.items() if len(x) != 1):
            return f"not every job that runs a harness ({kind}) printed its count once ({silent})"
        if len(printed := {x[0] for x in counts.values()}) > 1:
            return f"its jobs disagree on the mutant count ({counts})"
        shown = next(iter(printed))
        wrong = [x for x in claimed if x != shown]
        return f"the {kind} harness printed {shown}, not {wrong[0][0]} of {wrong[0][1]}" if wrong else ""
    else:
        lines = {n: graph_counts(got[0]) for n, got in logs.items() if got}
        if any(not clean or k != n for x in lines.values() for k, n, clean in x):
            return f"a graph leg did not kill all of its mutants ({lines})"
        every = [x[:2] for found in lines.values() for x in found]
        if not every:
            return f"the {kind} harness printed no count"
        shown = max(every, key=lambda x: x[1])
        if claimed[0] != shown:
            return f"the {kind} harness printed {shown} on its largest leg, not {claimed[0][0]} of {claimed[0][1]}"
        if wrong := [x for x in claimed[1:] if x not in every]:
            return f"no {kind} leg printed {wrong[0][0]} of {wrong[0][1]} (they printed {sorted(set(every))})"
        return ""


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
    if c.result is None:  # the adversarial self-read: "succeeded" (or "all passing, 35 of 35 mutants") went unread
        return [
            f"{where}: the claim names no result this check reads (green, success, passed; red, failed, failure,"
            f" cancelled, timed out), a mutant count included; say one, or cite the run without 'CI run <id> on"
            f" <sha>': {c.line}"
        ]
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
        try:
            runs_it = harness_jobs_at(run.get("head_sha"))
        except check_report.WorkflowError as e:
            return out + [f"{where}: {e}: {c.line}"]
        logs = {}
        for j in jobs:
            if j.get("name") not in runs_it:
                continue
            try:
                logs[j.get("name")] = (str(fetch("log", int(j["id"]))), j.get("conclusion"))
            except Exception:  # noqa: BLE001 - a log that cannot be read shows no count
                logs[j.get("name")] = ("", j.get("conclusion"))
        claimed = c.counts or ((c.killed, c.mutants),)
        why = {kind: _count_problem(kind, {n: logs.get(n) for n, k in runs_it.items() if k == kind}, claimed)
               for kind in sorted(set(runs_it.values()))}
        if not why:
            out.append(f"{where}: no job of ci.yml runs a mutant harness, so {c.killed} of {c.mutants} mutants is not backed: {c.line}")
        elif all(why.values()):  # backed when one harness's jobs back it
            out += [f"{where}: {p}, so {c.killed} of {c.mutants} mutants is not backed: {c.line}" for p in why.values()]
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


def diff_of(base: str, head: str, cwd: Path | None = None) -> str:
    """The diff whose added lines are read: as text, so a NUL byte in a notes file hides none of its claims, and
    with no renames, so a file moved to a notes path is read whole (the adversarial self-read)."""
    return subprocess.run(
        ["git", "diff", "--text", "--no-renames", "--unified=0", "--no-color", "--no-ext-diff", base, head],
        cwd=cwd, check=True, capture_output=True,
    ).stdout.decode("utf-8", errors="replace")  # fmt: skip  # bytes: text mode would read a lone CR as a line end


def main(argv: list[str]) -> int:
    args = argv[1:]
    base = args[args.index("--base") + 1] if "--base" in args[:-1] else None
    head = args[args.index("--head") + 1] if "--head" in args[:-1] else "HEAD"
    body = os.environ.get("PR_BODY", "")
    if not body.strip():  # checklist item 16: an empty input is no pass (a workflow that lost the body)
        print("claims: no PR body to read (PR_BODY is empty)", file=sys.stderr)
        return 1
    found = claims(body)
    if base:
        found += claims_in_diff(diff_of(base, head))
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
