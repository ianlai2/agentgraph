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
