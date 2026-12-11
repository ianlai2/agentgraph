"""C46: a report may say "Ready to merge: yes" only beside a green full CI run of the PR's head."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_report", ROOT / "scripts" / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

HEAD = "a" * 40
JOBS = [
    {"name": n, "conclusion": "success", "steps": [{"name": st, "conclusion": "success"} for st in check_report.CHECK_STEPS[n]]}
    for n in check_report.FULL_JOBS
]


def test_ready_without_a_full_run_is_refused():
    # the original mistake: heads verified only by the fast Linux jobs, reported as ready
    assert check_report.problems("**Ready to merge: yes**, CI green on Linux.")
    assert check_report.problems("Ready to merge: no, because Windows hasn't run.") == []


def test_ready_needs_the_heads_run_green_on_every_full_job():
    body = "Full CI: run 123, all five jobs green.\n\nReady to merge: yes."
    assert check_report.problems(body) == []  # offline: the line is there
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert check_report.problems(body, run, JOBS, HEAD) == []
    assert check_report.problems(body, {**run, "head_sha": "b" * 40}, JOBS, HEAD)  # an older head
    assert check_report.problems(body, {**run, "conclusion": "failure"}, JOBS, HEAD)
    no_windows = [j for j in JOBS if j["name"] != "graph (windows-latest)"]
    assert "windows" in " ".join(check_report.problems(body, run, no_windows, HEAD))  # a draft's fast run


def test_only_the_verdict_line_counts():
    # C49: the report explaining this rule quoted the phrase and was refused; a "no" verdict is what counts
    body = 'The `report` job fails a report that says "Ready to merge: yes" without a run.\n\n**Ready to merge: no**, because Windows has not run.'
    assert check_report.problems(body) == []
    # the last verdict line wins, so an old "yes" left above a new "no" does not pass, nor the reverse
    assert check_report.problems("Ready to merge: no\n\n**Ready to merge: yes**")
    assert check_report.problems("Ready to merge: yes\n\nReady to merge: no") == []


def test_a_run_must_be_the_one_cited_and_checked_against_a_known_head():
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert check_report.problems(body, run, JOBS, None)  # C49: no head to compare against is a refusal, not a pass
    assert check_report.problems(body, {**run, "path": ".github/workflows/other.yml"}, JOBS, HEAD)
    two = "Full CI: run 123.\nFull CI: run 456.\n\nReady to merge: yes."
    assert check_report.problems(two)  # which run is the evidence must not be ambiguous
    assert check_report.problems("See full CI: run 123 later.\n\nReady to merge: yes.")  # mid-sentence is no citation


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
    assert "attempt 2" in " ".join(check_report.problems(bare, run, JOBS, HEAD))
    fixed = lambda cid, run_id: None  # noqa: E731 - the Corrections log names C85's fix, an ancestor of the head
    assert check_report.problems(named, run, JOBS, HEAD, fixed) == []
    assert check_report.problems(named, run, JOBS, HEAD)  # nothing to check the Corrections log with
    assert "not fixed" in " ".join(check_report.problems(named, run, JOBS, HEAD, lambda cid, run_id: "not fixed"))
    assert check_report.problems(named, {**run, "run_attempt": 3}, JOBS, HEAD, fixed)  # names another attempt
    assert check_report.problems(named.replace(" C85", ""), run, JOBS, HEAD, fixed)  # names no flake
    assert check_report.problems(bare, {**run, "run_attempt": 1}, JOBS, HEAD) == []
    unknown = {k: v for k, v in run.items() if k != "run_attempt"}
    assert check_report.problems(bare, unknown, JOBS, HEAD)  # fails closed
    for name, value in (("GITHUB_TOKEN", "t"), ("GITHUB_REPOSITORY", "o/r"), ("HEAD_SHA", HEAD), ("PR_BODY", named)):
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(check_report, "_get", lambda url, token: {"jobs": JOBS} if url.endswith("per_page=100") else run)
    monkeypatch.setattr(check_report, "fixed_at", lambda head, repo=".": lambda cid, run_id: None)
    assert check_report.main(["check_report.py", "--online"]) == 0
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
    assert check_report.problems(line.format("C1"), run, JOBS, HEAD, fixed) == []
    assert check_report.problems(line.format("C1, C5"), run, JOBS, HEAD, fixed)  # every cited id must qualify


def test_a_job_added_later_is_required_of_every_run_that_has_it():
    """Speed item 3 added `graph (windows-latest, slow tests)`. A run from before it never had that job, so
    it is not counted missing there; any run that lists it needs it green. That ci.yml keeps the job is the
    CI-cost rule's check (`test_ci_cost.py`)."""
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    slow = "graph (windows-latest, slow tests)"
    before = [j for j in JOBS if j["name"] != slow]
    assert check_report.problems(body, run, before, HEAD) == []
    red = [{**j, "conclusion": "failure"} if j["name"] == slow else j for j in JOBS]
    assert "slow tests" in " ".join(check_report.problems(body, run, red, HEAD))
    assert check_report.problems(body, run, JOBS, HEAD) == []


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
        assert "windows" in " ".join(check_report.problems(body, run, jobs, HEAD)), steps


