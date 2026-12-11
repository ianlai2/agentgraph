"""A PR report may say "Ready to merge: yes" only beside a green CI run of the PR's head, every job in it (C46).

Every PR push runs every job, the Windows leg among them (the user's order B); a run missing any of
them (cancelled, skipped after a docs-only push, or from before the change) does not count. The report
names the run on a line `Full CI: run <id> ...`. In CI (the `report` job) this script reads the PR body
from the event, then asks the GitHub API for that run and its jobs: it must be for the PR's head commit,
have concluded `success`, and have every job of ci.yml at that commit green (but `changes`). A report that says "ready" without such
a run fails the check. Without a token (locally) it checks only that the line is there. Only the PR body
is checked: a "ready" in a comment is not.

    python scripts/check_report.py body.md            # offline: the line is there
    (CI) python scripts/check_report.py --online      # PR_BODY, HEAD_SHA, GITHUB_REPOSITORY and
                                                      # GITHUB_TOKEN must be set; the run is checked
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping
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
FIXED_IN = re.compile(r"\bfixed in `?([0-9a-f]{7,40})\b")
FAILED_TEST = re.compile(r"([\w./-]+\.py)::[\w\[\]./-]+")  # the test a flake's row names, `path.py::name`
NAMED_FILE = re.compile(r"`([\w./-]+\.\w+)(?:::[^`]*)?`")  # a file a row names in backticks
# Why a Corrections id does not name a fixed flake (codex round 9, row 9); None when it does
Fixed = Callable[[str, object], "str | None"]  # (Corrections id, run id) -> why it backs no re-run
WORKFLOW = ".github/workflows/ci.yml"
# Every job of ci.yml at the run's commit is required, read from the file at that commit (codex round 11,
# row 1), but `changes`, which only decides whether code changed. A required job counts as run only when
# every one of its checking steps, its named `run` steps, ran and succeeded (checklist item 31): a job whose
# set-up ran and whose checks were skipped by a step-level condition is "not run". A required job with no
# named run step is refused: nothing would show it checked anything.
NOT_REQUIRED = frozenset({"changes"})
COMMIT = re.compile(r"[0-9a-f]{40}")
Need = Mapping[str, "tuple[str, ...]"]  # required job name -> its checking steps


class WorkflowError(ValueError):
    """A workflow this reader cannot read exactly; whoever asked for its jobs refuses (fails closed)."""


_KEY = re.compile(r"(-\s+)?([A-Za-z_][\w-]*):(?:\s+(.*))?")
_MATRIX_REF = re.compile(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}")


def _value(raw: str | None, where: str) -> str:
    """A plain or simply quoted scalar, its comment dropped; anything else this reader refuses."""
    v = (raw or "").strip()
    if v.startswith(("'", '"')):
        end = v.find(v[0], 1)
        rest = v[end + 1 :].strip() if end > 0 else "?"
        if end < 0 or (rest and not rest.startswith("#")) or "\\" in v[:end] or v[end + 1 : end + 2] == v[0]:
            raise WorkflowError(f"{where}: a quoted value this reader does not read: {v!r}")
        return v[1:end]
    v = re.sub(r"\s#.*$", "", v).strip()
    if v.startswith(("&", "*", "!", "{", "|", ">", "<<")):
        raise WorkflowError(f"{where}: an anchor, alias, tag, mapping or block value: {v!r}")
    return v


def workflow_jobs(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """(job id, the name GitHub lists it by, its named `run` steps) for each job of a workflow, matrix jobs
    once per combination. Reads the block layout GitHub workflows here use (two-space indents) and refuses
    anything else, so a job can never go unseen; proven against a YAML parser over every revision of ci.yml
    (tests/repo/test_check_report.py)."""
    jobs: dict[str, dict] = {}
    job: dict = {}
    in_jobs, section, key8, step = False, "", "", None
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        ind, body, where = len(raw) - len(raw.lstrip(" ")), raw.strip(), f"line {n}"
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise WorkflowError(f"{where}: a tab in the indent")
        if ind == 0:
            in_jobs = body == "jobs:"
            continue
        if not in_jobs:
            continue
        m = _KEY.fullmatch(body)
        if ind == 2:
            if not m or m[1] or m[3]:
                raise WorkflowError(f"{where}: not a job id: {body!r}")
            job = jobs[m[2]] = {"name": None, "matrix": {}, "steps": []}
            section = ""
        elif ind == 4:
            if not m or m[1]:
                raise WorkflowError(f"{where}: not a job key: {body!r}")
            section = m[2]
            if section == "name":
                job["name"] = _value(m[3], where)
        elif section == "strategy" and ind == 6:
            if not m or m[1] or (m[2] == "matrix") != (m[3] is None):
                raise WorkflowError(f"{where}: a strategy this reader does not read: {body!r}")
            key8 = "" if m[2] == "matrix" else "-"
        elif section == "strategy" and key8 != "-" and ind == 8:
            if not m or m[1] or m[2] in ("include", "exclude"):
                raise WorkflowError(f"{where}: a matrix this reader does not read: {body!r}")
            key8, vals = m[2], m[3]
            if vals is not None:
                lst = re.fullmatch(r"\[([^\[\]{}]*)\]", _value(vals, where))
                if not lst:
                    raise WorkflowError(f"{where}: a matrix value that is not a flat list: {vals!r}")
                job["matrix"][key8] = [_value(v, where) for v in lst[1].split(",")]
            else:
                job["matrix"][key8] = []
        elif section == "strategy" and key8 not in ("", "-") and ind == 10 and body.startswith("- "):
            job["matrix"][key8].append(_value(body[2:], where))
        elif section == "steps" and ind == 6:
            if not body.startswith("- "):
                raise WorkflowError(f"{where}: a step that is not a list item: {body!r}")
            step = {}
            job["steps"].append(step)
            if m and m[1]:
                step[m[2]] = m[3]
            elif not m:
                raise WorkflowError(f"{where}: a step this reader does not read: {body!r}")
        elif section == "steps" and ind == 8 and step is not None:
            if not m or m[1]:
                raise WorkflowError(f"{where}: a step key this reader does not read: {body!r}")
            step[m[2]] = m[3]
        elif section == "steps" and ind < 8:
            raise WorkflowError(f"{where}: an indent this reader does not read: {body!r}")
    out = []
    for job_id, j in jobs.items():
        named = tuple(_value(s["name"], job_id) for s in j["steps"] if "name" in s and "run" in s)
        combos = [dict(zip(j["matrix"], vals, strict=True)) for vals in itertools.product(*j["matrix"].values())]
        for combo in combos:
            shown = j["name"] or job_id
            if combo and j["name"] is None:
                shown = f"{job_id} ({', '.join(combo.values())})"
            elif combo and not _MATRIX_REF.search(shown):
                raise WorkflowError(f"job {job_id!r}: a matrix job whose name names no matrix value")
            elif not combo and _MATRIX_REF.search(shown):
                raise WorkflowError(f"job {job_id!r}: a name that names a matrix it does not have")
            shown = _MATRIX_REF.sub(lambda r, c=combo: c[r[1]], shown)
            if "${{" in shown:
                raise WorkflowError(f"job {job_id!r}: a name with an expression this reader does not read")
            out.append((job_id, shown, named))
    return out


def required_jobs(text: str) -> dict[str, tuple[str, ...]]:
    """The jobs a green run of this workflow must have run, each with its checking steps."""
    need = {name: steps for job_id, name, steps in workflow_jobs(text) if job_id not in NOT_REQUIRED}
    if not need or not all(need.values()):
        raise WorkflowError(f"a required job with no named run step: {sorted(n for n, s in need.items() if not s)}")
    return need


def jobs_at(sha: object, path: object = WORKFLOW, repo: str = ".") -> dict[str, tuple[str, ...]]:
    """The required jobs of the workflow file as it was at commit `sha`, never as the working tree has it."""
    if not isinstance(sha, str) or not COMMIT.fullmatch(sha) or path != WORKFLOW:
        raise WorkflowError(f"no workflow to read at {str(sha)[:40]!r}, {path!r}")
    res = subprocess.run(["git", "-C", repo, "show", f"{sha}:{path}"], capture_output=True, text=True)
    if res.returncode != 0:
        raise WorkflowError(f"cannot read {path} at {sha[:12]}")
    return required_jobs(res.stdout)


def problems(
    body: str,
    run: dict | None = None,
    jobs: list[dict] | None = None,
    head: str | None = None,
    fixed: Fixed | None = None,
    need: Need | None = None,
) -> list[str]:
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
    if need is None:
        out.append(f"no job list for full CI run {rid}: ci.yml at its commit could not be read")
        need = {}
    green = {name for j in jobs or [] if (name := j.get("name")) in need and ran(j, need[name])}
    if missing := sorted(set(need) - green):
        out.append(f"full CI run {rid} has no green {', '.join(missing)}")
    line = next(m[0] for m in RUN_LINE.finditer(body) if m[1] == rid)
    if why := rerun_problem(run, line, f"full CI run {rid}", fixed):
        out.append(why)
    return out


def attempt(run: dict) -> int | None:
    """The attempt of the run the API returned, or None when it does not say."""
    n = run.get("run_attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def rerun_problem(run: dict, line: str, where: str, fixed: Fixed | None = None) -> str | None:
    """Why a green `run` cannot back `line` because it needed a re-run (C85, checklist item 26); None if it can.
    A re-run counts only if the line names the attempt and a Corrections id whose row names the commit that
    fixed the flake, an ancestor of the head (`fixed`, codex round 9, row 9)."""
    n = attempt(run)
    if n is None:
        return f"{where}: the API does not say which attempt it is, so it cannot back a green"
    if n == 1:
        return None
    named, ids = ATTEMPT.search(line), FLAKE.findall(line)
    if not (named and int(named[1]) == n and ids):
        return (
            f"{where} was green only on attempt {n}: a re-run is not proof (checklist item 26) unless the line "
            f"names attempt {n} and the flake's Corrections id (C<n>)"
        )
    if fixed is None:
        return f"{where} was green only on attempt {n}, and there is no Corrections log to check {ids[0]} against"
    # codex round 10, row 2: every id the line cites must qualify, not any one of them
    whys = [fixed(cid, run.get("id")) for cid in dict.fromkeys(ids)]
    if any(whys):
        return f"{where} was green only on attempt {n}: {'; '.join(w for w in whys if w)}"
    return None


def flake_fix(
    cid: str,
    run_id: object,
    notes: str,
    is_ancestor: Callable[[str], bool],
    changed: Callable[[str], set[str]],
) -> str | None:
    """Why `cid` names no fixed flake of run `run_id`: its Corrections row must name the failing test
    (`path.py::name`), the run whose attempt was red (`run <id>`), and `fixed in <commit>`, an ancestor of the
    head that changes that test's file or a file the row names (codex round 10, row 2)."""
    rows = [x for x in notes.splitlines() if re.match(rf"^\|\s*{re.escape(cid)}\s*\|", x)]
    if not rows:
        return f"{cid} has no Corrections row at the head"
    row = "\n".join(rows)
    tests = FAILED_TEST.findall(row)
    if not tests:
        return f"{cid}'s Corrections row names no failing test (`path.py::name`)"
    if not re.search(rf"\brun {re.escape(str(run_id))}\b", row):
        return f"{cid}'s Corrections row does not name the red attempt's run (run {run_id})"
    shas = [m[1] for m in FIXED_IN.finditer(row)]
    if not shas:
        return f"{cid}'s Corrections row names no 'fixed in <commit>'"
    named = set(tests) | set(NAMED_FILE.findall(row))
    for sha in shas:
        if not is_ancestor(sha):
            return f"the commit that fixed {cid} ({sha}) is not an ancestor of the head"
        files = changed(sha)
        if not any(f == p or f.endswith("/" + p) for f in files for p in named):
            return f"the commit that fixed {cid} ({sha}) changes neither the test nor a file its row names"
    return None


