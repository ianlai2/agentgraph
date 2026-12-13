"""C46: a report may say "Ready to merge: yes" only beside a green full CI run of the PR's head."""

import importlib.util
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_report", ROOT / "scripts" / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

HEAD = "a" * 40
CI = ".github/workflows/ci.yml"
# The runner stack's ci.yml, revision by revision (report-from-base): the workflow these tests were written
# against, kept here so the judging scripts are proven on the main branch before that work sits on top of it.
HISTORY = sorted((ROOT / "tests" / "repo" / "fixtures" / "ci-history").glob("*.yml"))
SAMPLE = HISTORY[-1]
NEED = check_report.required_jobs(SAMPLE.read_text(encoding="utf-8"))  # the jobs the stack's ci.yml has
JOBS = [
    {"name": n, "conclusion": "success", "steps": [{"name": st, "conclusion": "success"} for st in steps]}
    for n, steps in NEED.items()
]


TIP = "b" * 40  # the tip of the PR's base branch, as the fake API below has it


START, END = "2026-12-12T17:30:01Z", "2026-12-12T17:52:00Z"  # the cited run's creation and last update
BEFORE = [{"timestamp": "2026-12-12T16:24:41Z", "activity_type": "push", "before": "c" * 40, "after": TIP}]


def _api(run: dict, jobs: list[dict], status: str = "ahead", tip: object = TIP, activity: list | None = None, events: list | None = None, also: dict | None = None):
    """The GitHub API as the online check reads it: the run, its jobs, the base branch's tip, the base's pushes
    (newest first) and the PR's events, and how the head compares with a base commit (`ahead` or `identical`
    when the head contains it): the tip compares as `status`, any other commit as `also` says."""
    run = {"created_at": START, "updated_at": END, "pull_requests": [{"number": 5, "base": {"ref": "mailbox-invariants"}}], **run}

    def get(url: str, token: str) -> object:
        if url.endswith("/jobs?per_page=100"):
            return {"jobs": jobs}
        if "/branches/" in url:
            assert url.endswith("/branches/mailbox-invariants"), url
            return {"commit": {"sha": tip}}
        if "/activity?" in url:
            assert "ref=refs%2Fheads%2Fmailbox-invariants" in url, url
            return BEFORE if activity is None else activity
        if "/issues/5/events" in url:
            return events or []
        if "/compare/" in url:
            sha = url.split("/compare/")[1].split("...")[0]
            assert url.endswith(f"...{HEAD}"), url
            return {"status": status if sha == tip else (also or {}).get(sha)}
        return run

    return get


def _online(monkeypatch, body: str, base: str | None = "mailbox-invariants") -> None:
    for name, value in (("GITHUB_TOKEN", "t"), ("GITHUB_REPOSITORY", "o/r"), ("HEAD_SHA", HEAD), ("PR_BODY", body)):
        monkeypatch.setenv(name, value)
    if base is None:
        monkeypatch.delenv("BASE_REF", raising=False)
    else:
        monkeypatch.setenv("BASE_REF", base)


def problems(*args, **kwargs):
    """check_report.problems, given the job list of the working tree's ci.yml unless a test gives another."""
    kwargs.setdefault("need", NEED if len(args) > 1 else None)
    return check_report.problems(*args, **kwargs)


def test_ready_without_a_full_run_is_refused():
    # the original mistake: heads verified only by the fast Linux jobs, reported as ready
    assert problems("**Ready to merge: yes**, CI green on Linux.")
    assert problems("Ready to merge: no, because Windows hasn't run.") == []


def test_ready_needs_the_heads_run_green_on_every_full_job():
    body = "Full CI: run 123, all five jobs green.\n\nReady to merge: yes."
    assert problems(body) == []  # offline: the line is there
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert problems(body, run, JOBS, HEAD) == []
    assert problems(body, {**run, "head_sha": "b" * 40}, JOBS, HEAD)  # an older head
    assert problems(body, {**run, "conclusion": "failure"}, JOBS, HEAD)
    no_windows = [j for j in JOBS if j["name"] != "graph (windows-latest)"]
    assert "windows" in " ".join(problems(body, run, no_windows, HEAD))  # a draft's fast run


