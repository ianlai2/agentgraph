"""C46: a report may say "Ready to merge: yes" only beside a green full CI run of the PR's head."""

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
import yaml
from inventory import discovered

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_report", ROOT / "scripts" / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

HEAD = "a" * 40
CI = ".github/workflows/ci.yml"
# The runner stack's ci.yml, revision by revision (report-from-base): the workflow these tests were written
# against, kept here so the judging scripts are proven on the main branch before that work sits on top of it.
HISTORY = sorted(discovered((ROOT / "tests" / "repo" / "fixtures" / "ci-history").glob("*.yml"), "the ci.yml history"))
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


def _online(monkeypatch, body: str, base: str | None = "mailbox-invariants", gates: bool = False) -> None:
    """CI's environment for main. These tests are about the run; the gates of a ready verdict (what the PR
    changes that judges it, the test gate's isolation) are tested on their own below, unless `gates`."""
    if not gates:
        monkeypatch.setattr(check_report, "gate_problems", lambda body, judging, root=None, head=None: [])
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
    # two verdict lines are refused, whichever comes last (the adversarial self-read: a "no" folded away under a
    # shown "yes" made the body a "no", so nothing was checked while a reader saw "yes")
    for two in (
        "Ready to merge: no\n\n**Ready to merge: yes**",
        "Ready to merge: yes\n\nReady to merge: no",
        "**Ready to merge: yes**\n<details><summary>older draft</summary>\nReady to merge: no\n</details>",
        "Ready to merge: no\n```\n> Ready to merge: yes\n```",
        "Ready to merge: no\n\n<b>Ready to merge</b>: yes",
    ):
        assert any("lines a reader takes for a verdict" in p for p in problems(two)), two
        assert not check_report.ready(two)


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


def _blob_id(data: bytes) -> str:
    """The id git gives these bytes as a file."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def test_the_workflow_reader_reads_every_revision_of_ci_yml_as_a_yaml_parser_does():
    """Codex round 11, row 1: the required jobs are read from ci.yml at the run's commit, by a reader of the
    standard library (the report workflow has no YAML parser). It is proven exhaustively, not by example:
    on every revision of ci.yml in the history it gives what a YAML parser gives, the jobs, their names and
    their checking steps, before and after the slow shard was added."""
    git = ["git", "-C", str(ROOT)]
    log = [*git, "log", "--full-history", "--format=%H", "--", CI]
    shas = discovered(subprocess.run(log, capture_output=True, text=True, encoding="utf-8").stdout.split(), "the revisions of ci.yml")
    blobs = {subprocess.run([*git, "rev-parse", f"{c}:{CI}"], capture_output=True, text=True, encoding="utf-8").stdout.strip() for c in shas}
    blobs.discard("")
    texts = {b: subprocess.run([*git, "cat-file", "blob", b], capture_output=True, text=True, encoding="utf-8", check=True).stdout for b in blobs}
    # a fixture is keyed by its blob id, so a revision that is both a fixture and in this branch's own history
    # (the runner stack, where the fixtures came from) is read once
    texts |= {_blob_id(f.read_bytes()): f.read_text(encoding="utf-8") for f in HISTORY}
    assert len(texts) >= 12, "the history is too shallow for this check to mean anything"
    names, refused = [], []
    for blob, text in sorted(texts.items()):
        assert check_report.read_workflow(text) == _yaml_reading(text), blob  # the grammar, whole (class A)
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
    (repo / CI).write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8").stdout.strip()


def test_the_required_jobs_are_ci_ymls_at_the_runs_commit(tmp_path):
    """Codex round 11, row 1: the required set was a list kept in this script, with a job added later
    excused from any run that did not list it, so a run without the slow shard backed "ready". The set is
    now every job of ci.yml as it was at the run's commit, read from git, never from the
    working tree; a commit id that is not a full one, or a file git cannot give, fails closed."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    job = "  {0}:\n    runs-on: x\n    steps:\n      - name: {0} checks\n        run: true\n"
    head = "jobs:\n  changes:\n    runs-on: x\n    steps:\n      - name: decide\n        run: true\n" + job.format("a")
    before = _commit(tmp_path, head)
    after = _commit(tmp_path, head + job.format("slow"))
    (tmp_path / CI).write_text(head, encoding="utf-8", newline="\n")  # the working tree has dropped it again
    assert check_report.jobs_at(before, repo=str(tmp_path), minimum={}) == {"changes": ("decide",), "a": ("a checks",)}
    assert check_report.jobs_at(after, repo=str(tmp_path), minimum={}) == {
        "changes": ("decide",), "a": ("a checks",), "slow": ("slow checks",)
    }
    unchecked = "jobs:\n  changes:\n    steps:\n      - name: decide\n        run: x\n  a:\n    steps:\n      - uses: actions/checkout@v4\n" + job.format("b")
    with pytest.raises(check_report.WorkflowError, match="no named checking step"):  # nothing shows it checked
        check_report.required_jobs(unchecked)
    for bad in (after[:12], after.upper(), "f" * 40, None):
        with pytest.raises(check_report.WorkflowError):
            check_report.jobs_at(bad, repo=str(tmp_path))
    with pytest.raises(check_report.WorkflowError):
        check_report.jobs_at(after, path=".github/workflows/other.yml", repo=str(tmp_path))
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    a = [{"name": "changes", "conclusion": "success", "steps": [{"name": "decide", "conclusion": "success"}]},
         {"name": "a", "conclusion": "success", "steps": [{"name": "a checks", "conclusion": "success"}]}]
    need = check_report.jobs_at(after, repo=str(tmp_path), minimum={})
    assert "slow" in " ".join(problems(body, run, a, HEAD, need=need))  # the shard left out
    assert problems(body, run, a, HEAD, need=check_report.jobs_at(before, repo=str(tmp_path), minimum={})) == []
    assert "could not be read" in " ".join(problems(body, run, a, HEAD, need=None))


