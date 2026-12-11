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