def test_only_the_verdict_line_counts():
    # C49: the report explaining this rule quoted the phrase and was refused; a "no" verdict is what counts
    body = 'The `report` job fails a report that says "Ready to merge: yes" without a run.\n\n**Ready to merge: no**, because Windows has not run.'
    assert problems(body) == []
    # the last verdict line wins, so an old "yes" left above a new "no" does not pass, nor the reverse
    assert problems("Ready to merge: no\n\n**Ready to merge: yes**")
    assert problems("Ready to merge: yes\n\nReady to merge: no") == []


def test_a_run_must_be_the_one_cited_and_checked_against_a_known_head():
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert problems(body, run, JOBS, None)  # C49: no head to compare against is a refusal, not a pass
    assert problems(body, {**run, "path": ".github/workflows/other.yml"}, JOBS, HEAD)
    two = "Full CI: run 123.\nFull CI: run 456.\n\nReady to merge: yes."
    assert problems(two)  # which run is the evidence must not be ambiguous
    assert problems("See full CI: run 123 later.\n\nReady to merge: yes.")  # mid-sentence is no citation


def test_ci_refuses_a_ready_report_it_cannot_check(monkeypatch, capsys):
    # C49's class again: without a token, repo or head, main() fell back to the offline check and passed
    for name in ("GITHUB_TOKEN", "GITHUB_REPOSITORY", "HEAD_SHA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PR_BODY", "Full CI: run 123, green.\n\nReady to merge: yes.")
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert "cannot check" in capsys.readouterr().err
    monkeypatch.setenv("PR_BODY", "Ready to merge: no, because Windows has not run.")
    assert check_report.main(["check_report.py", "--online"]) == 0


def test_a_green_that_needed_a_re_run_never_backs_ready(monkeypatch, capsys):
    """Checklist item 26, as the owner decided after codex round 11 row 4: a run green only on a re-run never
    backs "Ready to merge", whatever its line names (an attempt, a flake, a Corrections id); the fix is pushed
    and the new head must be green on attempt 1. A run whose attempt is not recorded is refused too. The check
    prints the attempt of the run it cites, and says what to do."""
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 2}
    bare = "Full CI: run 123, all jobs green.\n\nReady to merge: yes."
    named = "Full CI: run 123, attempt 2, green after the flake C85 was re-run.\n\nReady to merge: yes."
    for body in (bare, named):
        for n in (2, 3):
            why = " ".join(problems(body, {**run, "run_attempt": n}, JOBS, HEAD))
            assert f"attempt {n}" in why and "push the fix" in why and "attempt 1" in why, why
    assert problems(bare, {**run, "run_attempt": 1}, JOBS, HEAD) == []
    unknown = {k: v for k, v in run.items() if k != "run_attempt"}
    assert problems(bare, unknown, JOBS, HEAD)  # fails closed
    assert problems(bare, {**run, "run_attempt": True}, JOBS, HEAD)  # not a number of attempts
    _online(monkeypatch, named)
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS))
    seen = []
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: seen.append((sha, path)) or NEED)
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert seen == [(run["head_sha"], run["path"])]  # the job list is read at the run's own commit
    assert "full CI run 123: attempt 2" in capsys.readouterr().err
    monkeypatch.setattr(check_report, "_get", _api({**run, "run_attempt": 1}, JOBS))
    assert check_report.main(["check_report.py", "--online"]) == 0