def test_a_cancelled_or_timed_out_job_is_never_green():
    """C54: the Windows job hit its time limit and the run ended "cancelled". Only "success" counts."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    for bad in ("cancelled", "timed_out", "skipped", "neutral", None):
        jobs = [{**j, "conclusion": bad} if j["name"] == "graph (windows-latest)" else j for j in JOBS]
        assert "windows" in " ".join(check_report.problems(body, run, jobs, HEAD)), bad
    assert check_report.problems(body, {**run, "conclusion": "cancelled"}, JOBS, HEAD)


def test_a_job_counts_as_run_only_if_its_checking_steps_ran():
    """Checklist item 31: a job is run only when every step that checks something ran and succeeded. A job
    whose set-up steps ran and whose checks were skipped (a step-level condition) is "not run"."""
    body = "Full CI: run 123, green.\n\nReady to merge: yes."
    run = {"head_sha": HEAD, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
    assert check_report.problems(body, run, JOBS, HEAD) == []
    assert all(check_report.CHECK_STEPS[n] for n in check_report.FULL_JOBS), "a job with no checking step"
    for name in check_report.FULL_JOBS:
        for step in check_report.CHECK_STEPS[name]:
            for bad in ("skipped", "cancelled", None):
                jobs = [
                    {**j, "steps": [{"name": "Set up job", "conclusion": "success"},
                                    *({**s, "conclusion": bad} if s["name"] == step else s for s in j["steps"])]}
                    if j["name"] == name else j
                    for j in JOBS
                ]  # fmt: skip
                assert name in " ".join(check_report.problems(body, run, jobs, HEAD)), (name, step, bad)


def test_the_checking_steps_are_ci_ymls_named_run_steps():
    """CHECK_STEPS is read off ci.yml: every named `run` step of each full job, and nothing else."""
    import yaml

    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    want: dict[str, tuple[str, ...]] = {}
    for job_id, job in ci["jobs"].items():
        named = tuple(st["name"] for st in job.get("steps") or [] if "run" in st and "name" in st)
        oses = (job.get("strategy") or {}).get("matrix", {}).get("os")
        shown = job.get("name", job_id)  # GitHub lists a job by its `name` when it has one
        for name in [f"{shown} ({o})" for o in oses] if oses else [shown]:
            if name in check_report.FULL_JOBS:
                want[name] = named
    assert set(want) == set(check_report.FULL_JOBS)
    assert want == check_report.CHECK_STEPS


def test_a_report_with_no_verdict_line_is_refused():
    """Review row E: a body with no "Ready to merge:" line at all passed, so a report could drop its verdict."""
    assert check_report.problems("Full CI: run 123, all green.")
    assert check_report.problems("") and check_report.problems("ready to merge soon")
    assert check_report.problems("Ready to merge: no, Windows has not run.") == []
