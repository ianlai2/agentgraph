# Tasks

Each: a test seen failing first, the smallest change that passes, and a named mutant per guarantee.

## 1. The system's lock

- [x] 1.1 The race, reproduced on a script: `test_two_waiters_at_one_stale_lock_never_both_take_it` failed on the lock file ("both waiters hold the lock"); with the system's lock there is no stale lock to take, and the mutant `a-stale-lock-is-removed-and-taken` fails it.
- [x] 1.2 Two holders in one process exclude each other (`flock`, never `lockf`): `holders-in-one-process-share-the-lock` (POSIX), `the-lock-is-never-taken`.
- [x] 1.3 A killed holder (a real process) frees the lock for the next waiter, with no stale-breaking step: `a-lock-is-a-file-that-must-not-exist`.
- [x] 1.4 A child started while the lock is held, outliving its holder, does not keep it: `a-child-keeps-the-lock-its-holder-took` (POSIX).
- [x] 1.5 The lock file is never deleted: `the-lock-file-is-deleted-on-release`; the stale-breaking code and its tests are gone, the AGENTS.md rule updated.
- [x] 1.6 The wait runs on the injected clock; a wait that runs out names the holder's pid, whether it lives and the lock's age, the pid outside the locked byte: `the-lock-wait-runs-on-the-real-clock`, `a-lock-wait-that-runs-out-names-no-holder`, `a-lock-wait-reads-every-holder-as-exited`, `the-pid-sits-under-the-locked-byte` (Windows).
- [x] 1.7 The upgrade: a new lock file name; an old-style lock naming a live process is refused by name: `an-old-holder-is-not-refused`; in the migration note.

## 2. Codex round 17 (read 2e624b9..fe6f37a)

- [x] 2.1 Row 4: a child forked with no exec closes the lock's descriptor at the fork and never unlocks it (an at-fork hook; why in `design.md`): `test_a_child_forked_while_the_lock_is_held_does_not_keep_it`, `test_a_forked_child_leaving_the_lock_never_frees_its_holders_lock`; mutants `a-forked-child-keeps-the-lock`, `a-forked-child-leaving-the-lock-unlocks-it`, `a-forked-child-unlocks-instead-of-closing` (POSIX).
- [x] 2.2 Row 1: the killed-holder tests kill the pid the lock names and check that process gone before the next waiter; the reverse, a process between the test and the holder (as a launcher is) killed while the holder lives, leaves the lock held: `test_a_killed_process_the_lock_does_not_name_leaves_it_held`, mutant `a-waiter-takes-a-lock-whose-holder-lives`.
- [x] 2.3 Item 5 (steering): each portable lock mutant also runs on the Windows leg (`-on-windows`), with `the-windows-lock-is-never-taken` for the `msvcrt` code and `a-child-keeps-the-lock-its-holder-took-on-windows`, proven on the descriptor's inheritable flag; not twinned, with why, in `notes.md`.

## 3. The harness sweep and codex round 18, row 5

