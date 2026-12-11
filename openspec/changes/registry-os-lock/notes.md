# registry-os-lock notes

## Corrections log

| Id | Date | Where | Class | Fix |
|---|---|---|---|---|
| R1 | 2026-12-11 | CI run 48836277658 on db63317, graph (windows-latest): failed, `test_a_killed_holder_frees_the_lock_with_no_stale_lock_broken` | [windows-process-identity] (new): the test took `Popen.pid` for the process that holds the lock; on Windows a venv's `python.exe` is a launcher that starts the interpreter as a child, so the lock named another pid (`assert '2128' == '3512'`). Not re-run. The holder now prints its own pid and the tests use that. No rule yet catches a test that equates `Popen.pid` with the script's own pid; recorded under failures not yet prevented. |

## 2026-12-11 — the system's lock (Claude)

- Red first, on runner-hardening 2e624b9: `test_two_waiters_at_one_stale_lock_never_both_take_it` failed with "Failed: both waiters hold the lock: the first removed the second's live lock, not the stale one" (the second waiter scripted between the first's inspection and its removal).
- Red first, on 49f43b1 with the new tests: `test_two_holders_in_one_process_exclude_each_other` failed with `TypeError: _locked() got an unexpected keyword argument 'clock'`; the killed-holder, never-deleted, two-waiters and runs-out tests with `AttributeError` (no `LOCK_SUFFIX`); the old-style test with `TimeoutError` (the old lock waited 30 s on a live pid instead of refusing). `test_a_child_started_while_the_lock_is_held_does_not_keep_it` passed: the pid-file lock had no descriptor to inherit, so its mutant proves it.
- The design choice (`flock`/`msvcrt.locking` over a SQLite file) is in `design.md`.
- Mutants: the eleven named in `tasks.md`; `a-lock-release-refused-while-read-is-given-up` now proves `procs.remove_file`'s retry through the job record test, since the lock is no longer deleted. Gone with the stale-breaking code: `a-live-holders-lock-is-broken-by-age`, `a-lock-still-being-deleted-is-an-error`, and the tests `test_a_lock_is_broken_only_when_its_holder_is_gone`, `test_a_holder_releases_its_lock_while_another_reads_it`, `test_a_lock_still_being_deleted_is_waited_for_not_an_error`.
- What it does not cover: a network filesystem (stated in the migration note); a holder that hangs alive still holds the lock, and a waiter's error names it.
