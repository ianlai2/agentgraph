"""C46: a report may say "Ready to merge: yes" only beside a green full CI run of the PR's head."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_report", ROOT / "scripts" / "check_report.py")
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

HEAD = "a" * 40
JOBS = [{"name": n, "conclusion": "success"} for n in check_report.FULL_JOBS]


def test_ready_without_a_full_run_is_refused():
    # the original mistake: heads verified only by the fast Linux jobs, reported as ready
    assert check_report.problems("**Ready to merge: yes**, CI green on Linux.")
    assert check_report.problems("Ready to merge: no, because Windows hasn't run.") == []


def test_ready_needs_the_heads_run_green_on_every_full_job():
    body = "Full CI: run 123, all five jobs green.\n\nReady to merge: yes."
    assert check_report.problems(body) == []  # offline: the line is there
    run = {"head_sha": HEAD, "conclusion": "success"}
    assert check_report.problems(body, run, JOBS, HEAD) == []
    assert check_report.problems(body, {**run, "head_sha": "b" * 40}, JOBS, HEAD)  # an older head
    assert check_report.problems(body, {**run, "conclusion": "failure"}, JOBS, HEAD)
    no_windows = [j for j in JOBS if j["name"] != "graph (windows-latest)"]
    assert "windows" in " ".join(check_report.problems(body, run, no_windows, HEAD))  # a draft's fast run
