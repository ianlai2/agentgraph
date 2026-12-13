"""Notes and PR bodies against evidence (scripts/check_claims.py): a run result or a mutant count they claim is
checked against what CI recorded, through the GitHub API (here, a stand-in for it).

The grammar: a line naming `CI run <id> on <sha>` (or `at`) claims that run was at that commit; "green",
"success" or "passed" on the line claims it succeeded, "red", "failed" or "failure" that it failed (both: that it
failed); `<n>/<n> mutants` or `<n> of <n> mutants` claims the mutant count CI's log shows.

What this cannot observe: a claim not in that grammar (prose such as "the Windows leg passed" with no run id),
a local result (no CI record exists), claims in lines a PR did not add, and logs GitHub no longer keeps.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys

import pytest
from conftest import ROOT
from inventory import discovered

_spec = importlib.util.spec_from_file_location("check_claims", ROOT / "scripts" / "check_claims.py")
assert _spec and _spec.loader
cc = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cc  # its dataclass looks the module up there
_spec.loader.exec_module(cc)

SHA = "d52188d" + "0" * 33  # a claim's id: data, no commit read (row 5)
GREEN = {"id": 1, "head_sha": SHA, "conclusion": "success", "path": ".github/workflows/ci.yml", "run_attempt": 1}
LOG = "killed    x  t\nkilled=286 survived=0 missing=0 error=0 of 286 mutants\n"


# The other vendor's whole read of PR 11, row 5: these tests read ci.yml from a stack commit, d52188d, which is
# not in this branch's history (CI's full-depth checkout fetched every branch, so it was there by chance). The
# run's ci.yml is now this fixture, with the job whose log carries the mutant count. A claim is checked against
# its run's own CI: the judge's minimum backs "ready" (test_check_report.py), not what a run recorded.
CI_TEXT = """jobs:
  changes:
    runs-on: ubuntu-latest
    steps:
      - name: decide whether code changed
        run: true
  graph:
    name: graph (${{ matrix.os }})
    runs-on: ${{ matrix.os }}
    strategy:
      matrix:
        os: [ubuntu-latest, windows-latest]
    steps:
      - uses: actions/checkout@v4
      - name: check
        run: graph/scripts/check.sh
  openspec:
    runs-on: ubuntu-latest
    steps:
      - name: validate changes and specs
        run: npx -y @fission-ai/openspec@2.3.0 validate --all --strict --no-interactive
