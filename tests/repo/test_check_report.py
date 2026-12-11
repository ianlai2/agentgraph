"""C46: a report may say "Ready to merge: yes" only beside a green full CI run of the PR's head."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_report", ROOT / "scripts" / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

HEAD = "a" * 40
CI = ".github/workflows/ci.yml"
NEED = check_report.required_jobs((ROOT / CI).read_text(encoding="utf-8"))  # the jobs ci.yml has now
JOBS = [
    {"name": n, "conclusion": "success", "steps": [{"name": st, "conclusion": "success"} for st in steps]}
    for n, steps in NEED.items()
]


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


def test_a_green_that_needed_a_re_run_backs_ready_only_if_its_line_names_the_flake(monkeypatch, capsys):
    """C85 (checklist item 26): a run green only on a re-run is not proof. Its `Full CI` line must name the
    attempt and the Corrections id of the flake, or ready is refused; a run whose attempt is not recorded is
    refused too. The check prints the attempt of the run it cites."""
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 2}
    bare = "Full CI: run 123, all five jobs green.\n\nReady to merge: yes."
    named = "Full CI: run 123, attempt 2, green after the flake C85 was re-run.\n\nReady to merge: yes."
    assert "attempt 2" in " ".join(problems(bare, run, JOBS, HEAD))
    fixed = lambda cid, run_id: None  # noqa: E731 - the Corrections log names C85's fix, an ancestor of the head
    assert problems(named, run, JOBS, HEAD, fixed) == []
    assert problems(named, run, JOBS, HEAD)  # nothing to check the Corrections log with
    assert "not fixed" in " ".join(problems(named, run, JOBS, HEAD, lambda cid, run_id: "not fixed"))
    assert problems(named, {**run, "run_attempt": 3}, JOBS, HEAD, fixed)  # names another attempt
    assert problems(named.replace(" C85", ""), run, JOBS, HEAD, fixed)  # names no flake
    assert problems(bare, {**run, "run_attempt": 1}, JOBS, HEAD) == []
    unknown = {k: v for k, v in run.items() if k != "run_attempt"}
    assert problems(bare, unknown, JOBS, HEAD)  # fails closed
    for name, value in (("GITHUB_TOKEN", "t"), ("GITHUB_REPOSITORY", "o/r"), ("HEAD_SHA", HEAD), ("PR_BODY", named)):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(check_report, "_get", lambda url, token: {"jobs": JOBS} if url.endswith("per_page=100") else run)
    monkeypatch.setattr(check_report, "fixed_at", lambda head, repo=".": lambda cid, run_id: None)
    seen = []
    monkeypatch.setattr(check_report, "jobs_at", lambda sha, path: seen.append((sha, path)) or NEED)
    assert check_report.main(["check_report.py", "--online"]) == 0
    assert seen == [(run["head_sha"], run["path"])]  # the job list is read at the run's own commit
    assert "full CI run 123: attempt 2" in capsys.readouterr().err


def test_a_flake_counts_only_if_its_corrections_row_names_a_fix_in_the_heads_history(tmp_path):
    """Codex round 9, row 9: any C-number passed. The id must have a row in a Corrections log at the head that
    names `fixed in <commit>`, and that commit must be an ancestor of the head."""
    import subprocess

    def git(*a):
        return subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (tmp_path / "test_x.py").write_text("fixed\n")  # a fix changes the flaky test (codex round 10, row 2)
    git("add", "-A")
    git("commit", "-q", "-m", "fix")
    fix = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "side")
    (tmp_path / "test_x.py").write_text("elsewhere\n")
    git("commit", "-q", "-am", "elsewhere")
    side = git("rev-parse", "HEAD")
    git("checkout", "-q", "main")
    notes = tmp_path / "openspec" / "changes" / "x" / "notes.md"
    notes.parent.mkdir(parents=True)
    notes.write_text(
        f"| C85 | d | `test_x.py::t` on run 5 | [flaky-test] | fixed in `{fix[:7]}` |\n"
        "| C86 | d | `test_x.py::t` on run 5 | c | prose only |\n"
        f"| C87 | d | `test_x.py::t` on run 5 | c | fixed in {side[:7]} |\n"
    )
    git("add", "-A")
    git("commit", "-q", "-m", "notes")
    fixed = check_report.fixed_at("HEAD", str(tmp_path))
    assert fixed("C85", 5) is None
    assert "no Corrections row" in fixed("C99", 5)
    assert "fixed in" in fixed("C86", 5)
    assert "not an ancestor" in fixed("C87", 5)


def test_a_flake_counts_only_if_its_row_names_the_red_run_and_test_and_its_fix_touches_them(tmp_path):
    """Codex round 10, row 2: a re-run passed when any cited Corrections id had any `fixed in` commit in the
    head's history, whatever it fixed. A cited row must now name the failing test (`path.py::name`) and the
    run whose attempt was red, its fixing commit must change that test's file or a file the row names, and
    every Corrections id the line cites must qualify, not one of them."""
    import subprocess

    def git(*a):
        return subprocess.run(["git", "-C", str(tmp_path), *a], check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    for path in ("graph/tests/core/test_x.py", "graph/agentgraph/core/x.py", "README.md"):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("v1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    shas = {}
    for path in ("graph/tests/core/test_x.py", "graph/agentgraph/core/x.py", "README.md"):
        (tmp_path / path).write_text("v2\n")
        git("commit", "-q", "-am", f"change {path}")
        shas[path] = git("rev-parse", "HEAD")[:9]
    test_fix, code_fix, unrelated = shas.values()
    test = "tests/core/test_x.py::test_y"
    notes = tmp_path / "openspec" / "changes" / "x" / "notes.md"
    notes.parent.mkdir(parents=True)
    notes.write_text(
        f"| C1 | d | `{test}` failed on run 77 attempt 1 | [flaky-test] | fixed in `{test_fix}` |\n"
        f"| C2 | d | `{test}` failed on run 77 attempt 1, in `graph/agentgraph/core/x.py` | c | fixed in {code_fix} |\n"
        f"| C3 | d | run 77 attempt 1 was red | c | fixed in {test_fix} |\n"
        f"| C4 | d | `{test}` failed | c | fixed in {test_fix} |\n"
        f"| C5 | d | `{test}` failed on run 77 attempt 1 | c | fixed in {unrelated} |\n"
        f"| C6 | d | `{test}` failed on run 78 attempt 1 | c | fixed in {test_fix} |\n"
    )
    git("add", "-A")
    git("commit", "-q", "-m", "notes")
    fixed = check_report.fixed_at("HEAD", str(tmp_path))
    assert fixed("C1", 77) is None
    assert fixed("C2", 77) is None  # the fix changed the code the row names, not the test
    assert "no failing test" in fixed("C3", 77)
    assert "run 77" in fixed("C4", 77)
    assert "changes neither" in fixed("C5", 77)
    assert "run 77" in fixed("C6", 77)
    run = {"id": 77, "head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 2}
    line = "Full CI: run 77, green on attempt 2 (flake {}).\n\nReady to merge: yes."
    assert problems(line.format("C1"), run, JOBS, HEAD, fixed) == []
    assert problems(line.format("C1, C5"), run, JOBS, HEAD, fixed)  # every cited id must qualify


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
        named = tuple(st["name"] for st in job.get("steps") or [] if "run" in st and "name" in st)
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        for vals in itertools.product(*matrix.values()):
            combo = dict(zip(matrix, vals, strict=True))
            name = job.get("name")
            for k, v in combo.items():
                name = name and name.replace("${{ matrix." + k + " }}", v)
            out.append((job_id, name or (f"{job_id} ({', '.join(combo.values())})" if combo else job_id), named))
    return out


def test_the_workflow_reader_reads_every_revision_of_ci_yml_as_a_yaml_parser_does():
    """Codex round 11, row 1: the required jobs are read from ci.yml at the run's commit, by a reader of the
    standard library (the report workflow has no YAML parser). It is proven exhaustively, not by example:
    on every revision of ci.yml in the history it gives what a YAML parser gives, the jobs, their names and
    their checking steps, before and after the slow shard was added."""
    git = ["git", "-C", str(ROOT)]
    shas = subprocess.run([*git, "log", "--full-history", "--format=%H", "--", CI], capture_output=True, text=True)
    blobs = {subprocess.run([*git, "rev-parse", f"{c}:{CI}"], capture_output=True, text=True).stdout.strip() for c in shas.stdout.split()}
    blobs.discard("")
    assert len(blobs) >= 12, "the history is too shallow for this check to mean anything"
    names, refused = [], []
    for blob in sorted(blobs):
        text = subprocess.run([*git, "cat-file", "blob", blob], capture_output=True, text=True, check=True).stdout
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
    assert check_report.jobs_at(before, repo=str(tmp_path)) == {"a": ("a checks",)}
    assert check_report.jobs_at(after, repo=str(tmp_path)) == {"a": ("a checks",), "slow": ("slow checks",)}
    unchecked = "jobs:\n  changes:\n    steps:\n      - run: x\n  a:\n    steps:\n      - uses: x\n" + job.format("b")
    with pytest.raises(check_report.WorkflowError, match="no named run step"):  # nothing shows it checked
        check_report.required_jobs(unchecked)
    for bad in (after[:12], after.upper(), "f" * 40, None):
        with pytest.raises(check_report.WorkflowError):
            check_report.jobs_at(bad, repo=str(tmp_path))
    with pytest.raises(check_report.WorkflowError):
        check_report.jobs_at(after, path=".github/workflows/other.yml", repo=str(tmp_path))
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": CI, "run_attempt": 1}
    a = [{"name": "a", "conclusion": "success", "steps": [{"name": "a checks", "conclusion": "success"}]}]
    need = check_report.jobs_at(after, repo=str(tmp_path))
    assert "slow" in " ".join(problems(body, run, a, HEAD, need=need))  # the shard left out
    assert problems(body, run, a, HEAD, need=check_report.jobs_at(before, repo=str(tmp_path))) == []
    assert "could not be read" in " ".join(problems(body, run, a, HEAD, need=None))

def test_a_report_with_no_verdict_line_is_refused():
    """Review row E: a body with no "Ready to merge:" line at all passed, so a report could drop its verdict."""
    assert problems("Full CI: run 123, all green.")
    assert problems("") and problems("ready to merge soon")
    assert problems("Ready to merge: no, Windows has not run.") == []
