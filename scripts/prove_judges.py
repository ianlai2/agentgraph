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
    # The other vendor's third read of PR 11, row 5: a mutant never edits its target's own test file. One that
    # edits another test file changes that test as the input its target reads (a meta-test), and says here what
    # the kill then proves; every other mutant edits the code its target judges.
    proves: str = ""


CR, CPB, CPT, CC = "scripts/check_report.py", "scripts/check_pr_body.py", "scripts/check_public_text.py", "scripts/check_claims.py"
GUARD = "tests/repo/test_report_from_base.py"
RG = "tests/repo/report_guard.py"  # the guard and its execution proof, which GUARD tests
TPL = ".github/pull_request_template.md"
PJ, INV, CAN = "scripts/prove_judges.py", "tests/repo/inventory.py", "scripts/check_canonical.py"
LW, CONF = "scripts/lint_workflows.py", "tests/repo/conftest.py"
TCR, TPT = "tests/repo/test_check_report.py", "tests/repo/test_public_text.py"
TPJ = "tests/repo/test_prove_judges.py"
MUTANTS = [
    # the other vendor's whole read of PR 11: one or more mutants per row
    Mutant(
        "row1-minimum-jobs-not-compared",
        "tests/repo/test_check_report.py::test_a_head_ci_without_the_judges_minimum_backs_no_ready",
        [(CR, "        elif got != want:", "        elif False:")],
    ),
    Mutant(
        "row1-workflow-keys-not-read",
        "tests/repo/test_check_report.py::test_a_head_ci_without_the_judges_minimum_backs_no_ready",
        [(CR, "for k in sorted(set(tree) - WORKFLOW_KEYS)]", "for k in sorted(set())]")],
    ),
    Mutant(
        "row1-job-list-without-the-minimum",
        "tests/repo/test_check_report.py::test_the_minimum_is_this_branchs_whole_ci_and_the_job_list_holds_it",
        [(CR, "if short := minimum_problems(res.stdout, minimum):", "if short := minimum_problems(res.stdout, {}):")],
    ),
    Mutant(
        "row2-unread-step-line-passed-over",
        "tests/repo/test_check_report.py::test_anything_under_steps_the_reader_does_not_understand_is_an_error",
        [(CR, 'raise WorkflowError(f"{where}: a line under steps this reader does not read: {body!r}")', "pass")],
    ),
    Mutant(
        "row3-step-keys-not-listed",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(RG, "            if set(s) - STEP_KEYS:", "            if False:")],
    ),
    Mutant(
        "row3-env-values-not-listed",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(RG, "any(ENV.get(k) != v for k, v in env.items())", "False")],
    ),
    Mutant(
        "row4-exit-codes-discarded",
        f"{GUARD}::test_the_execution_proof_fails_when_a_judge_runs_the_heads_script",
        [(RG, "if r.returncode != 0 or said is None or said not in r.stdout + r.stderr:", "if False:")],
    ),
    Mutant(
        "row5-claims-read-a-stack-commit",  # PR 10's head: the stack commit this branch does not merge
        "tests/repo/test_claims.py::test_no_repo_test_reads_a_commit_outside_this_branch",
        [(CC, "\nHARNESS_LINE = re.compile(", "\n# e666957" + "b485cb3c5a32bf46c64d84e060fbe398a\nHARNESS_LINE = re.compile(")],
    ),
    Mutant(
        "row6-public-text-takes-plus-plus-for-a-header",
        "tests/repo/test_public_text.py::test_an_added_line_that_looks_like_a_file_header_is_still_read",
        [(CPT, "out.append((path, line, raw[1:]))", 'None if raw.startswith("+++ ") else out.append((path, line, raw[1:]))')],
    ),
    Mutant(
        "row7-checklist-read-with-comments",
        "tests/repo/test_pr_body.py::test_checklist_answers_hidden_in_a_comment_do_not_count",
        [(CPB, '    return re.sub(r"<!--.*?(?:-->|\\Z)", "", body, flags=re.S)', "    return body")],
    ),
    Mutant(
        "row7-verdict-read-with-comments",
        "tests/repo/test_check_report.py::test_a_verdict_hidden_in_a_comment_does_not_count",
        [(CR, '    return re.sub(r"<!--.*?(?:-->|\\Z)", "", body, flags=re.S)', "    return body")],
    ),
    Mutant(
        "row8-empty-inventory-passes",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(RG, "if not jobs or not all(isinstance(j, dict) and j.get(\"steps\") for j in jobs.values()):", "if False:"),
         (RG, "if sorted(runs) != sorted(RUNS):", "if False:")],
    ),
    Mutant(
        "item35-template-item-reworded",
        "tests/repo/test_pr_body.py::test_the_checklist_is_the_canonical_copy_word_for_word",
        [(TPL, "- A mutant counts as caught only when", "- A mutant counts as killed only when")],
    ),
    # the other vendor's second read of PR 11 (comment 7664347290): one or more mutants per row and class
    Mutant(
        "classA-unread-line-passed-over",
        f"{TCR}::test_a_workflow_written_another_way_is_read_as_yaml_reads_it_or_refused",
        [(CR, 'raise WorkflowError(f"line {n}: not an unquoted `key:` or `key: value` line: {s!r}")', "lines.i += 1\n            continue")],
    ),
    Mutant(
        "classA-characters-not-checked",
        f"{TCR}::test_a_workflow_written_another_way_is_read_as_yaml_reads_it_or_refused",
        [(CR, 'if bad := re.search(r"[^\\n\\x20-\\x7e]", text):', 'if bad := re.search(r"[^\\s\\S]", text):')],
    ),
    Mutant(
        "classA-typed-values-read-as-text",
        f"{TCR}::test_a_workflow_written_another_way_is_read_as_yaml_reads_it_or_refused",
        [(CR, "    if _YAML_TYPED.fullmatch(s):\n        raise", "    if False:\n        raise")],
    ),
    Mutant(
        "row5-changes-exempt-by-name",
        f"{TCR}::test_a_job_named_changes_is_required_unless_it_is_a_known_earlier_one",
        [(CR, 'if job_id == "changes" and hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() in KNOWN_CHANGES', 'if job_id == "changes"')],
    ),
    Mutant(
        "row1-judging-changes-ignored",
        f"{TCR}::test_a_pr_that_changes_what_judges_it_is_never_ready_by_the_judge_alone",
        [(CR, "    elif judging_changed:", "    elif False:")],
    ),
    Mutant(
        "row1-judging-inputs-only-the-scripts",
        f"{TCR}::test_a_pr_that_changes_what_judges_it_is_never_ready_by_the_judge_alone",
        [(CPB, "    return not not_judging(path)", '    return path.startswith("scripts/check_")')],
    ),
    Mutant(
        "row3-isolation-not-required",
        f"{TCR}::test_ready_needs_the_test_gates_isolation_evidence",
        [(CR, '    if state != "isolated":', "    if False:")],
    ),
    Mutant(
        "row3-a-record-outside-the-folder-counts",
        f"{TCR}::test_ready_needs_the_test_gates_isolation_evidence",
        [(CPB, ' if ".." not in r.split("/")]', "]")],
    ),
    Mutant(
        "row4-windows-leg-not-in-the-minimum",
        f"{TCR}::test_the_minimum_is_this_branchs_whole_ci_and_the_job_list_holds_it",
        [(CR, "'judges-windows': {", "'judges-windows-unused': {")],
    ),
    Mutant(
        "item30-run-not-linked",
        f"{TCR}::test_ready_needs_the_test_gates_isolation_evidence",
        [(CR, "        if not re.search(rf\"https://github", "        if False and re.search(rf\"https://github")],
    ),
    Mutant(
        "row1-npx-local-package-not-an-input",
        "tests/repo/test_pr_body.py::test_a_pr_that_changes_what_judges_it_names_each_change_under_its_heading",
        [(CPB, '    "static/": None,\n', '    "static/": None,\n    "node_modules/": None,\n')],
    ),
    Mutant(
        "row6-skipped-baseline-counts",
        "tests/repo/test_prove_judges.py::test_a_target_that_did_not_run_and_pass_unchanged_never_counts",
        # (an anchor in this file is split in two here, so that the code holds it once)
        [(PJ, "        if unrun" + ":", "        if False:")],
    ),
    Mutant(
        "row7-tracked-link-followed",
        "tests/repo/test_prove_judges.py::test_a_tracked_link_is_never_followed_or_copied",
        [(PJ, "        if meta.split()[0] not in " + "REGULAR or src.is_symlink():", "        if False:")],
    ),
    Mutant(
        "row8-public-text-quoted-path-kept",
        f"{TPT}::test_a_file_whose_name_git_quotes_is_read_by_its_real_name",
        [(CPT, 'shown = git_path(raw[4:].removesuffix("\\t"))', 'shown = raw[4:].removesuffix("\\t")')],
    ),
    Mutant(
        "row8-judging-names-quoted",
        f"{TCR}::test_a_pr_that_changes_what_judges_it_is_never_ready_by_the_judge_alone",
        [(CR, '["git", "diff", "--no-renames", "--name-only", "-z", judge, head]', '["git", "diff", "--no-renames", "--name-only", judge, head]')],
    ),
    Mutant(
        "classB-empty-list-passes",
        "tests/repo/test_inventory.py::test_an_empty_discovered_list_fails",
        [(INV, '    assert found, f"{what}: the list is empty, so a test over it would observe nothing"', "    pass")],
    ),
    Mutant(
        "classB-finder-blind",
        "tests/repo/test_inventory.py::test_the_finder_sees_a_listing_outside_the_helper",
        [(INV, "        if not inside:\n            out.append(node.lineno)", "        if False:\n            out.append(node.lineno)")],
    ),
    Mutant(
        "row9-openspec-listing-unguarded",
        "tests/repo/test_inventory.py::test_every_test_over_a_discovered_list_uses_the_helper",
        [(TPT, "    files = discovered(\n", "    files = list(\n"), (TPT, '        "the tracked files under openspec/",\n', "")],
        proves="the meta-test finds a real test, as written in this repository, that iterates a listing without the helper",
    ),
    Mutant(
        "item26-copy-not-pinned",
        "tests/repo/test_pr_body.py::test_the_live_check_fails_on_any_other_file",
        [(CAN, "    if blob_id(copy) != CANONICAL_BLOB:", "    if False:")],
    ),
    Mutant(
        "a-judge-starts-the-bare-bash",
        "tests/repo/test_inventory.py::test_no_judge_starts_bash_by_its_bare_name",
        [("tests/repo/test_ci_cost.py", '        [shutil.which("bash") or "bash", "-eo", "pipefail"', '        ["bash", "-eo", "pipefail"')],
        proves="the meta-test finds the bare bash test_ci_cost.py's decide step started before CI run 49503420169 showed it",
    ),
    Mutant(
        "proof-copies-not-pinned",
        "tests/repo/test_pr_body.py::test_the_proof_checker_and_its_spec_are_the_templates_files_at_the_pinned_commit",
        [(CAN, "        if path not in copies or blob_id(copies[path]) != blob:", "        if False:")],
    ),
    Mutant(
        "proof-spec-not-judging",
        "tests/repo/test_pr_body.py::test_what_is_not_a_judging_input_is_named_and_every_other_file_judges",
        [(CPB, "    if path == PROOF_SPEC:\n        return False\n", "")],
    ),
    Mutant(
        "skips-pass-the-run",
        "tests/repo/test_no_skips.py::test_a_skipped_or_expected_failure_fails_the_run",
        [("tests/repo/conftest.py", "        session.exitstatus = 1", "        pass")],
    ),
    # the other vendor's third read of PR 11
    Mutant(
        "classC-judging-by-a-list",
        "tests/repo/test_pr_body.py::test_what_is_not_a_judging_input_is_named_and_every_other_file_judges",
        [(CPB, "    return not not_judging(path)", "    return path.startswith(JUDGING_DIRS) or path in JUDGING_FILES")],
    ),
    Mutant(
        "classC-unclassified-file-passes",
        "tests/repo/test_pr_body.py::test_what_is_not_a_judging_input_is_named_and_every_other_file_judges",
        [(CPB, "        for f in unclassified or []\n", "        for f in []\n")],
    ),
    Mutant(
        "classC-copy-refuses-a-list-of-modes",
        f"{TPJ}::test_only_a_regular_tracked_file_is_copied",
        [(PJ, "        if meta.split()[0] not in " + "REGULAR or src.is_symlink():", "        if meta.split()[0] in " + '("120000",) or src.is_symlink():')],
    ),
    Mutant(
        "row2-any-record-counts",
        f"{TCR}::test_an_isolation_record_counts_only_when_it_is_whole_and_its_canaries_held",
        [(CPB, "        bad = {r: why for r in records if (why := record_problem(root / r, root))}", "        bad = {}")],
    ),
    Mutant(
        "row2-a-canary-need-not-hold",
        f"{TCR}::test_an_isolation_record_counts_only_when_it_is_whole_and_its_canaries_held",
        [(CPB, '        if c["ran"] is not True or c["held"] is not True:', '        if c["ran"] is not True:')],
    ),
    Mutant(
        "row3-linked-folder-followed",
        f"{TPJ}::test_a_file_under_a_folder_that_leads_outside_is_never_copied",
        [(PJ, "        if not src.resolve()." + "is_relative_to(real_root) or not src.is_file():", "        if not src.is_file():")],
    ),
    Mutant(
        "row4-review-not-checked",
        "tests/repo/test_pr_body.py::test_the_review_section_is_always_checked",
        [(CPB, "    out = review_problems(body, implementers, in_pr)\n", "    out = []\n")],
    ),
    Mutant(
        "row4-the-implementer-may-review",
        "tests/repo/test_pr_body.py::test_the_review_section_is_always_checked",
        [(CPB, "    elif named & (implementers or set()):", "    elif False:")],
    ),
    Mutant(
        "row4-ready-without-a-passing-read-of-the-head",
        f"{TCR}::test_ready_needs_a_passing_review_of_the_head_being_judged",
        [(CR, '    if got is None or verdict != "PASS" or head is None or read != head:', "    if got is None:")],
    ),
    Mutant(
        "row5-a-mutant-may-edit-its-target",
        f"{TPJ}::test_a_mutant_never_edits_its_targets_own_test_file",
        [(PJ, "        if (own.read_bytes() if own.is_file() else None) " + "!= before:", "        if False:")],
    ),
    Mutant(
        "row6-only-the-graph-log-read",
        "tests/repo/test_claims.py::test_a_mutant_count_is_read_from_the_lines_the_harness_prints",
        [(CC, '        for j in jobs:\n            if j.get("name") not in runs_it:', '        for j in [x for x in jobs if x.get("name") == "graph (ubuntu-latest)"]:\n            if j.get("name") not in runs_it:')],
    ),
    Mutant(
        "row6-legs-may-disagree",
        "tests/repo/test_claims.py::test_a_mutant_count_is_read_from_the_lines_the_harness_prints",
        [(CC, "        if len(printed := {x[0] for x in counts.values()}) > 1:", "        if len(printed := {x[0] for x in counts.values()}) > len(counts):")],
    ),
    Mutant(
        "row7-trigger-types-not-read",
        f"{GUARD}::test_each_rule_of_the_guard_fails_on_its_mutant",
        [(RG, '    if on != {"pull_request_target": {"types": TYPES}}:', '    if not isinstance(on, dict) or set(on) != {"pull_request_target"}:')],
    ),
    Mutant(
        "item23-environment-inherited",
        f"{TPJ}::test_the_target_runs_with_a_named_minimum_of_the_environment",
        [(PJ, "        env = {k: v for k, v in os.environ." + "items() if k.upper() in KEPT_ENV}", "        env = {**os.environ}")],
    ),
    # the adversarial self-read of PR 11 (same vendor): one mutant per finding fixed
    Mutant(
        "selfread-a-rename-hides-a-judging-input",
        f"{TCR}::test_a_pr_that_changes_what_judges_it_is_never_ready_by_the_judge_alone",
        [(CR, '["git", "diff", "--no-renames", "--name-only", "-z", judge, head]', '["git", "diff", "--name-only", "-z", judge, head]')],
    ),
    Mutant(
        "selfread-the-body-check-follows-renames",
        "tests/repo/test_pr_body.py::test_a_file_moved_out_of_what_judges_is_still_named",
        [(CPB, '["git", "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}"]', '["git", "diff", "--name-only", "-z", f"{base}...{head}"]')],
    ),
    Mutant(
        "selfread-a-second-verdict-line-passes",
        f"{TCR}::test_only_the_verdict_line_counts",
        [(CR, "    if (n := len(VERDICT_LIKE.findall(body))) > 1:", "    if (n := 0) > 1:")],
    ),
    Mutant(
        "selfread-the-last-verdict-wins",
        f"{TCR}::test_only_the_verdict_line_counts",
        [(CR, 'return len(verdicts) == 1 and len(VERDICT_LIKE.findall(body)) == 1 and verdicts[0].lower() == "yes"',
          'return bool(verdicts) and verdicts[-1].lower() == "yes"')],
    ),
    Mutant(
        "selfread-an-answer-given-twice",
        "tests/repo/test_pr_body.py::test_an_item_that_gives_its_answer_or_evidence_twice_fails",
        [(CPB, '    if any(keys.count(k) > 1 for k in ("answer", "evidence")):', "    if False:")],
    ),
    Mutant(
        "selfread-the-authors-not-read",
        "tests/repo/test_pr_body.py::test_the_implementer_is_read_from_the_authors_as_well_as_the_trailers",
        [(CPB, "    found: set[str] = set().union(*(vendors_named(p) for p in people))", "    found: set[str] = set()")],
    ),
    Mutant(
        "selfread-a-made-up-record-commit",
        f"{TCR}::test_an_isolation_record_counts_only_when_it_is_whole_and_its_canaries_held",
        [(CPB, '    if repo is not None and not _is_commit(data["commit"], repo):', "    if False:")],
    ),
    Mutant(
        "selfread-openspec-yaml-not-judging",
        "tests/repo/test_pr_body.py::test_what_is_not_a_judging_input_is_named_and_every_other_file_judges",
        [(CPB, '    "openspec/": (".md", "/.gitkeep"),', '    "openspec/": (".md", ".yaml", "/.gitkeep"),')],
    ),
    Mutant(
        "selfread-a-claim-with-no-result",
        "tests/repo/test_claims.py::test_a_claim_names_a_result_it_reads_and_every_claim_on_a_line_is_read",
        [(CC, "    if c.result is None:  # the adversarial self-read", "    if False:  # the adversarial self-read")],
    ),
    Mutant(
        "selfread-only-the-first-claim-on-a-line",
        "tests/repo/test_claims.py::test_a_claim_names_a_result_it_reads_and_every_claim_on_a_line_is_read",
        [(CC, "        found = list(CLAIM.finditer(line))", "        found = list(CLAIM.finditer(line))[:1]")],
    ),
    Mutant(
        "selfread-a-failed-harness-job-counts",
        "tests/repo/test_claims.py::test_a_mutant_count_is_backed_only_by_the_jobs_that_run_the_harness",
        [(CC, '    failed = sorted(n for n, got in logs.items() if got is None or got[1] != "success")', "    failed = []")],
    ),
    Mutant(
        "selfread-a-harness-job-need-not-print",
        "tests/repo/test_claims.py::test_a_mutant_count_is_backed_only_by_the_jobs_that_run_the_harness",
        [(CC, "        if silent := sorted(n for n, x in counts.items() if len(x) != 1):", "        if silent := []:")],
    ),
    Mutant(
        "selfread-a-dot-folder-is-a-home-name",
        "tests/repo/test_public_text.py::test_ordinary_text_passes",
        [(CPT, "(?!{PLACEHOLDER}\\b)[A-Za-z0-9_-][A-Za-z0-9._-]*\")),  # not a dot-folder", "(?!{PLACEHOLDER}\\b)[A-Za-z0-9._-]+\")),  # not a dot-folder")],
    ),
    Mutant(
        "selfread-the-first-line-names-the-type",
        "tests/repo/test_prove_judges.py::test_the_exception_type_is_read_from_pytests_own_crash_line",
        [(PJ, 'last = (el.text or "").strip().splitlines()[-' + '1:] or [""]', 'last = (el.text or "").strip().splitlines()[:1] or [""]')],
    ),
    Mutant(
        "selfread-any-gate-name-counts",
        "tests/repo/test_check_report.py::test_an_isolation_record_counts_only_when_it_is_whole_and_its_canaries_held",
        [(CPB, '    if repo is not None and data["gate"] not in gate_keys(repo):', "    if False:")],
    ),
    Mutant(
        "selfread-the-copy-names-its-source",
        "tests/repo/test_prove_judges.py::test_the_copys_git_never_names_where_it_was_copied_from",
        [(PJ, '    shutil.rmtree(dest / ".git" / "logs", ignore_errors=True)\n', "")],
    ),
    Mutant(
        "selfread-the-copy-keeps-fetch-head",
        "tests/repo/test_prove_judges.py::test_the_copys_git_never_names_where_it_was_copied_from",
        [(PJ, '    (dest / ".git" / "FETCH_HEAD").unlink(missing_ok=True)\n', "")],
    ),
    Mutant(
        "item16-the-report-check-passes-an-empty-body",
        "tests/repo/test_empty_input.py::test_every_check_fails_on_empty_input",
        [(CR, "    found = problems(body)\n    if not found and ready(body) and online", "    found = problems(body) if body.strip() else []\n    if not found and ready(body) and online")],
    ),
    Mutant(
        "selfread-the-gate-list-does-not-judge",
        "tests/repo/test_pr_body.py::test_every_path_a_judging_script_names_judges",
        [(CPB, "    if path == GATE_LIST:\n        return False\n", "")],
    ),
    Mutant(
        "graph-count-only-the-first-count-read",
        "tests/repo/test_claims.py::test_the_graph_harness_count_is_read_from_its_legs",
        [(CC, "in MUTANTS.findall(words))  # every count", "in MUTANTS.findall(words))[:1]  # every count")],
    ),
    Mutant(
        "stack-lines-split-as-python-splits-them",
        "tests/repo/test_public_text.py::test_a_moved_file_and_a_file_git_takes_for_binary_are_read",
        [(CPT, 'diff.removesuffix("\\n").split("\\n") if diff', "diff.splitlines() if diff")],
        frozenset({"ValueError"}),  # the crash the stack's PNG caused: a hunk's lines no longer add up
    ),
    Mutant(
        "stack-claims-diff-read-as-strict-utf8",
        "tests/repo/test_claims.py::test_a_claim_in_a_notes_file_git_takes_for_binary_or_moved_there_is_read",
        [(CC, '.stdout.decode("utf-8", errors="replace")  # fmt: skip', '.stdout.decode("utf-8")  # fmt: skip')],
        frozenset({"UnicodeDecodeError"}),
    ),
    Mutant(
        "a-tracked-link-stops-the-copy",
        "tests/repo/test_prove_judges.py::test_a_tracked_link_is_never_followed_or_copied",
        [(PJ, "        if meta.split()[0] == LINK:\n            continue\n", "")],
        expect=frozenset({"CopyError"}),  # the stack's symptom: the copy refused its generated skill links
    ),
    Mutant(
        "codepage-a-child-read-as-strict-utf8",
        "tests/repo/test_inventory.py::test_every_child_but_git_is_read_with_an_error_policy",
        [("tests/repo/test_empty_input.py", 'encoding="utf-8",\n                             errors="replace", timeout=120)', 'encoding="utf-8",\n                             timeout=120)')],
        proves="the guard finds the read that turned the Windows leg red on 60b476f, as it was written",
    ),
    Mutant(
        "graph-count-a-leg-that-left-mutants-counts",
        "tests/repo/test_claims.py::test_the_graph_harness_count_is_read_from_its_legs",
        [(CC, "        if any(not clean or k != n for x in lines.values() for k, n, clean in x):", "        if any(k != n for x in lines.values() for k, n, clean in x):")],
    ),
    Mutant(
        "graph-count-the-smallest-leg-backs",
        "tests/repo/test_claims.py::test_the_graph_harness_count_is_read_from_its_legs",
        [(CC, "        shown = max(every, key=lambda x: x[1])", "        shown = min(every, key=lambda x: x[1])")],
    ),
    Mutant(
        "graph-count-the-vendored-copy-not-read",
        "tests/repo/test_claims.py::test_the_graph_harness_count_is_read_from_its_legs",
        [(CC, 'GRAPH_HARNESS = re.compile(r"(?:^|[\\s/])scripts/', 'GRAPH_HARNESS = re.compile(r"(?:^|[\\s])graph/scripts/')],
    ),
    Mutant(
        "graph-count-every-harness-must-back",
        "tests/repo/test_claims.py::test_a_mutant_count_is_backed_only_by_the_jobs_that_run_the_harness",
        [(CC, "        elif all(why.values()):", "        elif any(why.values()):")],
    ),
    Mutant(
        "selfread-claims-skip-a-binary-file",
        "tests/repo/test_claims.py::test_a_claim_in_a_notes_file_git_takes_for_binary_or_moved_there_is_read",
        [(CC, '["git", "diff", "--text", "--no-renames", "--unified=0",', '["git", "diff", "--no-renames", "--unified=0",')],
    ),
    Mutant(
        "selfread-claims-follow-renames",
        "tests/repo/test_claims.py::test_a_claim_in_a_notes_file_git_takes_for_binary_or_moved_there_is_read",
        [(CC, '["git", "diff", "--text", "--no-renames", "--unified=0",', '["git", "diff", "--text", "--unified=0",')],
    ),
    Mutant(
        "selfread-public-text-skips-a-binary-file",
        f"{TPT}::test_a_moved_file_and_a_file_git_takes_for_binary_are_read",
        [(CPT, '["git", "diff", "--text", "--no-renames", "--unified=0",', '["git", "diff", "--no-renames", "--unified=0",')],
    ),
    Mutant(
        "selfread-public-text-follows-renames",
        f"{TPT}::test_a_moved_file_and_a_file_git_takes_for_binary_are_read",
        [(CPT, '["git", "diff", "--text", "--no-renames", "--unified=0",', '["git", "diff", "--text", "--unified=0",')],
    ),
    Mutant(
        "selfread-a-wsl-path-passes",
        f"{TPT}::test_each_kind_of_private_text_is_found",
        [(CPT, "(?:/mnt/[A-Za-z])?/Users/", "/Users/")],
    ),
    Mutant(
        "selfread-a-tilde-path-passes",
        f"{TPT}::test_each_kind_of_private_text_is_found",
        [(CPT, '    ("a local user path", re.compile(rf"(?<![\\w.~])~(?!{PLACEHOLDER}/)[A-Za-z][\\w.-]*/")),  # a tilde path: a user\'s home by name\n', "")],
    ),
    Mutant(
        "selfread-a-session-ended-early-passes",
        "tests/repo/test_no_skips.py::test_a_skipped_or_expected_failure_fails_the_run[a session ended early]",
        [(CONF, "    if (_SKIPPED or len(_RAN) < session.testscollected) and exitstatus == 0:", "    if _SKIPPED and exitstatus == 0:")],
    ),
    Mutant(
        "selfread-iglob-unseen",
        "tests/repo/test_inventory.py::test_the_finder_sees_each_listing_the_adversarial_read_found_unseen",
        [(INV, 'LISTINGS = frozenset({"glob", "iglob", ', 'LISTINGS = frozenset({"glob", ')],
    ),
    Mutant(
        "selfread-a-fallback-inside-the-helper",
        "tests/repo/test_inventory.py::test_the_finder_sees_each_listing_the_adversarial_read_found_unseen",
        [(INV, "not isinstance(up, (ast.stmt, ast.BoolOp, ast.IfExp)):", "not isinstance(up, ast.stmt):")],
    ),
    Mutant(
        "selfread-a-shard-name-in-quotes",
        "tests/repo/test_workflow_lint.py::test_each_rule_of_the_lint_fails_on_its_mutant[a run step names GRAPH_SHARD across a continued line or in quotes in job 'graph-slow']",
        [(LW, '            joined = re.sub(r"[\\"\'\\\\]", "", joined)\n', "")],
    ),
    Mutant(
        "selfread-a-shard-name-in-an-input",
        "tests/repo/test_workflow_lint.py::test_each_rule_of_the_lint_fails_on_its_mutant[a step's input names GRAPH_SHARD]",
        [(LW, 'out += [f"a step\'s input names {var} in job {job_id!r}: set it in an env" for var in SHARD_VARS if var in given]', "out += []")],
    ),
    Mutant(
        "selfread-the-target-keeps-the-users-home",
        f"{TPJ}::test_the_target_runs_with_a_named_minimum_of_the_environment",
        [(PJ, '        env |= {"HOME": str(home), "USERPROFILE": ' + 'str(home), "GIT_CONFIG_NOSYSTEM": "1"}',
          '        env |= {k: os.environ[k] for k in ("HOME", "USERPROFILE") if k in os.environ} | {"GIT_CONFIG_NOSYSTEM": "1"}')],
    ),
    Mutant(
        "item16-claims-pass-an-empty-body",
        "tests/repo/test_claims.py::test_an_empty_body_fails",
        [(CC, "    if not body.strip():  # checklist item 16", "    if False:  # checklist item 16")],
    ),
    Mutant(
        "item16-public-text-passes-an-empty-body",
        f"{TPT}::test_an_empty_body_fails",
        [(CPT, "    if not body.strip():  # checklist item 16", "    if False:  # checklist item 16")],
    ),
]