def test_ci_checks_reports_online():
    ci = (ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8")
    assert "run: python3 scripts/check_report.py --online" in ci


def test_a_job_that_ran_no_step_is_never_green():
    """C59: on an edit of the PR text every job but the report was skipped, and showed green on the PR in
    place of a red Windows leg. A job counts only with a step that ran and succeeded."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    for steps in ([], None, [{"conclusion": "skipped"}]):
        jobs = [{**j, "steps": steps} if j["name"] == "graph (windows-latest)" else j for j in JOBS]
        assert "windows" in " ".join(problems(body, run, jobs, HEAD)), steps


def test_a_cancelled_or_timed_out_job_is_never_green():
    """C54: the Windows job hit its time limit and the run ended "cancelled". Only "success" counts."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    for bad in ("cancelled", "timed_out", "skipped", "neutral", None):
        jobs = [{**j, "conclusion": bad} if j["name"] == "graph (windows-latest)" else j for j in JOBS]
        assert "windows" in " ".join(problems(body, run, jobs, HEAD)), bad
    assert problems(body, {**run, "conclusion": "cancelled"}, JOBS, HEAD)


def test_a_job_counts_as_run_only_if_its_checking_steps_ran():
    """Checklist item 31: a job is run only when every step that checks something ran and succeeded. A job
    whose set-up steps ran and whose checks were skipped (a step-level condition) is "not run"."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert problems(body, run, JOBS, HEAD) == []
    assert all(NEED.values()), "a job with no checking step"
    for name, need in NEED.items():
        for step in need:
            for bad in ("skipped", "cancelled", None):
                jobs = [
                    {**j, "steps": [{"name": "Set up job", "conclusion": "success"},
                                    *({**s, "conclusion": bad} if s["name"] == step else s for s in j["steps"])]}
                    if j["name"] == name else j
                    for j in JOBS
                ]  # fmt: skip
                assert name in " ".join(problems(body, run, jobs, HEAD)), (name, step, bad)


def _yaml_jobs(text: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """What GitHub lists for a workflow, from a YAML parser: each job (matrix jobs once per combination, by
    their `name` with matrix values put in, else `id (values)`) and its named `run` steps."""
    import itertools

    import yaml

    out = []
    for job_id, job in yaml.safe_load(text)["jobs"].items():
        named = tuple(st["name"] for st in job.get("steps") or [] if ("run" in st or "uses" in st) and "name" in st)
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        for vals in itertools.product(*matrix.values()):
            combo = dict(zip(matrix, vals, strict=True))
            name = job.get("name")
            for k, v in combo.items():
                name = name and name.replace("${{ matrix." + k + " }}", v)
            out.append((job_id, name or (f"{job_id} ({', '.join(combo.values())})" if combo else job_id), named))
    return out


USES_WF = """on: pull_request
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: tests
        run: echo ok
STEP
"""


def test_a_uses_step_that_may_check_something_is_named_and_counts_as_a_check():
    """Codex's whole-PR read of PR 5, row 3.4: only named `run` steps were checking steps, so a checking
    action (`uses:`) skipped by a condition left its job green. A named `uses:` step is a checking step like a
    run step; an unnamed one must be a set-up action (checkout, set-up, cache, upload), or the workflow is
    refused, by the report check and by the workflow lint."""
    named = USES_WF.replace("STEP", "      - name: scan\n        uses: github/codeql-action/analyze@v3")
    assert check_report.required_jobs(named) == {"scan": ("tests", "scan")}
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    for bad in ("skipped", "success"):
        jobs = [{"name": "scan", "conclusion": "success", "steps": [{"name": "tests", "conclusion": "success"}, {"name": "scan", "conclusion": bad}]}]
        found = problems("Full CI: run 123, green.\n\nReady to merge: yes.", run, jobs, HEAD, need=check_report.required_jobs(named))
        assert bool(found) == (bad == "skipped"), (bad, found)
    unnamed = USES_WF.replace("STEP", "      - uses: github/codeql-action/analyze@v3")
    with pytest.raises(check_report.WorkflowError, match="set-up action"):
        check_report.required_jobs(unnamed)
    assert any("set-up action" in p for p in check_report.name_problems(unnamed))
    for setup in ("actions/checkout@v4", "astral-sh/setup-uv@v6", "actions/setup-node@v4", "actions/cache@v4", "actions/upload-artifact@v4"):
        assert not check_report.name_problems(USES_WF.replace("STEP", f"      - uses: {setup}")), setup


def test_the_workflow_reader_reads_every_revision_of_ci_yml_as_a_yaml_parser_does():
    """Codex round 11, row 1: the required jobs are read from ci.yml at the run's commit, by a reader of the
    standard library (the report workflow has no YAML parser). It is proven exhaustively, not by example:
    on every revision of ci.yml in the history it gives what a YAML parser gives, the jobs, their names and
    their checking steps, before and after the slow shard was added."""
    git = ["git", "-C", str(ROOT)]
    shas = subprocess.run([*git, "log", "--full-history", "--format=%H", "--", CI], capture_output=True, text=True)
    blobs = {subprocess.run([*git, "rev-parse", f"{c}:{CI}"], capture_output=True, text=True).stdout.strip() for c in shas.stdout.split()}
    blobs.discard("")
    texts = {b: subprocess.run([*git, "cat-file", "blob", b], capture_output=True, text=True, check=True).stdout for b in blobs}
    texts |= {str(f): f.read_text(encoding="utf-8") for f in HISTORY}
    assert len(texts) >= 12, "the history is too shallow for this check to mean anything"
    names, refused = [], []
    for blob, text in sorted(texts.items()):
        try:
            got = check_report.workflow_jobs(text)
        except check_report.WorkflowError:  # only a matrix computed at run time, which no reader can name
            assert "fromJSON" in text, blob
            refused.append(blob)
            continue
        assert got == _yaml_jobs(text), blob
        names.append({n for _, n, _ in got})
    assert len(names) >= 10 and len(refused) <= 4, (len(names), refused)
    slow = "graph (windows-latest, slow tests)"
    assert any(slow in n for n in names) and any(slow not in n for n in names)
    assert check_report.workflow_jobs((ROOT / CI).read_text(encoding="utf-8")) == _yaml_jobs(
        (ROOT / CI).read_text(encoding="utf-8")
    )


@pytest.mark.parametrize(
    "bad",
    [
        "jobs:\n  a: &x\n    runs-on: x\n",
        "jobs:\n  a:\n    <<: *x\n",
        "jobs:\n  a:\n    strategy:\n      matrix:\n        include:\n          - os: x\n",
        "jobs:\n  a:\n    strategy:\n      matrix: ${{ fromJSON(x) }}\n",
        "jobs:\n  a:\n    strategy:\n      matrix:\n        os: ${{ fromJSON(x) }}\n",
        "jobs:\n  a:\n    name: { x: 1 }\n",
        "jobs:\n  a:\n    name: b ${{ github.ref }}\n",
        "jobs:\n  a:\n    name: b ${{ matrix.os }}\n",
        "jobs:\n  a:\n    steps:\n    - name: x\n      run: y\n",
        "jobs:\n  a:\n    steps:\n      - name: 'x' y\n        run: z\n",
        "jobs:\n\ta:\n",
        "jobs:\n  a: {}\n",
        "jobs: {a: {}}\n",
    ],
)
def test_the_workflow_reader_refuses_what_it_cannot_read_exactly(bad):
    """A layout the reader does not know is refused, so no job is ever missed: an anchor, an alias, a merge
    key, a matrix it cannot expand, a flow mapping, an expression it cannot put in, a step list it cannot
    place, a tab, or a jobs block that is not in block form."""
    if bad == "jobs: {a: {}}\n":  # no job at all is not a workflow anything can be required of
        with pytest.raises(check_report.WorkflowError):
            check_report.required_jobs(bad)
        return
    with pytest.raises(check_report.WorkflowError):
        check_report.workflow_jobs(bad)


def _commit(repo: Path, text: str) -> str:
    (repo / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    (repo / CI).write_text(text, encoding="utf-8")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_the_required_jobs_are_ci_ymls_at_the_runs_commit(tmp_path):
    """Codex round 11, row 1: the required set was a list kept in this script, with a job added later
    excused from any run that did not list it, so a run without the slow shard backed "ready". The set is
    now every job (but `changes`) of ci.yml as it was at the run's commit, read from git, never from the
    working tree; a commit id that is not a full one, or a file git cannot give, fails closed."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    job = "  {0}:\n    runs-on: x\n    steps:\n      - name: {0} checks\n        run: true\n"
    head = "jobs:\n  changes:\n    runs-on: x\n    steps:\n      - run: true\n" + job.format("a")
    before = _commit(tmp_path, head)
    after = _commit(tmp_path, head + job.format("slow"))
    (tmp_path / CI).write_text(head, encoding="utf-8")  # the working tree has dropped it again
    assert check_report.jobs_at(before, repo=str(tmp_path), minimum={}) == {"a": ("a checks",)}
    assert check_report.jobs_at(after, repo=str(tmp_path), minimum={}) == {"a": ("a checks",), "slow": ("slow checks",)}
    unchecked = "jobs:\n  changes:\n    steps:\n      - run: x\n  a:\n    steps:\n      - uses: actions/checkout@v4\n" + job.format("b")
    with pytest.raises(check_report.WorkflowError, match="no named checking step"):  # nothing shows it checked
        check_report.required_jobs(unchecked)
    for bad in (after[:12], after.upper(), "f" * 40, None):
        with pytest.raises(check_report.WorkflowError):
            check_report.jobs_at(bad, repo=str(tmp_path))
    with pytest.raises(check_report.WorkflowError):
        check_report.jobs_at(after, path=".github/workflows/other.yml", repo=str(tmp_path))
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    a = [{"name": "a", "conclusion": "success", "steps": [{"name": "a checks", "conclusion": "success"}]}]
    need = check_report.jobs_at(after, repo=str(tmp_path), minimum={})
    assert "slow" in " ".join(problems(body, run, a, HEAD, need=need))  # the shard left out
    assert problems(body, run, a, HEAD, need=check_report.jobs_at(before, repo=str(tmp_path), minimum={})) == []
    assert "could not be read" in " ".join(problems(body, run, a, HEAD, need=None))

CI_TEXT = SAMPLE.read_text(encoding="utf-8")


def _swap(text: str, old: str, new: str) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new, 1)