def test_a_job_named_changes_is_required_unless_it_is_a_known_earlier_one():
    """The other vendor's second read of PR 11, row 5: a job was exempt from the required set by its name alone,
    so a check job named `changes` with `if: false` was skipped and its checks never counted. A `changes` job is
    now required like every job, unless its whole content is one of the known `changes` jobs of earlier
    revisions of ci.yml (the control: the fixture's, exempt; the same with `if: false`, required, and refused
    for its unnamed run step). The run without it backs no ready."""
    old = HISTORY[5].read_text(encoding="utf-8")  # 06.yml: an earlier `changes` job, whose run step has no name
    assert "changes" not in check_report.required_jobs(old)
    hidden = old.replace("  changes:\n", "  changes:\n    if: false\n", 1)
    assert hidden != old
    with pytest.raises(check_report.WorkflowError, match="no name in job 'changes'"):
        check_report.required_jobs(hidden)
    check = (
        "jobs:\n  changes:\n    if: false\n    runs-on: x\n    steps:\n      - name: the security check\n"
        "        run: echo check\n  b:\n    runs-on: x\n    steps:\n      - name: b checks\n        run: echo\n"
    )
    need = check_report.required_jobs(check)
    assert need == {"changes": ("the security check",), "b": ("b checks",)}
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    jobs = [{"name": "changes", "conclusion": "skipped", "steps": []},
            {"name": "b", "conclusion": "success", "steps": [{"name": "b checks", "conclusion": "success"}]}]
    assert "changes" in " ".join(problems(body, run, jobs, HEAD, need=need))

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
    skipped: only `|` opens a block it reads whole; any other block style, or `|` with a comment, fails (since the
    second read of PR 11, the workflow grammar refuses most of them first: a block header or trailing space)."""
    text = _swap(CI_TEXT, "        run: graph/scripts/docker_smoke.sh\n", f"        run: {header}\n          true\n")
    with pytest.raises(check_report.WorkflowError, match="run header|block header|trailing space"):
        check_report.parse_jobs(text)


def test_a_plain_run_command_that_goes_on_past_its_line_is_refused():
    """Codex round 13, rows 2 and 3: a plain `run` is one line; a continuation the reader would skip fails."""
    text = _swap(CI_TEXT, "        run: graph/scripts/docker_smoke.sh\n", "        run: echo\n          GRAPH_SHARD=fast\n")
    with pytest.raises(check_report.WorkflowError, match="goes on past its line|more than its mapping"):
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
    # since the second read, the workflow grammar refuses each of these first; the line reader under it still
    # refuses each on its own, so neither layer is the other's only guard
    with pytest.raises(check_report.WorkflowError):
        check_report.read_workflow(_UNREAD[case])
    with pytest.raises(check_report.WorkflowError):
        check_report._read_jobs(_UNREAD[case])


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
    # the other vendor's second read of PR 11: row 2, a quoted top-level key the key regex never saw
    "a quoted env key for the workflow": _CI_NOW.replace("jobs:\n", '"env":\n  BASH_ENV: scripts/bypass.sh\njobs:\n', 1),
    # row 4: the Windows leg is required, on Windows, in bash
    "the Windows judges dropped": _CI_NOW[: _CI_NOW.index("  judges-windows:\n")] + _CI_NOW[_CI_NOW.index("  canonical:\n"):],
    "the Windows judges on Linux": _CI_NOW.replace("    runs-on: windows-latest\n", "    runs-on: ubuntu-latest\n", 1),
    "the Windows judges' shell changed": _CI_NOW.replace("        shell: bash\n", "        shell: pwsh\n", 1),
    # item 26: the live comparison of the checklist copy is required too
    "the live check dropped": _CI_NOW[: _CI_NOW.index("  canonical:\n")] + _CI_NOW[_CI_NOW.index("  openspec:\n"):],
    "a nested step value changed": _CI_NOW.replace("          fetch-depth: 0  #", "          fetch-depth: 1  #", 1),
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
    """The minimum for this change is stated and tested: it is every job of this branch's ci.yml, whole, as the
    workflow grammar reads it (here the judges on Linux and on Windows, the live check of the checklist copy,
    and OpenSpec). The job list a run is checked against refuses a ci.yml below it, so neither the report nor a
    claim can be backed by such a run."""
    jobs = check_report.read_workflow(_CI_NOW)["jobs"]
    # with the runner stack merged in, the minimum is report-from-base's whole CI, each job exactly, beside the
    # stack's own jobs (raising the minimum to them counts once it is on the default branch)
    assert {k: jobs[k] for k in check_report.MINIMUM if k in jobs} == check_report.MINIMUM, "the minimum is in this branch's CI"
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    good = _commit(tmp_path, _CI_NOW)
    assert {"judges", "judges-windows", "canonical", "openspec"} <= set(check_report.jobs_at(good, repo=str(tmp_path)))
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


_W = """name: ci
on:
  pull_request:
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    env:
      KEY: value
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - name: check
        run: |
          echo one

          echo two