REGULAR = ("100644", "100755")  # the modes git gives a regular file
LINK = "120000"  # the mode git gives a link, which the copy leaves out
# Checklist item 23: the target runs with these variables only, what Python, git and a temp folder need on Linux
# and Windows; nothing else the harness inherited (a token) reaches it. Its home is an empty folder of its own and
# git reads no system configuration, so no credential helper or URL rewrite reaches it either (the adversarial
# self-read: HOME passed the user's git configuration)
KEPT_ENV = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
    "LC_CTYPE",
)


class CopyError(ValueError):
    """A tracked file the harness will not copy: a link or a submodule, which a copy would follow."""


def _copy(dest: Path, root: Path) -> None:
    """The tracked files, each a regular file copied as itself. The other vendor's second read of PR 11, row 7:
    a tracked link was followed out of the repository and its target copied in. A link in the index is now left
    out of the copy; a submodule, or a file the index calls regular that is a link on disk, stops the harness
    (no link is followed, none is copied)."""
    staged = subprocess.run(["git", "-C", str(root), "ls-files", "-s", "-z"], capture_output=True, check=True).stdout
    real_root = root.resolve()
    for entry in filter(None, staged.decode("utf-8").split("\0")):
        meta, name = entry.split("\t", 1)
        src = root / name
        # a link in the index is left out, never followed and never copied (the runner stack tracks its
        # generated skill links); a file the index calls regular that is a link on disk still stops the copy
        if meta.split()[0] == LINK:
            continue
        # class C of the third read: only the modes of a regular file are copied, never a list of modes refused
        if meta.split()[0] not in REGULAR or src.is_symlink():
            raise CopyError(f"{name} is not a regular tracked file (a link or submodule); the harness copies regular files only")
        # the third read, row 3: a folder on the way may be a link or a junction; the file must resolve inside
        if not src.resolve().is_relative_to(real_root) or not src.is_file():
            raise CopyError(f"{name} does not resolve to a file inside the repository; the harness copies none")
        (dest / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest / name, follow_symlinks=False)
    subprocess.run(["git", "init", "-q", str(dest)], check=True)  # some tests read git; history comes below
    subprocess.run(["git", "-C", str(dest), "fetch", "-q", str(root), "HEAD"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(dest), "update-ref", "HEAD", "FETCH_HEAD"], check=True)
    # every branch's history too, as CI's full-depth checkout has it
    subprocess.run(["git", "-C", str(dest), "fetch", "-q", str(root), "+refs/heads/*:refs/remotes/src/*"], capture_output=True)
    # the adversarial self-read, finding 14: FETCH_HEAD and the refs' logs name the path fetched from
    (dest / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
    shutil.rmtree(dest / ".git" / "logs", ignore_errors=True)


def _run(copy: Path, target: str) -> tuple[int | None, list[tuple[str, str]]]:
    """pytest on the target: its exit status (None on a timeout) and each (kind, exception type) it recorded,
    a skipped or expected-to-fail case recorded as ("skipped", its type) and each passing case as ("passed", "")."""
    xml = copy / ".prove-judges.xml"
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", target, f"--junitxml={xml}"]
    home = Path(tempfile.mkdtemp(prefix="pj-home-"))
    try:
        # no bytecode is written: an edit that keeps a file's size and second could run the unchanged copy's
        env = {k: v for k, v in os.environ.items() if k.upper() in KEPT_ENV} | {"PYTHONDONTWRITEBYTECODE": "1"}
        env |= {"HOME": str(home), "USERPROFILE": str(home), "GIT_CONFIG_NOSYSTEM": "1"}
        rc: int | None = subprocess.run(cmd, cwd=copy, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT).returncode
    except subprocess.TimeoutExpired:
        return None, []
    finally:
        shutil.rmtree(home, ignore_errors=True)
    if not xml.exists():
        return rc, [("error", "no record")]
    found = []
    for case in ET.parse(xml).getroot().iter("testcase"):
        before = len(found)
        for kind in ("failure", "error"):
            for el in case.iter(kind):
                last = (el.text or "").strip().splitlines()[-1:] or [""]
                found.append((kind, last[0].rsplit(": ", 1)[-1].strip()))
        found += [("skipped", el.get("type") or "") for el in case.iter("skipped")]
        if len(found) == before:
            found.append(("passed", ""))
    return rc, found


def prove(m: Mutant, root: Path = ROOT) -> str:
    """'killed', or why the mutant does not count."""
    with tempfile.TemporaryDirectory(prefix="pj-") as tmp:
        copy = Path(tmp)
        try:
            _copy(copy, root)
        except CopyError as e:
            return f"the repository was not copied: {e}"
        rc, base = _run(copy, m.target)
        if rc != 0:
            return f"the target does not pass unchanged (exit {rc})"
        # the other vendor's second read of PR 11, row 6 (item 35): a target that skipped unchanged never passed
        unrun = not any(kind == "passed" for kind, _ in base) or any(kind != "passed" for kind, _ in base)
        if unrun:
            return f"the target did not run and pass unchanged ({[k for k, _ in base][:5] or 'no test'})"
        own = copy / m.target.partition("::")[0]
        before = own.read_bytes() if own.is_file() else None
        for file, old, new in m.edits:
            path = copy / file
            text = path.read_text(encoding="utf-8")
            if text.count(old) != 1:
                return f"its anchor is in {file} {text.count(old)} times, not once"
            path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
        if (own.read_bytes() if own.is_file() else None) != before:  # the third read, row 5
            return f"it edits its target's own test file ({m.target.partition('::')[0]})"
        rc, found = _run(copy, m.target)
        if rc is None:
            return "a wait ran out"
        if rc == 0:
            return "survived"
        found = [f for f in found if f[0] != "passed"]
        if rc != 1 or not found or any(kind in ("error", "skipped") for kind, _ in found):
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