def _listed(text: str, skip: tuple[str, int | None]) -> list[dict]:
    """The job list GitHub would give a run of `text` (from a YAML parser, not the reader under test), every
    job and named step green but one: the `skip` job (its first by that name), or that job's step at index."""
    jobs, done = [], False
    for _, shown, named in _yaml_jobs(text):
        steps = [{"name": st, "conclusion": "success"} for st in named]
        job = {"name": shown, "conclusion": "success", "steps": steps}
        if shown == skip[0] and not done:
            done = True
            if skip[1] is None:
                job = {"name": shown, "conclusion": "skipped", "steps": []}
            else:
                steps.insert(skip[1], {"name": steps[skip[1]]["name"], "conclusion": "skipped"})
        jobs.append(job)
    return jobs


# Codex round 12, rows 1, 2 and 5: the checker keys jobs by the name GitHub lists and steps by their names,
# and leaves unnamed steps out. Each ci.yml below breaks one of those assumptions, with a run of it in which
# a check was skipped while every name the checker looks for still shows green.
_UNNAMED = _swap(CI_TEXT, "      - name: checks in the copy\n        run: |\n", "      - run: |\n")
UNSOUND = {
    "two jobs share the name": (_swap(CI_TEXT, "  docker:\n", "  docker:\n    name: vendored\n"), ("vendored", None)),
    "two steps of job 'vendored' share the name": (
        _swap(CI_TEXT, "      - name: checks in the copy\n", "      - name: copy graph/ alone\n"),
        ("vendored", 0),
    ),
    "a run step with no name": (_UNNAMED, ("vendored", None)),
}