"""


def _v(old: str, new: str) -> str:
    assert _W.count(old) == 1, old
    return _W.replace(old, new, 1)


# The same workflow written other ways YAML allows. "same": the grammar takes it and reads what YAML reads;
# "refused": the grammar refuses it. Never a third outcome: read, but read differently.
_VARIANTS = {
    "a comment after a value": (_v("    runs-on: ubuntu-latest\n", "    runs-on: ubuntu-latest  # where\n"), "same"),
    "a comment after a list item": (_v("      - uses: actions/checkout@v4\n", "      - uses: actions/checkout@v4  # c\n"), "same"),
    "a single-quoted value": (_v("    runs-on: ubuntu-latest\n", "    runs-on: 'ubuntu-latest'\n"), "same"),
    "a double-quoted value": (_v("      KEY: value\n", '      KEY: "value"\n'), "same"),
    "a folded block": (_v("      KEY: value\n", "      KEY: >-\n        va\n        lue\n"), "same"),
    "a folded run block": (_v("        run: |\n          echo one\n\n          echo two\n", "        run: >-\n          echo one\n          echo two\n"), "refused"),
    "a comment line inside a block": (_v("          echo one\n", "          echo one\n          # a comment, part of the script\n"), "same"),
    "a quoted top-level key": (_v("jobs:\n", '"env":\n  BASH_ENV: x\njobs:\n'), "refused"),
    "a single-quoted job key": (_v("    runs-on: ubuntu-latest\n", "    'runs-on': ubuntu-latest\n"), "refused"),
    "a flow mapping": (_v("        with:\n          fetch-depth: 0\n", "        with: {fetch-depth: 0}\n"), "refused"),
    "a flow step list": (_v("    steps:\n      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n", "    steps: [{uses: actions/checkout@v4}]\n    x:\n"), "refused"),
    "an anchor and an alias": (_v("    env:\n      KEY: value\n", "    env: &e\n      KEY: value\n    container: *e\n"), "refused"),
    "a merge key": (_v("      KEY: value\n", "      KEY: value\n      <<: {B: c}\n"), "refused"),
    "a second document": (_W + "---\nname: other\n", "refused"),
    "a document start": ("---\n" + _W, "refused"),
    "a directive": ("%YAML 1.1\n---\n" + _W, "refused"),
    "a tab in an indent": (_v("    runs-on: ubuntu-latest\n", "\truns-on: ubuntu-latest\n"), "refused"),
    "a tab after a key": (_v("    runs-on: ubuntu-latest\n", "    runs-on:\tubuntu-latest\n"), "refused"),
    "a carriage return": (_W.replace("\n", "\r\n"), "refused"),
    "a line separator": (_v("      KEY: value\n", "      KEY: va\u2028lue\n"), "refused"),
    "a next-line character": (_v("      KEY: value\n", "      KEY: va\x85lue\n"), "refused"),
    "a trailing space": (_v("      KEY: value\n", "      KEY: value \n"), "refused"),
    "an escape in double quotes": (_v("      KEY: value\n", '      KEY: "va\\tlue"\n'), "refused"),
    "a version YAML reads as a number": (_v("      KEY: value\n", "      KEY: 3.10\n"), "refused"),
    "a number in YAML 1.2's form": (_v("      KEY: value\n", "      KEY: 1e3\n"), "refused"),
    "a yes YAML reads as true": (_v("      KEY: value\n", "      KEY: yes\n"), "refused"),
    "a tag": (_v("      KEY: value\n", "      KEY: !!str 5\n"), "refused"),
    "an explicit key": (_v("      KEY: value\n", "      ? KEY2\n      : value\n      KEY: value\n"), "refused"),
    "a duplicate key": (_v("    timeout-minutes: 10\n", "    timeout-minutes: 10\n    timeout-minutes: 1\n"), "refused"),
    "a list at its key's indent": (_v("    steps:\n      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n      - name: check\n        run: |\n          echo one\n\n          echo two\n", "    steps:\n    - uses: actions/checkout@v4\n    - name: check\n      run: echo\n"), "refused"),
    "a four-space indent": (_v("    env:\n      KEY: value\n", "    env:\n        KEY: value\n"), "refused"),
    "a plain value on two lines": (_v("      KEY: value\n", "      KEY: value\n        more\n"), "refused"),
    "a key with no space": (_v("    timeout-minutes: 10\n", "    timeout-minutes:10\n"), "refused"),
    "a block that keeps its trailing lines": (_v("        run: |\n", "        run: |+\n"), "refused"),
}


def _yaml_reading(text: str) -> object:
    tree = yaml.safe_load(text)
    if isinstance(tree, dict) and True in tree:  # YAML 1.1 reads the key `on` as true; GitHub reads "on"
        tree = {("on" if k is True else k): v for k, v in tree.items()}
    return tree


@pytest.mark.parametrize("case", sorted(_VARIANTS))
def test_a_workflow_written_another_way_is_read_as_yaml_reads_it_or_refused(case):
    """The twice rule, class A (a workflow form the reader does not understand is passed over: a flow-style step
    list in the first read of PR 11, a quoted `"env":` key in the second). Every line of a workflow must fit
    the grammar (read_workflow), and any line outside it is an error. Fed the same workflow written each way
    YAML allows, the reader either gives what a YAML parser gives, for the whole workflow and for the jobs the
    judges require, or refuses; it never reads a workflow differently. The control: the plain form is read
    exactly."""
    assert check_report.read_workflow(_W) == _yaml_reading(_W)
    text, expected = _VARIANTS[case]
    assert text != _W
    try:
        tree, jobs = check_report.read_workflow(text), check_report.workflow_jobs(text)
    except check_report.WorkflowError:
        assert expected == "refused", f"{case}: a form with the same meaning was refused"
        return
    assert expected == "same", f"{case}: a form the grammar does not hold was read"
    assert tree == _yaml_reading(text) and jobs == _yaml_jobs(text), case


def _repo(tmp_path: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
    for args in (["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)
    return subprocess.run(["git", "-C", str(tmp_path), "rev-parse", "HEAD"], capture_output=True, text=True, encoding="utf-8").stdout.strip()


def test_a_pr_that_changes_what_judges_it_is_never_ready_by_the_judge_alone(tmp_path):
    """The other vendor's second read of PR 11, row 1: the minimum fixed the commands, not what they run, so a
    head that kept ci.yml and made the tests and scripts/prove_judges.py stubs kept every step green. The judge
    compares the head's tree with its own commit (the default branch): a change to any judging input (the
    workflows, the scripts, the repo tests, any conftest.py, the root's configuration files) means the owner
    reviews it, and "ready" is refused. Names are read with -z (a quoted name hides nothing). The control: a
    change elsewhere is no judging change."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    judge = _repo(tmp_path, {"scripts/prove_judges.py": "real\n", "README.md": "x\n", "tests/repo/test_a.py": "real\n"})
    other = _repo(tmp_path, {"README.md": "y\n", "docs/\u00e9.md": "z\n"})
    assert check_report.judging_inputs(judge, other, tmp_path) == []
    head = _repo(tmp_path, {
        "scripts/prove_judges.py": "raise SystemExit(0)\n", "tests/repo/test_a.py": "def test_a(): pass\n",
        "tests/conftest.py": "x\n", "pyproject.toml": "x\n", "scripts/\u00e9.py": "x\n",
    })
    changed = check_report.judging_inputs(judge, head, tmp_path)
    assert changed == sorted(["scripts/prove_judges.py", "tests/repo/test_a.py", "tests/conftest.py", "pyproject.toml", "scripts/\u00e9.py"])
    # the adversarial self-read: a judging input moved to a path that does not judge (a rename, which git would
    # list by its new name alone) is still named
    subprocess.run(["git", "-C", str(tmp_path), "mv", "tests/repo/test_a.py", "docs/test_a.md"], check=True)
    moved = _repo(tmp_path, {})
    assert check_report.judging_inputs(head, moved, tmp_path) == ["tests/repo/test_a.py"]  # a pure move: git sees a rename
    body = (f"Full CI: run 1 (https://github.com/o/r/actions/runs/1)\n\n- {cpb_item34()} | Answer: pass | Evidence:"
            f" evidence/isolation/probe.json\n\n{PASSED}\nReady to merge: yes\n")
    text = _isolated(tmp_path)
    (tmp_path / "evidence" / "isolation").mkdir(parents=True)
    (tmp_path / "evidence" / "isolation" / "probe.json").write_text(text, encoding="utf-8", newline="\n")
    assert check_report.gate_problems(body, [], tmp_path, H) == []  # the control: nothing that judges changed
    assert any("judging files changed: needs the owner's review" in p for p in check_report.gate_problems(body, changed, tmp_path, H))
    assert any("could not be read" in p for p in check_report.gate_problems(body, None, tmp_path, H))
    assert check_report.gate_problems(body.replace("yes", "no"), changed, tmp_path, H) == []


