"""Fail a test run that skips a test nobody declared may skip on this platform (C46).

A test that skips on Windows is a test Windows never ran, so a skip is a claim like any other: it is
declared here, with the platforms where it may happen. `scripts/check.sh` (and so CI) runs pytest with
`--strict-skips`; an undeclared skip then fails the run, naming the test and its reason.
"""

from __future__ import annotations

import sys

import pytest

# test (file::function; parameters ignored) -> platforms (sys.platform) where it may skip; "*" = any
EXPECTED: dict[str, set[str]] = {
    # gemini and opencode can't resume a session by id, so the resume case doesn't exist for them
    "tests/runners/test_containment.py::test_no_contained_runner_bypasses_its_sandbox_or_allows_unscoped_tools": {"*"},
    # the dogfood gate runs through sh
    "tests/runners/test_dogfood_graph.py::test_the_dogfood_graph_needs_a_clone": {"win32"},
    "tests/runners/test_dogfood_graph.py::test_rehearsal_of_the_dogfood_run": {"win32"},
    # POSIX file modes
    "tests/runners/test_env.py::test_the_token_file_is_private_from_the_moment_it_exists": {"win32"},
    # POSIX process groups; Windows has its own job-object tests
    "tests/runners/test_procs.py::test_the_group_is_signalled_only_while_its_leader_is_unreaped": {"win32"},
    "tests/runners/test_job.py::test_orphan_with_another_start_time_is_not_killed": {"win32", "darwin"},
    # fork: POSIX (registry-os-lock 2.1)
    "tests/runners/test_worktree.py::test_a_child_forked_while_the_lock_is_held_does_not_keep_it": {"win32"},
    "tests/runners/test_worktree.py::test_a_forked_child_leaving_the_lock_never_frees_its_holders_lock": {"win32"},
    # symlinks need privileges on Windows
    "tests/runners/test_worktree.py::test_a_file_swapped_for_a_link_mid_walk_is_never_changed_through_it": {"win32"},
    "tests/runners/test_worktree.py::test_a_windows_file_swapped_mid_walk_is_never_changed_through_it": {
        "linux",
        "darwin",
    },
    "tests/runners/test_handoff.py::test_the_handoff_refuses_a_git_symlink": {"win32"},
    "tests/runners/test_job.py::test_metrics_are_capped_redacted_and_read_only_from_a_regular_file": {"win32"},
    "tests/runners/test_job.py::test_metrics_are_never_read_through_a_hard_link_or_a_link_swapped_in_after_the_check": {
        "win32"
    },
    # the gate probe: the acceptance test of a POSIX backend (gate-isolation)
    "tests/runners/test_gate_probe.py::test_todays_gate_is_not_isolated_and_names_each_canary_it_reached": {"win32"},
    "tests/runners/test_gate_probe.py::test_a_backend_that_blocks_every_attempt_is_clean": {"win32"},
    "tests/runners/test_gate_probe.py::test_the_probe_records_the_kernel_release_it_ran_on": {"win32"},
    "tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary": {"win32"},
    "tests/runners/test_gate_probe.py::test_the_cache_judge_sees_a_rewrite_that_keeps_the_size_and_the_times": {
        "win32"
    },
    "tests/runners/test_gate_probe.py::test_a_cache_directory_the_judge_cannot_list_is_an_error_never_unchanged": {
        "win32"
    },
    "tests/runners/test_gate_probe.py::test_the_probe_of_a_cached_gate_watches_that_cache": {"win32"},
    "tests/runners/test_gate_probe.py::test_each_hole_a_backend_leaves_open_fails_the_probe": {"win32"},
    "tests/runners/test_gate_probe.py::test_a_missing_control_or_attempt_is_inconclusive_never_clean": {"win32"},
    "tests/runners/test_gate_probe.py::test_the_probe_plants_and_attacks_only_under_its_own_empty_root": {"win32"},
    "tests/runners/test_gate_probe.py::test_the_probe_reads_a_sandboxed_gates_control_log_before_the_copy_is_removed": {
        "win32"
    },
    "tests/runners/test_gate_probe.py::test_the_script_runs_the_packages_probe": {"win32"},
    "tests/runners/test_sandbox.py::test_gate_readiness_names_the_one_reason_a_gate_is_not_isolated_here": {"win32"},
    "tests/test_gate_e2e.py::test_the_leaking_engine_changes_only_the_network_flag": {"win32"},
    "tests/cli/test_commands.py::test_the_dry_run_and_gate_status_say_why_each_gate_is_not_isolated_and_start_no_container": {
        "win32"
    },
    "tests/cli/test_gate_cache.py::test_a_gate_cache_inside_the_repository_a_worktree_or_the_state_directory_is_refused_through_a_link_too": {
        "win32"
    },
    "tests/runners/test_gate_probe.py::test_a_cancelled_probe_stops_its_whole_tree_and_is_never_clean": {"win32"},
    "tests/runners/test_gate_probe.py::test_the_probe_is_clean_only_when_its_child_exits_0_and_names_nothing_it_reached": {
        "win32"
    },
    "tests/runners/test_handoff.py::test_the_kernel_probe_comes_from_the_trusted_package_never_a_planted_copy": {
        "win32"
    },
    "tests/runners/test_handoff.py::test_a_cancelled_run_or_a_lost_lease_stops_the_kernel_probe_and_leaves_no_descendant": {
        "win32"
    },
    "tests/runners/test_gate_probe.py::test_the_gate_runs_the_whole_probe_in_a_child_of_the_trusted_package": {"win32"},
    # junctions: Windows only
    "tests/runners/test_worktree.py::test_the_walk_never_enters_a_junction": {"linux", "darwin"},
    # process start times: Linux and Windows only; pidfds: Linux only
    "tests/runners/test_job.py::test_orphan_is_killed_before_the_retry_starts": {"darwin"},
    "tests/runners/test_job.py::test_windows_orphan_needs_its_creation_time": {"linux", "darwin"},
    "tests/runners/test_job.py::test_a_linux_orphan_leader_is_stopped_before_its_group_is_killed": {"win32", "darwin"},
}


