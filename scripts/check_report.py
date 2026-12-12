"""A PR report may say "Ready to merge: yes" only beside a green CI run of the PR's head, every job in it (C46).

Every PR push runs every job, the Windows leg among them (the user's order B); a run missing any of
them (cancelled, skipped after a docs-only push, or from before the change) does not count. The report
names the run on a line `Full CI: run <id> ...`. In CI (the `report` job) this script reads the PR body
from the event, then asks the GitHub API for that run and its jobs: it must be for the PR's head commit,
have concluded `success`, and have every job of ci.yml at that commit green (but `changes`). A report that says "ready" without such
a run fails the check. Without a token (locally) it checks only that the line is there. Only the PR body
is checked: a "ready" in a comment is not.

The jobs are read from ci.yml at the run's head commit, and the head must contain the tip of its base branch
(BASE_REF, read at check time; codex round 13, row 1): then the merge ref a pull-request run ran is the head's
tree, so that ci.yml is the workflow that ran.

    python scripts/check_report.py body.md            # offline: the line is there
    (CI) python scripts/check_report.py --online      # PR_BODY, HEAD_SHA, GITHUB_REPOSITORY and
                                                      # GITHUB_TOKEN must be set; the run is checked
"""

from __future__ import annotations

import datetime
import itertools
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
import urllib.parse
import urllib.request
from pathlib import Path

# Only a verdict line counts, at the start of a line, and the last one wins (C49): prose that quotes
# the phrase is not a verdict. A run is cited the same way, and exactly one run may be cited.
VERDICT = re.compile(r"^[*_ \t]*ready to merge:[*_ \t]*(yes|no)\b", re.IGNORECASE | re.MULTILINE)
RUN = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+)", re.IGNORECASE | re.MULTILINE)
RUN_LINE = re.compile(r"^[*_ \t]*full CI:[*_ \t]*run\s+(\d+).*$", re.IGNORECASE | re.MULTILINE)
# C85 (checklist item 26): a green that needed a re-run is not proof unless the line citing it names the
# attempt and the flake's Corrections id (`attempt 2 ... C85`). check_claims.py applies the same rule.
WORKFLOW = ".github/workflows/ci.yml"
# Every job of ci.yml at the run's commit is required, read from the file at that commit (codex round 11,
# row 1), but `changes`, which only decides whether code changed. A required job counts as run only when
# every one of its checking steps, its named `run` steps, ran and succeeded (checklist item 31): a job whose
# set-up ran and whose checks were skipped by a step-level condition is "not run". A required job with no
# named run step is refused: nothing would show it checked anything.
NOT_REQUIRED = frozenset({"changes"})
# Actions that only set a job up (or keep its evidence): the only ones a step may use unnamed. Any other
# action may check something, so it is named and counted as a checking step (row 3.4).
SETUP_ACTIONS = frozenset({"actions/checkout", "astral-sh/setup-uv", "actions/setup-node", "actions/setup-python", "actions/cache", "actions/upload-artifact"})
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


def _run_opens_block(value: str | None, where: str) -> bool:
    """Codex round 13, rows 2 and 3: a `run` value is read exactly or refused. `|` alone opens a block, read
    whole; a plain command is one line; any other block style, a comment after `|`, or nothing, fails; and
    (round 14, row 2) a quoted plain value or a backslash in one fails, since the checks read text."""
    v = (value or "").strip()
    if v == "|":
        return True
    if not v or v[0] in "|>":
        raise WorkflowError(f"{where}: a run header this reader does not read exactly: {v!r}")
    if v[0] in "'\"" or "\\" in v:  # codex round 14, row 2: the checks read the text, never a decoded value
        raise WorkflowError(f"{where}: a quoted run value or an escape in one, read as text, not decoded: {v!r}")
    return False