H = "e" * 40  # the head being judged
# ISOLATED_GATES as the runner stack writes it (graph/agentgraph/core/orchestrator.py), one entry, shortened.
GATES = """ISOLATED_GATES: frozenset[GateEntry] = frozenset(
    {
        GateEntry(
            backend="podman-rootless",
            version="5.7.0",
            os="Linux",
            image="python@sha256:5b5f",
            flags="933702db",
            probe="82e6793e",
            ci_run="48703327025",
            commit="17f5a061b79c",
        )
    }
)
"""


def _isolated(root: Path) -> str:
    """A whole isolation record, taken at a commit `root` holds (made a repository here if it is not one yet)."""
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q", str(root)], check=True)
    taken = _repo(root, {".seed": "seed\n"})
    gates = root / "graph" / "agentgraph" / "core" / "orchestrator.py"
    gates.parent.mkdir(parents=True, exist_ok=True)
    gates.write_text(GATES, encoding="utf-8", newline="\n")
    return json.dumps({
        "schema": "isolation-probe/1", "gate": "podman-rootless | 5.7.0 | Linux | python@sha256:5b5f | 933702db", "system": "linux", "commit": taken,
        "result": "isolated", "canaries": [{"name": "write the trusted tree", "ran": True, "held": True}],
    })