def fixed_at(head: str, repo: str = ".") -> Fixed:
    """`flake_fix` against every Corrections log (`openspec/**/notes.md`) as it is at `head` in `repo`."""

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8")

    listed = git("ls-tree", "-r", "--name-only", head, "--", "openspec").stdout.splitlines()
    notes = "\n".join(git("show", f"{head}:{p}").stdout for p in listed if p.endswith("notes.md"))

    def is_ancestor(sha: str) -> bool:
        return git("merge-base", "--is-ancestor", sha, head).returncode == 0

    def changed(sha: str) -> set[str]:
        return set(git("diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-m", sha).stdout.split())

    return lambda cid, run_id: flake_fix(cid, run_id, notes, is_ancestor, changed)


def ran(job: dict, need: tuple[str, ...]) -> bool:
    """Whether a job of the run concluded success with every one of its checking steps run and succeeded."""
    steps = {st.get("name"): st.get("conclusion") for st in job.get("steps") or [] if isinstance(st, dict)}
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
        try:
            need = jobs_at(run.get("head_sha"), run.get("path"))
        except WorkflowError as e:
            print(f"report: {e}", file=sys.stderr)
            need = None
        found = problems(body, run, _get(api + "/jobs?per_page=100", token)["jobs"], head, fixed_at(str(head)), need)
    for p in found:
        print(f"report: {p}", file=sys.stderr)
    print("report: ok" if not found else "report: not ready", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