def parse_jobs(text: str) -> dict[str, dict]:
    """Each job of a workflow by id: its `name`, its matrix and its steps (each a dict of its keys, a block
    `run` read whole). Reads the block layout GitHub workflows here use (two-space indents) and refuses
    anything else, so a job can never go unseen."""
    jobs: dict[str, dict] = {}
    job: dict = {}
    in_jobs, section, key8, step, block, one_line = False, "", "", None, None, False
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
        if block is not None and ind > 8:  # a block `run`: its lines, read whole (the lint reads them)
            if "\\" in body[:-1]:  # round 14, row 2: only a line's last character may be one (a continuation)
                raise WorkflowError(f"{where}: an escape in a run block, read as text, not decoded: {body!r}")
            block["run"] += body + "\n"
            continue
        if one_line and ind > 8:
            raise WorkflowError(f"{where}: a run command that goes on past its line: {body!r}")
        block, one_line = None, False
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
                if m[2] == "run":
                    block, one_line = (step, False) if _run_opens_block(m[3], where) else (None, True)
                    step["run"] = "" if block is not None else m[3]
            elif not m:
                raise WorkflowError(f"{where}: a step this reader does not read: {body!r}")
        elif section == "steps" and ind == 8 and step is not None:
            if not m or m[1]:
                raise WorkflowError(f"{where}: a step key this reader does not read: {body!r}")
            step[m[2]] = m[3]
            if m[2] == "run":
                block, one_line = (step, False) if _run_opens_block(m[3], where) else (None, True)
                step["run"] = "" if block is not None else m[3]
        elif section == "steps" and ind < 8:
            raise WorkflowError(f"{where}: an indent this reader does not read: {body!r}")
    for j in jobs.values():
        for st in j["steps"]:
            if (st.get("run") or "").strip() == "|":
                st["run"] = ""
    return jobs