- [x] 3.1 A mutant counts only when its target fails in its own call by an assertion, `pytest.fail` or `pytest.raises`, or an expected type with a reason; never a name, import, syntax, attribute or timeout error, a set-up error or a run with no record: `test_a_mutant_counts_only_when_its_target_fails_by_an_assertion`, `test_no_mutant_expects_a_name_import_syntax_or_attribute_error`; the harness's own mutants.
- [x] 3.2 The target first passes unchanged, alone, in the mutant's own copy, with a temporary directory of its own: `test_the_target_must_pass_unchanged_in_the_mutants_own_copy`.
- [x] 3.3 Row 5: the forked-child test asserts the next waiter's state within scripted steps.
- [x] 3.4 Every mutant re-run; each that no longer counts is fixed or given its expected type with a reason (the list of those not yet fixed, kept until 3.6, is gone); the Windows list was reported on this head's run and is enforced from 3.7.
- [x] 3.5 Each run's temporary directory sits in the system's, no deeper than a plain run's but for its own name, and is removed after the run: `test_each_run_has_a_short_temp_folder_of_its_own_removed_after_it`, harness mutants `a-runs-temp-folder-lengthens-every-path`, `a-runs-temp-folder-is-shared`, `a-runs-temp-folder-is-left-behind`.
- [x] 3.6 No mutant stays listed as not counting: each of the 16 Linux ones and the 5 the Windows leg reported is made to count (its edit no longer crashes the code before the guarantee is tested, its test asserts the state, or the symptom it names is the defect's own); `UNCOUNTED` is gone.
- [x] 3.7 The Windows leg fails the job on a mutant that survives or does not count, as Linux does; report-only ends: `test_every_leg_fails_the_run_on_a_mutant_that_does_not_count`, harness mutants `the-windows-leg-counts-what-it-should-not`, `the-windows-leg-runs-a-target-that-failed-unchanged`.
- [x] 3.8 A renewal's deadline is scripted in its test, so its mutant dies with no real wait (`Limits.deadline`, default `asyncio.wait_for`), and the one-failed-renewal test tells a cancel by the heartbeat from its own: `test_a_renewal_that_never_returns_cancels_the_runner_when_the_lease_runs_out`, `test_one_failed_renewal_while_the_lease_is_still_valid_does_not_cancel`, mutant `a-failed-renewal-stops-the-runner-and-still-counts`.
- [x] 3.9 F72: a mutant not killed leaves its target's whole output (a passing test's printed lines and log included) and exit status in `--evidence DIR`; check.sh passes `PROVE_EVIDENCE` on, and the graph and vendored jobs upload it as an artifact when they fail: `test_a_mutant_not_killed_leaves_its_targets_output_and_exit_status`, harness mutants `a-survivor-leaves-no-evidence`, `a-mutant-not-counted-leaves-no-evidence`, `a-passing-tests-output-is-not-kept`, `the-evidence-has-no-exit-status`; `tests/repo/test_mutant_evidence.py` and its workflow mutants.
- [x] 3.10 Audit, 1: a kill counts only when its failing call sat idle (wall time less CPU) no more than 5 s, half the 10 s event-wait floor, beyond the same test's unchanged pass, or under four times its extra CPU, unless the mutant states why it must wait (`waits`, named in the PR body): `test_a_kill_that_follows_a_wait_running_out_does_not_count`, mutants `a-kill-after-a-wait-runs-out-counts`, `a-stated-wait-is-not-heard` and `a-kill-that-worked-longer-does-not-count`. Six kills now land on a state (lost lease, the run wall clock twice, the token-budget retries, the output cap, the mid-job GPU budget); seven real-process kills state their wait.
- [x] 3.11 Codex's whole-PR read, row 1.2: a graph with no verifier ends `ungated`, never `done` (`test_a_graph_without_a_verifier_ends_ungated_never_done`, mutant `a-graph-with-no-verifier-ends-done`); the demo, the README example, verify-graph's scripted run and the dogfood rehearsal now say so.
- [x] 3.12 Whole-PR read, row 1.3: on Windows each file of a checkout is opened itself (never what a link names), checked through that handle to be a plain file with one name, and its read-only attribute changed through the same handle (`test_a_windows_file_swapped_mid_walk_is_never_changed_through_it`, Windows mutant `windows-read-only-changed-by-name`).
- [x] 3.13 Whole-PR read, row 2.1: the gate-reads audit records every path a child is given (its working folder, `git -C` folders and each path argument, absolute in either form or relative to the working folder), not only the working folder (`test_a_path_given_to_a_child_is_found_in_either_form_of_a_process_event`, mutant `the-gate-audit-skips-a-childs-path-arguments`)

## 4. Codex round 18, rows 1 to 4, as the owner decided

- [x] 4.1 The guarantee for children is narrowed to what is proven: a started subprocess never keeps the lock; the at-fork cleanup stays as best effort, with both windows (a fork from another thread between opening a handle and listing it, and between unlisting it and closing it) named in the spec, the docstrings and the upgrade note.
- [x] 4.2 Product code under `graph/agentgraph` does not fork without exec: `test_product_code_never_forks_without_exec`, its fixtures in `test_the_fork_rule_finds_each_way_to_fork`, mutants `the-fork-rule-misses-an-alias`, `the-fork-rule-misses-multiprocessing`, `product-code-forks`; what it cannot see is stated with it.
- [x] 4.3 The real-clock rule is unchanged; a helper called through a module's attribute and a passed-on `**` with the clock removed are stated as its limits, in its docstring, these notes and the AGENTS row.