def _unnamed_run(jobs: list[dict]) -> list[dict]:
    """The unnamed step's run: GitHub lists it as `Run ...`, skipped, beside the named step that passed."""
    for job in jobs:
        if job["name"] == "vendored":
            job.update(conclusion="success", steps=[{"name": "copy graph/ alone", "conclusion": "success"},
                                                    {"name": "Run cd ../graph-copy", "conclusion": "skipped"}])  # fmt: skip
    return jobs


@pytest.mark.parametrize("rule", sorted(UNSOUND))
def test_a_workflow_whose_names_do_not_key_one_job_or_step_backs_no_ready(rule, monkeypatch, capsys):
    """Codex round 12, rows 1, 2 and 5: the name-keyed lookups are sound only if job names are unique, step
    names are unique within a job and every run step is named. The reader refuses a ci.yml that breaks any of
    them at the run's own commit, so the old checker's pass on these runs (one check skipped) is a refusal."""
    text, skip = UNSOUND[rule]
    listed = _listed(text, skip)
    if rule == "a run step with no name":
        listed = _unnamed_run(listed)
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    _online(monkeypatch, "Full CI: run 123, all jobs green.\n\nReady to merge: yes.")
    monkeypatch.setattr(check_report, "_get", _api(run, listed))
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: check_report.required_jobs(text))
    assert check_report.main(["check_report.py", "--online"]) == 1, rule
    assert rule in capsys.readouterr().err