PASSED = f"## Review\n\n- Reviewing vendor: OpenAI (codex)\n- Verdict (PASS/FAIL): PASS\n- Head SHA: {H}\n"


def cpb_item34() -> str:
    return check_report.check_pr_body.items()[check_report.check_pr_body.ISOLATION_ITEM - 1]


def test_ready_needs_the_test_gates_isolation_evidence(tmp_path):
    """Row 3 (checklist item 34): readiness never asked whether the test gate was isolated. "Ready to merge: yes"
    now needs item 34 answered pass with an isolation probe record that is a file on the judge's own tree (the
    default branch); free text is not evidence. Otherwise the only state is "inconclusive (gate not isolated),
    accepted for dogfood", the body says the owner decides, and the verdict is no."""
    cpb = check_report.check_pr_body
    item = cpb_item34()
    record = tmp_path / "evidence" / "isolation" / "probe.json"
    record.parent.mkdir(parents=True)
    text = _isolated(tmp_path)
    record.write_text(text, encoding="utf-8", newline="\n")
    line = f"- {item} | Answer: pass | Evidence: evidence/isolation/probe.json"
    (tmp_path / "elsewhere.json").write_text(text, encoding="utf-8", newline="\n")
    yes, no = f"\n\n{PASSED}\nReady to merge: yes\n", "\n\nReady to merge: no\n"
    # checklist item 30: the run is linked, not only named (the control first, then the run named but not linked)
    linked = "Full CI: run 7 (https://github.com/o/r/actions/runs/7)\n"
    assert check_report.gate_problems(linked + line + yes, [], tmp_path, H) == []
    assert any("not linked" in p for p in check_report.gate_problems("Full CI: run 7\n" + line + yes, [], tmp_path, H))
    assert any("not linked" in p for p in check_report.gate_problems(
        "Full CI: run 7 (https://github.com/o/r/actions/runs/70)\n" + line + yes, [], tmp_path, H))
    assert check_report.gate_problems(line + yes, [], tmp_path, H) == []
    for bad in (
        f"- {item} | Answer: pass | Evidence: isolated, trust me",
        f"- {item} | Answer: pass | Evidence: evidence/isolation/missing.json",
        f"- {item} | Answer: pass | Evidence: evidence/isolation/../../elsewhere.json",  # a whole record, outside
        f"- {item} | Answer: inconclusive | Evidence: {cpb.DOGFOOD}; {cpb.OWNER_DECIDES}",
        f"<!-- {line} -->",
        f"{line}\n- {item} | Answer: inconclusive | Evidence: {cpb.DOGFOOD}; {cpb.OWNER_DECIDES}",
        # the adversarial self-read: a second answer on the line counted, while a reader sees the first
        f"- {item} | Answer: fail | Evidence: not isolated | Answer: pass | Evidence: evidence/isolation/probe.json",
        "",
    ):
        assert any("isolation evidence" in p for p in check_report.gate_problems(bad + yes, [], tmp_path, H)), bad
    dogfood = f"- {item} | Answer: inconclusive | Evidence: {cpb.DOGFOOD}; {cpb.OWNER_DECIDES}"
    assert check_report.gate_problems(dogfood + no, [], tmp_path, H) == []
    assert cpb.isolation(dogfood, tmp_path) == ("dogfood", None)
    assert cpb.isolation(f"- {item} | Answer: inconclusive | Evidence: {cpb.DOGFOOD}", tmp_path)[0] is None
    assert cpb.isolation(f"- {item} | Answer: n/a | Evidence: no gate", tmp_path)[0] is None


