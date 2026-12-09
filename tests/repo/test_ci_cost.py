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


def without_comments(text: str) -> str:
    """YAML comments (a `#` at the start or after a space, outside quotes) removed, so prose never satisfies a rule."""
    lines = []
    for line in text.splitlines():
        quote = None
        for i, ch in enumerate(line):
            if quote:
                quote = None if ch == quote else quote
            elif ch in "'\"":
                quote = ch
            elif ch == "#" and (i == 0 or line[i - 1].isspace()):
                line = line[:i]
                break
        lines.append(line.rstrip())
    return "\n".join(lines) + "\n"


def problems(text: str) -> list[str]:
    text, out = without_comments(text), []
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


def test_rules_in_comments_do_not_count():
    # C49's class: a check that matches its text anywhere passes on prose. The old workflow with every
    # rule mentioned only in comments is still the old workflow.
    commented = OLD.replace("jobs:\n", "jobs:\n  # concurrency: cancel-in-progress: true github.ref\n  # github.event.pull_request.draft full-ci ready_for_review labeled\n", 1)
    assert len(problems(commented)) >= 4