def test_a_head_that_does_not_contain_its_bases_tip_backs_no_ready(monkeypatch, capsys):
    """Codex round 13, row 1: a pull-request run runs the merge ref's workflow, which carries whatever the base
    changed since the branch point. When the head contains the tip of its base branch (read at check time),
    the merge ref's tree is the head's, so ci.yml read at the head is the workflow that ran; otherwise the
    check refuses, and says to restack and cite a new run. An unknown base or tip fails closed."""
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    _online(monkeypatch, "Full CI: run 123, all jobs green.\n\nReady to merge: yes.")
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: NEED)
    for status in ("ahead", "identical"):
        monkeypatch.setattr(check_report, "_get", _api(run, JOBS, status))
        assert check_report.main(["check_report.py", "--online"]) == 0, status
    for status in ("behind", "diverged", None):
        monkeypatch.setattr(check_report, "_get", _api(run, JOBS, status))
        assert check_report.main(["check_report.py", "--online"]) == 1, status
        assert "rebase or restack onto the base, then cite a new run" in capsys.readouterr().err
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS, "ahead", tip="b" * 12))
    assert check_report.main(["check_report.py", "--online"]) == 1  # a tip that is no commit id
    _online(monkeypatch, "Full CI: run 123, all jobs green.\n\nReady to merge: yes.", base=None)
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS))
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert "BASE_REF" in capsys.readouterr().err
    report = (ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8")
    assert "BASE_REF: ${{ github.event.pull_request.base.ref }}" in report


def test_a_run_whose_base_moved_or_was_reset_backs_no_ready(monkeypatch, capsys):
    """Codex's whole-PR read of PR 5, row 3.3: the head containing its base's tip, read at check time, shows
    the run's merge tree was the head's only while the base moves forward. A base reset to an ancestor after
    the run (or a PR moved to another base) leaves a run that merged a commit the head lacks. The check reads
    the base's value when the run ran from the base's pushes, and refuses when that commit is not in the head,
    when the base moved while the run ran, when its value then cannot be read, or when the PR's base changed."""
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    _online(monkeypatch, "Full CI: run 123, all jobs green.\n\nReady to merge: yes.")
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: NEED)
    gone = "d" * 40  # on the base when the run ran, then reset away; the head never had it
    reset = [
        {"timestamp": "2026-12-12T18:40:00Z", "activity_type": "force_push", "before": gone, "after": TIP},
        {"timestamp": "2026-12-12T17:10:00Z", "activity_type": "push", "before": TIP, "after": gone},
        *BEFORE,
    ]
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS, activity=reset, also={gone: "diverged"}))
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert "the base the run merged" in capsys.readouterr().err
    during = [{"timestamp": "2026-12-12T17:40:00Z", "activity_type": "push", "before": TIP, "after": "e" * 40}, *BEFORE]
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS, activity=during, also={"e" * 40: "ahead"}))
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert "moved while the run ran" in capsys.readouterr().err
    for unreadable in ([], [{**BEFORE[0], "after": "0" * 40, "activity_type": "branch_deletion"}], [{"timestamp": "x"}]):
        monkeypatch.setattr(check_report, "_get", _api(run, JOBS, activity=unreadable))
        assert check_report.main(["check_report.py", "--online"]) == 1, unreadable
        assert "could not be read" in capsys.readouterr().err
    moved = [{"event": "base_ref_changed", "created_at": "2026-12-12T18:00:00Z"}]
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS, events=moved))
    assert check_report.main(["check_report.py", "--online"]) == 1
    assert "base changed" in capsys.readouterr().err
    monkeypatch.setattr(check_report, "_get", _api({**run, "pull_requests": []}, JOBS))
    assert check_report.main(["check_report.py", "--online"]) == 1
    monkeypatch.setattr(check_report, "_get", _api(run, JOBS))  # the base stood still at a commit the head has
    assert check_report.main(["check_report.py", "--online"]) == 0
    report = yaml.safe_load((ROOT / ".github" / "workflows" / "report.yml").read_text(encoding="utf-8"))
    assert report["jobs"]["report"]["permissions"].get("pull-requests") == "read"  # the PR's events are read