"""


def _jobs_at(sha: object, path: object = ".github/workflows/ci.yml", repo: str = ".", minimum: object = None) -> dict:
    assert sha == SHA and path == cc.check_report.WORKFLOW, (sha, path)
    assert minimum in (None, {}), "a claim is checked against its run's own CI, with no minimum"
    return cc.check_report.required_jobs(CI_TEXT)


@pytest.fixture(autouse=True)
def _ci_of_this_checkout(monkeypatch):
    monkeypatch.setattr(cc.check_report, "jobs_at", _jobs_at)


def recorded(run: dict, log: str = LOG, jobs: list | None = None):
    jobs = jobs if jobs is not None else [
        {"id": 7, "name": n, "conclusion": "success", "steps": [{"name": s, "conclusion": "success"} for s in steps]}
        for n, steps in _jobs_at(SHA).items()
    ]

    def fetch(what: str, rid: int):
        return {"run": run, "jobs": jobs, "log": log}[what]

    return fetch


def test_claims_are_read_in_their_grammar():
    line = "- CI run 48498743366 on d52188d: all 6 jobs green with every step; 286/286 mutants."
    (c,) = cc.claims(line)
    assert (c.run, c.sha, c.result, c.mutants) == (48498743366, "d52188d", "green", 286)
    assert cc.claims("CI run 48495602796 at a3117e9: openspec red; the others green")[0].result == "mixed"
    assert cc.claims("local check-all: 286 of 286 mutants, exit 0") == []  # a local result: no run to check
    assert cc.claims("") == []


def test_a_true_claim_passes():
    fetch = recorded(GREEN)
    assert cc.check(cc.claims("CI run 1 on d52188d: green, 286/286 mutants")[0], fetch) == []


def test_each_false_claim_fails():
    # the control is the passing claim above: each change below must fail on its own
    fetch = recorded(GREEN)
    assert cc.check(cc.claims("CI run 1 on aaaaaaa: green")[0], fetch)  # another commit
    assert cc.check(cc.claims("CI run 1 on d52188d: red")[0], fetch)  # it succeeded
    assert cc.check(cc.claims("CI run 1 on d52188d: green, 290/290 mutants")[0], fetch)  # the log says 286
    one_failed = [{"id": 7, "name": "openspec", "conclusion": "failure", "steps": [{"name": "validate", "conclusion": "failure"}]}]
    red = recorded({**GREEN, "conclusion": "failure"}, jobs=one_failed)
    assert cc.check(cc.claims("CI run 1 on d52188d: green")[0], red)
    assert cc.check(cc.claims("CI run 1 on d52188d: openspec red, others green")[0], red) == []
    running = recorded({**GREEN, "status": "in_progress", "conclusion": None})
    assert cc.check(cc.claims("CI run 1 on d52188d: green")[0], running)  # C68: never green while it runs
    no_log = recorded(GREEN, log="")
    assert cc.check(cc.claims("CI run 1 on d52188d: green, 286/286 mutants")[0], no_log)


def test_a_claim_is_backed_only_by_a_run_of_ci_yml():
    """Codex's whole-PR read of PR 5, row 3.5: a green claim was checked against the jobs ci.yml had at the
    run's commit, but not that the run was of ci.yml: another workflow at the same commit with jobs of the
    same names backed it. A run of any other workflow, or one that names none, backs no claim."""
    for path in (".github/workflows/other.yml", None, ".github/workflows/report.yml"):
        other = recorded({**GREEN, "path": path})
        for line in ("CI run 1 on d52188d: green", "CI run 1 on d52188d: green, 286/286 mutants"):
            found = cc.check(cc.claims(line)[0], other)
            assert any("not a run of .github/workflows/ci.yml" in p for p in found), (path, line, found)
    assert cc.check(cc.claims("CI run 1 on d52188d: green, 286/286 mutants")[0], recorded(GREEN)) == []


def test_a_failure_claim_needs_a_job_that_ran_and_failed():
    """Codex round 8, row 8 (checklist item 31): a "failed" claim was accepted for any run that did not
    succeed, a cancelled run whose jobs ran no step included, so a claim of a failure nobody saw passed. A job
    that ran steps and was then cancelled or timed out (C54) is a failure that was seen."""
    claim = cc.claims("CI run 1 on d52188d: red")[0]
    cancelled = [{"id": 7, "name": "graph (ubuntu-latest)", "conclusion": "cancelled", "steps": []}]
    assert cc.check(claim, recorded({**GREEN, "conclusion": "cancelled"}, jobs=cancelled))
    unrun = [{"id": 7, "name": "graph (ubuntu-latest)", "conclusion": "failure", "steps": []}]
    assert cc.check(claim, recorded({**GREEN, "conclusion": "failure"}, jobs=unrun))
    failed = [{"id": 7, "name": "graph (ubuntu-latest)", "conclusion": "failure", "steps": [{"name": "pytest", "conclusion": "failure"}]}]
    assert cc.check(claim, recorded({**GREEN, "conclusion": "failure"}, jobs=failed)) == []
    stopped = [{"id": 7, "name": "graph (windows-latest)", "conclusion": "cancelled", "steps": [{"name": "pytest", "conclusion": "success"}, {"name": "mutants", "conclusion": "cancelled"}]}]
    assert cc.check(claim, recorded({**GREEN, "conclusion": "cancelled"}, jobs=stopped)) == []  # C54's run


def test_a_green_claim_on_a_re_run_always_fails():
    """Checklist item 26, as the owner decided after codex round 11 row 4: a run that was green only on a
    re-run never backs a green claim, whatever the line names; a run whose attempt is not recorded fails
    closed. A failure claim is unaffected: a re-run cannot make a red result look better."""
    for n in (2, 3):
        fetch = recorded({**GREEN, "run_attempt": n})
        for line in ("green", f"green on attempt {n}, after the flake C85"):
            why = " ".join(cc.check(cc.claims(f"CI run 1 on d52188d: {line}")[0], fetch))
            assert f"attempt {n}" in why and "push the fix" in why, why
    assert cc.check(cc.claims("CI run 1 on d52188d: green")[0], recorded({**GREEN, "run_attempt": None}))
    assert cc.check(cc.claims("CI run 1 on d52188d: green")[0], recorded(GREEN)) == []
    failed = [{"id": 7, "name": "graph (ubuntu-latest)", "conclusion": "failure", "steps": [{"conclusion": "failure"}]}]
    red = recorded({**GREEN, "conclusion": "failure", "run_attempt": 2}, jobs=failed)
    assert cc.check(cc.claims("CI run 1 on d52188d: red")[0], red) == []

def test_each_claim_prints_the_attempt_of_its_run(monkeypatch, capsys):
    monkeypatch.setenv("PR_BODY", "CI run 1 on d52188d: green on attempt 2, after the flake C85")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(cc, "api_fetch", lambda repo, token: recorded({**GREEN, "run_attempt": 2}))
    assert cc.main(["check_claims.py"]) == 1  # a re-run never backs a green
    assert "CI run 1 on d52188d: attempt 2" in capsys.readouterr().err


def test_a_run_that_cannot_be_read_fails_closed():
    def broken(what: str, rid: int):
        raise OSError("no network")

    assert cc.check(cc.claims("CI run 1 on d52188d: green")[0], broken)


def _diff(tmp_path, before: dict[str, str], after: dict[str, str]) -> str:
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True, encoding="utf-8").stdout

    git("init", "-q")
    for files in (before, after):
        for name, text in files.items():
            (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / name).write_text(text, encoding="utf-8", newline="\n")
        git("add", "-A")
        git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c")
    return git("diff", "--unified=0", "--no-color", "--no-ext-diff", "HEAD~1", "HEAD")


def test_only_added_lines_and_the_body_are_read(tmp_path):
    notes = "openspec/changes/x/notes.md"
    diff = _diff(tmp_path, {notes: "- CI run 2 on d52188d: green\n", "README.md": "x\n"},
                 {notes: "- CI run 1 on d52188d: green\n", "README.md": "CI run 3 on d52188d: green\n"})
    assert [c.run for c in cc.claims_in_diff(diff)] == [1]  # notes only, added lines only


def test_an_added_line_that_looks_like_a_file_header_hides_no_claim(tmp_path):
    """Row 6 of the other vendor's read of PR 11: a notes line beginning `++ ` showed as `+++ ` and was taken for
    a file header, so it moved the reader to another file and the claims after it went unread."""
    notes = "openspec/changes/x/notes.md"
    added = "++ CI run 1 on d52188d: green\n++ b/README.md\n- CI run 2 on d52188d: green\n"
    diff = _diff(tmp_path, {notes: "start\n"}, {notes: "start\n" + added})
    assert [c.run for c in cc.claims_in_diff(diff)] == [1, 2]


def test_a_claim_in_a_notes_file_whose_name_git_quotes_is_read(tmp_path):
    """The other vendor's second read of PR 11, row 8: git quotes a name with a byte outside printable ASCII,
    so the path of `openspec/changes/\u00e9/notes.md` was read as ending `notes.md"` and its claims were never
    checked. The quoted name is decoded (scripts/check_public_text.py's git_path)."""
    notes = "openspec/changes/\u00e9/notes.md"
    diff = _diff(tmp_path, {notes: "start\n"}, {notes: "start\n- CI run 3 on d52188d: green\n"})
    assert '"b/openspec/changes/\\303\\251/notes.md"' in diff, "the case: git quotes the name"
    assert [c.run for c in cc.claims_in_diff(diff)] == [3]


def test_no_repo_test_reads_a_commit_outside_this_branch():
    """Row 5 of the other vendor's read of PR 11: the claims tests read CI from d52188d, a commit of the runner
    stack that is not in this branch's history; CI found it only because its full-depth checkout fetches every
    branch. Each full commit id the repo tests and the judges write is now in this branch's history or is on
    the list of ids that are data, never read from git here, so the check does not depend on what was fetched."""
    git = ["git", "-C", str(ROOT)]
    named = {
        sha
        for f in discovered([*(ROOT / "tests" / "repo").glob("*.py"), *(ROOT / "scripts").glob("*.py")], "the scripts and tests")
        for sha in re.findall(r"\b[0-9a-f]{40}\b", f.read_text(encoding="utf-8"))
    }
    assert named, "the control: the tests name full commit ids"
    for sha in sorted(named - DATA_IDS):
        ours = subprocess.run([*git, "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True).returncode == 0
        assert ours, f"{sha[:12]} is not in this branch's history, nor on the list of ids that are data"


DATA_IDS = frozenset(
    {
        "8cbd90df365d48940f6facb5ca669b4d3dd2bc3b",  # agentic-starter's pinned checklist: another repository's commit
        "05afeae9d99bf05d500c8aafd16b0b824036ca48",  # its scripts/governance.py at that commit: a file's blob id
    }
)