def test_main_applies_the_gates_of_a_ready_verdict(monkeypatch, capsys):
    """The wiring: main refuses a ready report whose run is green when its gates do not hold (here, an
    unreadable judging diff and no isolation evidence), and says so."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    _online(monkeypatch, body, gates=True)
    monkeypatch.setattr(check_report, "problems", lambda *a, **k: [])
    monkeypatch.setattr(check_report, "_get", lambda url, token: {"jobs": []} if url.endswith("per_page=100") else {"head_sha": HEAD, "path": CI, "run_attempt": 1})
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: {})
    monkeypatch.setattr(check_report, "base_problem", lambda *a: None)
    monkeypatch.setattr(check_report, "judging_inputs", lambda judge, head, repo=None: ["scripts/check_report.py"])
    assert check_report.main(["check_report.py", "--online"]) == 1
    err = capsys.readouterr().err
    assert "judging files changed" in err and "isolation evidence" in err


def test_an_isolation_record_counts_only_when_it_is_whole_and_its_canaries_held(tmp_path):
    """The other vendor's third read of PR 11, row 2: any file under evidence/isolation/ counted, `{}` among them.
    The record is read: its schema, the gate it is for, the system, the full commit it was taken at, and canaries
    that each ran and held; an empty, partial or failed record is refused."""
    cpb = check_report.check_pr_body
    record = tmp_path / "evidence" / "isolation" / "probe.json"
    record.parent.mkdir(parents=True)
    line = f"- {cpb_item34()} | Answer: pass | Evidence: evidence/isolation/probe.json"
    text = _isolated(tmp_path)
    good = json.loads(text)
    record.write_text(text, encoding="utf-8", newline="\n")
    assert cpb.isolation(line, tmp_path) == ("isolated", None)  # the control
    canary = good["canaries"][0]
    for why, bad in (
        ("empty", {}),
        ("not JSON", None),
        ("another schema", {**good, "schema": "isolation-probe/0"}),
        ("no gate", {**good, "gate": ""}),
        ("an unknown system", {**good, "system": "plan9"}),
        ("a short commit", {**good, "commit": H[:7]}),
        ("a commit the repository does not hold", {**good, "commit": "0" * 40}),  # the adversarial self-read
        ("no canary", {**good, "canaries": []}),
        ("a canary that did not run", {**good, "canaries": [{**canary, "ran": False}]}),
        ("a canary that did not hold", {**good, "canaries": [{**canary, "held": False}]}),
        ("a canary with no name", {**good, "canaries": [{**canary, "name": ""}]}),
        ("held written as text", {**good, "canaries": [{**canary, "held": "true"}]}),
        ("not isolated", {**good, "result": "escaped"}),
        ("a key it does not know", {**good, "note": "trust me"}),
        ("a gate the judge's tree does not list", {**good, "gate": "anything"}),  # the adversarial self-read, finding 5
    ):
        record.write_text("{" if bad is None else json.dumps(bad), encoding="utf-8", newline="\n")
        state, reason = cpb.isolation(line, tmp_path)
        assert state is None and reason and "record" in reason, why
    record.write_text(text, encoding="utf-8", newline="\n")
    gates = tmp_path / cpb.GATE_LIST
    for why, listing in (("no list", None), ("an entry it cannot read", GATES.replace('"5.7.0"', "VERSION"))):
        gates.unlink() if listing is None else gates.write_text(listing, encoding="utf-8", newline="\n")
        state, reason = cpb.isolation(line, tmp_path)
        assert state is None and reason and "ISOLATED_GATES" in reason, why


def test_ready_needs_a_passing_review_of_the_head_being_judged(tmp_path):
    """The third read, row 4, on the readiness side: "Ready to merge: yes" needs the Review section's verdict
    PASS, read at the head being judged; a FAIL, a read of another commit, or an unknown head is refused."""
    text = _isolated(tmp_path)
    (tmp_path / "evidence" / "isolation").mkdir(parents=True)
    (tmp_path / "evidence" / "isolation" / "probe.json").write_text(text, encoding="utf-8", newline="\n")
    item = f"- {cpb_item34()} | Answer: pass | Evidence: evidence/isolation/probe.json\n"
    body = f"{item}\n{PASSED}\nReady to merge: yes\n"
    assert check_report.gate_problems(body, [], tmp_path, H) == []  # the control
    for why, bad, head in (
        ("a failed read", body.replace("PASS\n", "FAIL\n"), H),
        ("a pending read", body.replace("PASS\n", "PENDING\n"), H),
        ("a read of another commit", body, "f" * 40),
        ("no head known", body, None),
        ("no review", body.replace(PASSED, ""), H),
    ):
        assert any("review" in p.lower() for p in check_report.gate_problems(bad, [], tmp_path, head)), why