@pytest.mark.parametrize(
    "header", ["| # a comment", "|-", "|+", ">", ">-", "|2", "", "  |  #"]
)
def test_a_run_header_the_reader_does_not_know_exactly_is_refused(header):
    """Codex round 13, rows 2 and 3: a `run` value the reader does not recognise exactly is refused, never
    skipped: only `|` opens a block it reads whole; any other block style, or `|` with a comment, fails."""
    text = _swap(CI_TEXT, "        run: graph/scripts/docker_smoke.sh\n", f"        run: {header}\n          true\n")
    with pytest.raises(check_report.WorkflowError, match="run header"):
        check_report.parse_jobs(text)


def test_a_plain_run_command_that_goes_on_past_its_line_is_refused():
    """Codex round 13, rows 2 and 3: a plain `run` is one line; a continuation the reader would skip fails."""
    text = _swap(CI_TEXT, "        run: graph/scripts/docker_smoke.sh\n", "        run: echo\n          GRAPH_SHARD=fast\n")
    with pytest.raises(check_report.WorkflowError, match="goes on past its line"):
        check_report.parse_jobs(text)


@pytest.mark.parametrize(
    "run",
    [
        "run: \"GRAPH_\\x53HARD=fast graph/scripts/check.sh\"\n",
        "run: 'GRAPH_SHARD=fast graph/scripts/check.sh'\n",
        "run: GRAPH_\\SHARD=fast graph/scripts/check.sh\n",
        "run: |\n          GRAPH_\\SHARD=fast graph/scripts/check.sh\n",
    ],
)
def test_a_quoted_or_escaped_run_value_is_refused(run):
    """Codex round 14, row 2: the checks read a `run` value's text, not its decoded value, so a quoted scalar
    (whose escapes YAML decodes) or an escape (which the shell decodes) could spell a name the text check
    misses; either is refused. A backslash that ends a block line is a continuation, read joined by the lint."""
    text = _swap(CI_TEXT, "        run: graph/scripts/docker_smoke.sh\n", f"        {run}")
    with pytest.raises(check_report.WorkflowError, match="quoted|escape"):
        check_report.parse_jobs(text)


def test_a_report_with_no_verdict_line_is_refused():
    """Review row E: a body with no "Ready to merge:" line at all passed, so a report could drop its verdict."""
    assert problems("Full CI: run 123, all green.")
    assert problems("") and problems("ready to merge soon")
    assert problems("Ready to merge: no, Windows has not run.") == []


_JOB = "jobs:\n  a:\n    runs-on: x\n"
_UNREAD = {
    "a step list at indent 8": _JOB + "    steps:\n        - name: s\n          run: echo\n",
    "a flow step at indent 8": _JOB + "    steps:\n        - {name: security, run: x, if: false}\n",
    "a deeper line under a key with a value": _JOB
    + "    steps:\n      - name: ok\n        run: echo\n        if: always()\n          extra: x\n",
    "a step list in flow form": _JOB + "    steps: [{name: s, run: x}]\n",
    "a job id twice": _JOB + "    steps:\n      - name: s\n        run: echo\n  a:\n    runs-on: y\n",
    "a job key twice": _JOB + "    steps:\n      - name: s\n        run: echo\n    steps:\n      - name: t\n        run: echo\n",
}


@pytest.mark.parametrize("case", sorted(_UNREAD))
def test_anything_under_steps_the_reader_does_not_understand_is_an_error(case):
    """The other vendor's whole read of PR 11, row 2: a line under `steps` that matched no layout the reader
    knows was passed over, so a skipped check written that way dropped out of the required set. Every such
    line is now an error; the control, a checkout with a `with:` block beside a named step, reads both."""
    good = _JOB + "    steps:\n      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n      - name: s\n        run: echo\n"
    assert [len(j["steps"]) for j in check_report.parse_jobs(good).values()] == [2]
    with pytest.raises(check_report.WorkflowError):
        check_report.parse_jobs(_UNREAD[case])


