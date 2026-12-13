"""Checklist item 35 for the judging scripts and their tests: a mutant counts as caught only when its target
test passes unchanged in the mutant's own copy of the repository and the mutant makes that test fail by an
assertion (or `pytest.raises` / `pytest.fail`, or an exception the mutant names as expected), never by a name,
import or syntax error, a set-up error or a wait that runs out. The harness that decides this is itself under
test (tests/repo/test_prove_judges.py).

    python3 scripts/prove_judges.py              # every mutant; exit 1 if any is not caught by those rules
    python3 scripts/prove_judges.py --only NAME  # some of them

Each mutant runs in a copy of the tracked files of the working tree, in a temporary folder of its own removed
after it. A mutant whose anchor is not in its file exactly once fails, as does a target that fails unchanged.
What it cannot observe: a test that passes for a reason other than the one its name gives.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 300  # seconds for one pytest run; a run that reaches it counts as not caught
COUNTED = frozenset({"AssertionError", "Failed"})  # an assertion, pytest.fail, or pytest.raises not raising
NEVER = frozenset({"NameError", "ImportError", "ModuleNotFoundError", "SyntaxError", "AttributeError"})


@dataclass(frozen=True)
class Mutant:
    name: str
    target: str  # a pytest node id, relative to the repository's root
    edits: list[tuple[str, str, str]]  # (file, old, new): old must be in the file exactly once
    expect: frozenset[str] = field(default_factory=frozenset)  # exception types that also count


CR, CPB, CPT, CC = "scripts/check_report.py", "scripts/check_pr_body.py", "scripts/check_public_text.py", "scripts/check_claims.py"
GUARD = "tests/repo/test_report_from_base.py"
TPL = ".github/pull_request_template.md"
MUTANTS = [
    # the other vendor's whole read of PR 11: one or more mutants per row
    Mutant(
        "row1-minimum-steps-not-compared",
        "tests/repo/test_check_report.py::test_a_head_ci_without_the_judges_minimum_backs_no_ready",
        [(CR, 'if [_plain_step(s) for s in got["steps"]] != want["steps"]:', "if False:")],
    ),
    Mutant(
        "row1-workflow-keys-not-read",
        "tests/repo/test_check_report.py::test_a_head_ci_without_the_judges_minimum_backs_no_ready",
        [(CR, "for k in sorted(top - WORKFLOW_KEYS)]", "for k in sorted(set())]")],
    ),
    Mutant(
        "row1-job-list-without-the-minimum",
        "tests/repo/test_check_report.py::test_the_minimum_is_this_branchs_whole_ci_and_the_job_list_holds_it",
        [(CR, "if short := minimum_problems(res.stdout, minimum):", "if short := minimum_problems(res.stdout, {}):")],
    ),
    Mutant(
        "row1-claims-without-the-minimum",
        "tests/repo/test_claims.py::test_a_claim_on_a_run_whose_ci_is_below_the_judges_minimum_fails",
        [(CR, "if short := minimum_problems(res.stdout, minimum):", "if short := minimum_problems(res.stdout, {}):"),
         ("tests/repo/test_claims.py", 'raise cc.check_report.WorkflowError(f"below the judge\'s minimum: {short}")', "pass")],
    ),
    Mutant(
        "row2-unread-step-line-passed-over",
        "tests/repo/test_check_report.py::test_anything_under_steps_the_reader_does_not_understand_is_an_error",
        [(CR, 'raise WorkflowError(f"{where}: a line under steps this reader does not read: {body!r}")', "pass")],
    ),
    Mutant(
        "row3-step-keys-not-listed",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(GUARD, "            if set(s) - STEP_KEYS:", "            if False:")],
    ),
    Mutant(
        "row3-env-values-not-listed",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(GUARD, "any(ENV.get(k) != v for k, v in env.items())", "False")],
    ),
    Mutant(
        "row4-exit-codes-discarded",
        f"{GUARD}::test_the_execution_proof_fails_when_a_judge_runs_the_heads_script",
        [(GUARD, "if r.returncode != 0 or said is None or said not in r.stdout + r.stderr:", "if False:")],
    ),
    Mutant(
        "row5-claims-read-a-stack-commit",
        "tests/repo/test_claims.py::test_no_repo_test_reads_a_commit_outside_this_branch",
        [("tests/repo/test_claims.py", 'SHA = "d52188d" + "0" * 33', 'SHA = "d52188d' + '655866da6003e10ccbe72bf0a60838a51"')],
    ),
    Mutant(
        "row6-public-text-takes-plus-plus-for-a-header",
        "tests/repo/test_public_text.py::test_an_added_line_that_looks_like_a_file_header_is_still_read",
        [(CPT, "out.append((path, line, raw[1:]))", 'None if raw.startswith("+++ ") else out.append((path, line, raw[1:]))')],
    ),
    Mutant(
        "row6-claims-take-plus-plus-for-a-header",
        "tests/repo/test_claims.py::test_an_added_line_that_looks_like_a_file_header_hides_no_claim",
        [(CPT, "out.append((path, line, raw[1:]))", 'None if raw.startswith("+++ ") else out.append((path, line, raw[1:]))')],
    ),
    Mutant(
        "row7-checklist-read-with-comments",
        "tests/repo/test_pr_body.py::test_checklist_answers_hidden_in_a_comment_do_not_count",
        [(CPB, '    body = re.sub(r"<!--.*?(?:-->|\\Z)", "", body, flags=re.S)  # row 7', "    pass  # row 7")],
    ),
    Mutant(
        "row7-verdict-read-with-comments",
        "tests/repo/test_check_report.py::test_a_verdict_hidden_in_a_comment_does_not_count",
        [(CR, '    return re.sub(r"<!--.*?(?:-->|\\Z)", "", body, flags=re.S)', "    return body")],
    ),
    Mutant(
        "row8-empty-inventory-passes",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(GUARD, "if not jobs or not all(isinstance(j, dict) and j.get(\"steps\") for j in jobs.values()):", "if False:"),
         (GUARD, "if sorted(runs) != sorted(RUNS):", "if False:")],
    ),
    Mutant(
        "item35-template-item-reworded",
        "tests/repo/test_pr_body.py::test_the_checklist_is_the_canonical_copy_word_for_word",
        [(TPL, "- A mutant counts as caught only when", "- A mutant counts as killed only when")],
    ),
]


def _copy(dest: Path, root: Path) -> None:
    files = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True).stdout
    for name in filter(None, files.decode("utf-8").split("\0")):
        src = root / name
        if src.is_file():
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / name)
    subprocess.run(["git", "init", "-q", str(dest)], check=True)  # some tests read git; history comes below
    subprocess.run(["git", "-C", str(dest), "fetch", "-q", str(root), "HEAD"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(dest), "update-ref", "HEAD", "FETCH_HEAD"], check=True)
    # every branch's history too, as CI's full-depth checkout has it
    subprocess.run(["git", "-C", str(dest), "fetch", "-q", str(root), "+refs/heads/*:refs/remotes/src/*"], capture_output=True)


def _run(copy: Path, target: str) -> tuple[int | None, list[tuple[str, str]]]:
    """pytest on the target: its exit status (None on a timeout) and each (kind, exception type) it recorded."""
    xml = copy / ".prove-judges.xml"
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", target, f"--junitxml={xml}"]
    try:
        # no bytecode is written: an edit that keeps a file's size and second could run the unchanged copy's
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        rc: int | None = subprocess.run(cmd, cwd=copy, env=env, capture_output=True, text=True, timeout=TIMEOUT).returncode
    except subprocess.TimeoutExpired:
        return None, []
    if not xml.exists():
        return rc, [("error", "no record")]
    found = []
    for case in ET.parse(xml).getroot().iter("testcase"):
        for kind in ("failure", "error"):
            for el in case.iter(kind):
                last = (el.text or "").strip().splitlines()[-1:] or [""]
                found.append((kind, last[0].rsplit(": ", 1)[-1].strip()))
    return rc, found


def prove(m: Mutant, root: Path = ROOT) -> str:
    """'killed', or why the mutant does not count."""
    with tempfile.TemporaryDirectory(prefix="pj-") as tmp:
        copy = Path(tmp)
        _copy(copy, root)
        rc, _ = _run(copy, m.target)
        if rc != 0:
            return f"the target does not pass unchanged (exit {rc})"
        for file, old, new in m.edits:
            path = copy / file
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                return f"its anchor is in {file} {text.count(old)} times, not once"
            path.write_text(text.replace(old, new), encoding="utf-8")
        rc, found = _run(copy, m.target)
        if rc is None:
            return "a wait ran out"
        if rc == 0:
            return "survived"
        if rc != 1 or not found or any(kind == "error" for kind, _ in found):
            return f"not by a test's failure (exit {rc}, {found[:3]})"
        bad = [t for _, t in found if t in NEVER or t not in COUNTED | m.expect]
        return f"failed by {bad[0]}, not an assertion" if bad else "killed"


def main(argv: list[str]) -> int:
    only = set(argv[argv.index("--only") + 1 :]) if "--only" in argv else None
    chosen = [m for m in MUTANTS if only is None or m.name in only]
    if not chosen or (only and only - {m.name for m in chosen}):
        print(f"prove-judges: no mutant named {sorted((only or set()) - {m.name for m in chosen})}", file=sys.stderr)
        return 1
    results = {m.name: prove(m) for m in chosen}
    for name, how in results.items():
        print(f"| {name} | {how} |")
    caught = sum(how == "killed" for how in results.values())
    print(f"prove-judges: {caught} of {len(results)} mutants killed")
    return 0 if caught == len(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
