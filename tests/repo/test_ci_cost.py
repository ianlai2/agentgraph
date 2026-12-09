"""C48: CI stopped when the account's Actions minutes ran out. These keep the cost rules in ci.yml."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

# The workflow before the cost change: every branch push and every PR ran every job.
OLD = """on:
  push:
    branches: [main, terminal-runners]
  pull_request:
jobs:
  graph:
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
"""


def problems(text: str) -> list[str]:
    out = []
    if "cancel-in-progress: true" not in text or "github.ref" not in text.split("concurrency:", 1)[-1][:400]:
        out.append("a newer push must cancel the older run (concurrency on workflow and ref, cancel-in-progress)")
    push = text.split("push:", 1)[-1].split("pull_request:", 1)[0]
    if "branches: [main]" not in push:
        out.append("push must run for main only")
    if "github.event.pull_request.draft" not in text or "full-ci" not in text:
        out.append("a draft PR must run the fast jobs only, unless labelled full-ci")
    if "os: [ubuntu-latest, windows-latest]" in text:
        out.append("the Windows leg must not run on every event")
    for gate in ("ready_for_review", "labeled"):
        if gate not in text:
            out.append(f"pull_request must trigger on {gate}")
    jobs = text.split("\njobs:\n", 1)[-1]
    n_jobs = sum(1 for line in jobs.splitlines() if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"))
    if jobs.count("timeout-minutes:") < n_jobs:
        out.append("every job needs timeout-minutes")
    return out


def test_ci_keeps_its_cost_rules():
    assert problems(CI) == []


def test_the_rules_catch_the_workflow_that_ran_out_of_minutes():
    assert len(problems(OLD)) >= 4