def workflow_jobs(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """(job id, the name GitHub lists it by, its named `run` steps) for each job of a workflow, matrix jobs
    once per combination; proven against a YAML parser over every revision of ci.yml
    (tests/repo/test_check_report.py)."""
    out = []
    for job_id, j in parse_jobs(text).items():
        named = tuple(_value(s["name"], job_id) for s in j["steps"] if "name" in s and ("run" in s or "uses" in s))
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


def name_problems(text: str, only: frozenset[str] | None = None) -> list[str]:
    """Codex round 12, rows 1, 2 and 5: what the name-keyed lookups assume. Job names (as GitHub lists them)
    are unique; within a job (each in `only`, or every one), step names are unique and every run step is
    named, so a skipped check can never hide behind a green one of the same name or go unlisted."""
    shown = [name for _, name, _ in workflow_jobs(text)]
    out = [f"two jobs share the name {n!r}" for n in sorted({n for n in shown if shown.count(n) > 1})]
    for job_id, j in parse_jobs(text).items():
        if only is not None and job_id not in only:
            continue
        names = [_value(st["name"], job_id) for st in j["steps"] if "name" in st]
        out += [f"two steps of job {job_id!r} share the name {n!r}" for n in sorted({n for n in names if names.count(n) > 1})]
        if any("run" in st and "name" not in st for st in j["steps"]):
            out.append(f"a run step with no name in job {job_id!r}")
        for st in j["steps"]:  # codex's whole-PR read of PR 5, row 3.4: a checking action is named, so counted
            action = _value(st["uses"], job_id).split("@")[0] if "uses" in st and "name" not in st else None
            if action is not None and action not in SETUP_ACTIONS:
                out.append(f"job {job_id!r}: an unnamed `uses:` step that is not a set-up action ({action}): name it, so it counts as a check")
    return out


def required_jobs(text: str) -> dict[str, tuple[str, ...]]:
    """The jobs a green run of this workflow must have run, each with its checking steps. A workflow whose
    names do not key one job or step each is refused: the lookups below would be unsound on it."""
    if bad := name_problems(text, frozenset(parse_jobs(text)) - NOT_REQUIRED):
        raise WorkflowError(f"{'; '.join(bad)}: jobs and steps are checked by name (scripts/lint_workflows.py)")
    need = {name: steps for job_id, name, steps in workflow_jobs(text) if job_id not in NOT_REQUIRED}
    if not need or not all(need.values()):
        raise WorkflowError(f"a required job with no named checking step: {sorted(n for n, s in need.items() if not s)}")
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
    if why := rerun_problem(run, f"full CI run {rid}"):
        out.append(why)
    return out


def attempt(run: dict) -> int | None:
    """The attempt of the run the API returned, or None when it does not say."""
    n = run.get("run_attempt")
    return n if isinstance(n, int) and not isinstance(n, bool) and n >= 1 else None


def rerun_problem(run: dict, where: str) -> str | None:
    """Why a green `run` cannot back a green or "ready" because it needed a re-run; None if it can. As the owner
    decided (codex round 11 row 4, checklist item 26), a green on any attempt but the first never counts,
    whatever the line names: the flake is recorded under the failure protocol, its fix pushed, and the new
    head must be green on attempt 1. A run whose attempt is not recorded fails closed."""
    n = attempt(run)
    if n is None:
        return f"{where}: the API does not say which attempt it is, so it cannot back a green"
    if n > 1:
        return (
            f"{where} was green only on attempt {n}: a re-run never counts (checklist item 26); record the flake, "
            "push the fix, and cite a run of the new head that is green on attempt 1"
        )
    return None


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


def base_problem(repo: str, head: str, base: str | None, token: str, run: dict | None = None) -> str | None:
    """Codex round 13, row 1: a pull-request run runs the merge ref's workflow, which carries whatever the base
    changed since the branch point. When the head contains the tip of its base branch, read now, the merge
    ref's tree is the head's (the base only moves forward), so ci.yml read at the head is the workflow that
    ran. Otherwise the check refuses; an unknown base or tip fails closed."""
    if not base:
        return "the PR's base branch is not known (BASE_REF not set), so the run's workflow cannot be shown to be the head's"
    api = f"https://api.github.com/repos/{repo}"
    tip = (_get(f"{api}/branches/{urllib.parse.quote(base, safe='')}", token).get("commit") or {}).get("sha")
    if not isinstance(tip, str) or not COMMIT.fullmatch(tip):
        return f"the tip of the base branch {base!r} could not be read: rebase or restack onto the base, then cite a new run"
    status = _get(f"{api}/compare/{tip}...{head}", token).get("status")
    if status not in ("ahead", "identical"):
        return (
            f"head {head[:12]} does not contain {tip[:12]}, the tip of its base {base!r} ({status}), so the run's"
            " workflow may not be the head's: rebase or restack onto the base, then cite a new run"
        )
    return merged_base_problem(api, head, base, run or {}, token)


MARGIN = datetime.timedelta(minutes=10)  # a merge ref is made, and checked out, around the run's own times


def _when(text: object) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def merged_base_problem(api: str, head: str, base: str, run: dict, token: str) -> str | None:
    """Codex's whole-PR read of PR 5, row 3.3: the base only moving forward is not a given (a reset to an
    ancestor, a PR moved to another base). The base's value while the run ran is read from its pushes: the
    run is refused when the base moved from ten minutes before the run started to ten minutes after its last
    update, when that value cannot be read, when the head does not contain it, or when the PR's base changed
    since then."""
    start, end = _when(run.get("created_at")), _when(run.get("updated_at"))
    if start is None or end is None:
        return "the run's times could not be read, so the base it merged is not known"
    pushes = _get(f"{api}/activity?ref={urllib.parse.quote('refs/heads/' + base, safe='')}&per_page=100", token)
    then = None
    for push in pushes if isinstance(pushes, list) else []:
        at = _when(push.get("timestamp")) if isinstance(push, dict) else None
        if at is None:
            break
        if at >= start - MARGIN:
            if at <= end + MARGIN:
                return f"the base {base!r} moved while the run ran ({push.get('timestamp')}): cite a run of the head made since"
            continue
        then = push.get("after")
        break
    if not isinstance(then, str) or not COMMIT.fullmatch(then) or set(then) == {"0"}:
        return f"the commit the base {base!r} held when the run ran could not be read from its pushes, so the run backs no ready"
    status = _get(f"{api}/compare/{then}...{head}", token).get("status")
    if status not in ("ahead", "identical"):
        return (
            f"head {head[:12]} does not contain {then[:12]}, the base the run merged ({status}): the run tested"
            " another tree; restack onto the base, then cite a new run"
        )
    numbers = [pr.get("number") for pr in run.get("pull_requests") or [] if isinstance(pr, dict)]
    if not numbers or not all(isinstance(n, int) for n in numbers):
        return "the run names no pull request, so whether its base changed cannot be read"
    for n in numbers:
        events: list = []
        for page in range(1, 31):  # oldest first, so every page is read; past 3000 events it fails closed
            got = _get(f"{api}/issues/{n}/events?per_page=100&page={page}", token)
            events += got if isinstance(got, list) else [None]
            if not isinstance(got, list) or len(got) < 100:
                break
        else:
            events.append(None)
        for ev in events:
            if not isinstance(ev, dict):
                return f"the events of PR {n} could not be read"
            at = _when(ev.get("created_at"))
            if ev.get("event") == "base_ref_changed" and (at is None or at >= start - MARGIN):
                return f"PR {n}'s base changed after the run started: cite a run of the head made since"
    return None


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
        found = problems(body, run, _get(api + "/jobs?per_page=100", token)["jobs"], head, need)
        if bad_base := base_problem(repo, head or "", os.environ.get("BASE_REF"), token, run):
            found.append(bad_base)
    for p in found:
        print(f"report: {p}", file=sys.stderr)
    print("report: ok" if not found else "report: not ready", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