def undeclared(skipped: list[tuple[str, str]], platform: str, expected: dict[str, set[str]] = EXPECTED) -> list[str]:
    """The skips in `skipped` ((nodeid, reason) pairs) that `expected` does not allow on `platform`."""
    bad = []
    for nodeid, reason in skipped:
        allowed = expected.get(nodeid.split("[", 1)[0], set())
        if "*" not in allowed and platform not in allowed:
            bad.append(f"{nodeid}: {reason}")
    return bad


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--strict-skips", action="store_true", help="fail on a skip not declared in tests/strict_skips.py")


_SKIPPED: list[tuple[str, str]] = []  # this process's skips; pytest runs one session per process


def _reason(report: pytest.TestReport | pytest.CollectReport) -> str:
    if xfail := getattr(report, "wasxfail", None):
        return f"xfail: {xfail}"
    longrepr = report.longrepr
    return longrepr[2] if isinstance(longrepr, tuple) else str(longrepr)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    # an xfail (failed as expected, or passed anyway) is a test allowed not to count: a skip by another name
    if report.skipped or hasattr(report, "wasxfail"):
        _SKIPPED.append((report.nodeid, _reason(report)))


def pytest_collectreport(report: pytest.CollectReport) -> None:
    # a module skipped while it is collected ran none of its tests
    if report.skipped:
        _SKIPPED.append((report.nodeid, _reason(report)))


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    if not session.config.getoption("--strict-skips"):
        return
    bad = undeclared(_SKIPPED, sys.platform)
    if bad:
        print("\nundeclared skips (declare them in tests/strict_skips.py, or make the test run here):", file=sys.stderr)
        for line in bad:
            print(f"  {line}", file=sys.stderr)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