_CI_NOW = (ROOT / CI).read_text(encoding="utf-8")
_WEAKER = {
    "one echo step in place of the CI": "name: ci\non:\n  pull_request:\njobs:\n  judges:\n    runs-on: ubuntu-latest\n"
    "    steps:\n      - name: the judging scripts, the report workflow's guard and the workflow lint\n        run: echo ok\n",
    "a job dropped": _CI_NOW[: _CI_NOW.index("\n  openspec:\n") + 1],
    "a step's command changed": _CI_NOW.replace("pytest -q -p no:cacheprovider tests/repo", "true", 1),
    "a step added before the check": _CI_NOW.replace(
        "      - name: validate changes and specs\n", "      - run: rm -rf openspec\n        name: tidy\n"
        "      - name: validate changes and specs\n", 1),
    "another runner": _CI_NOW.replace("    runs-on: ubuntu-latest\n", "    runs-on: self-hosted\n", 1),
    "an env for the workflow": _CI_NOW.replace("jobs:\n", "env:\n  BASH_ENV: scripts/check_report.py\njobs:\n", 1),
    "defaults for the workflow": _CI_NOW.replace("jobs:\n", "defaults:\n  run:\n    shell: sh\njobs:\n", 1),
    "an env for a job": _CI_NOW.replace("    timeout-minutes: 10\n", "    timeout-minutes: 10\n    env:\n      BASH_ENV: x\n", 1),
    "a job that may fail": _CI_NOW.replace("    timeout-minutes: 10\n", "    timeout-minutes: 10\n    continue-on-error: true\n", 1),
    "a step that may fail": _CI_NOW.replace(
        "        run: npx", "        continue-on-error: true\n        run: npx", 1),
    "a step with its own shell": _CI_NOW.replace("        run: npx", "        shell: sh\n        run: npx", 1),
}


@pytest.mark.parametrize("case", sorted(_WEAKER))
def test_a_head_ci_without_the_judges_minimum_backs_no_ready(case):
    """The other vendor's whole read of PR 11, row 1: the jobs a green run needed came only from the head's own
    ci.yml, so a head that made its CI one `echo ok` step could stand behind "ready". The judge, which runs from
    the default branch, now holds the least CI it accepts (MINIMUM): each of its jobs with exactly its steps,
    on its runner, and nothing at the workflow, job or step level that changes how a step runs. The control:
    this branch's own ci.yml meets it."""
    assert check_report.minimum_problems(_CI_NOW) == []
    assert _WEAKER[case] != _CI_NOW, "the case changed nothing"
    assert check_report.minimum_problems(_WEAKER[case])


def test_the_minimum_is_this_branchs_whole_ci_and_the_job_list_holds_it(tmp_path):
    """The minimum for this change is stated and tested: it is every job of this branch's ci.yml, step for
    step (here, `judges` and `openspec`, both on Linux: this branch has no Windows leg, which the runner work
    adds with its own jobs and raises the minimum to). The job list a run is checked against refuses a ci.yml
    below it, so neither the report nor a claim can be backed by such a run."""
    jobs = {j: {k: v for k, v in d.items() if k != "keys"} for j, d in check_report.parse_jobs(_CI_NOW).items()}
    assert set(jobs) == set(check_report.MINIMUM), "the minimum names every job of this branch's CI"
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    good = _commit(tmp_path, _CI_NOW)
    assert set(check_report.jobs_at(good, repo=str(tmp_path))) == {"judges", "openspec"}
    weak = _commit(tmp_path, _WEAKER["one echo step in place of the CI"])
    with pytest.raises(check_report.WorkflowError, match="minimum"):
        check_report.jobs_at(weak, repo=str(tmp_path))


def test_a_verdict_hidden_in_a_comment_does_not_count():
    """Row 7's class, swept into the report check: a verdict inside an HTML comment is not the one a reader
    sees, so it neither counts nor overrides the visible one."""
    assert check_report.ready("Ready to merge: yes\n<!--\nReady to merge: no\n-->\n")
    assert not check_report.ready("Ready to merge: no\n<!-- Ready to merge: yes -->\n")
    assert check_report.problems("<!-- Ready to merge: no -->\n") != []
    assert check_report.problems("<!-- Ready to merge: no\n") != []
