# Design

## The lock: `flock`/`msvcrt.locking`, not a SQLite file

Steering offered two: the system's lock on a file (`flock` on POSIX, `msvcrt.locking` on Windows), or a small SQLite file held in an exclusive transaction. This change takes the first.

- SQLite's locks on POSIX are `fcntl` record locks, which belong to the process: two connections in one process are kept apart only by SQLite's own table of open files, and any other descriptor of that file closed anywhere in the process drops all of the process's locks on it. The timeout diagnostic reads the lock file to name the holder; on a SQLite lock that read would have to go to a second file, and any stray read of the database file would release the lock.
- `flock` locks one open file: two holders in one process (two threads, each with its own `os.open`) exclude each other, as steering's first condition asks. `msvcrt.locking` locks a byte range for one handle, which also excludes a second handle in the same process.
- The descriptor is opened by `os.open`, not inheritable (PEP 446). A child started with `close_fds=False` while the lock is held therefore does not get it. Had it been inherited, a `flock` lock would live on in the child after its holder died, since the lock belongs to the open file and not the process.
- Platform code: two functions per system, about 25 lines, typed for both systems.

## The pid and the locked byte

Windows byte-range locks are mandatory: another handle cannot read a locked range. The holder locks one byte at 1 MiB (`_LOCK_AT`) and writes its pid, fixed-width, at offset 0, so a waiter can always read who holds it. The file is never truncated or deleted. On POSIX `flock` is advisory and covers the whole file; the same layout is used.

## The wait

`_locked(path, wait, clock, sleep)`: a non-blocking attempt, then `sleep(0.01)` on the injected sleep until `clock()` says `wait` has passed. The error names the holder (`_held_by`). Tests drive it on a scripted clock; only the tests that kill a real holder wait, capped at 10 s, for the system to free the lock.

## The upgrade

The new lock file has a new name, so a new agentgraph and an older one never share a lock file and would not exclude each other. At each take, a `<file>.lock` naming a live pid is refused with that pid; the migration note says to stop every run before upgrading. One naming a dead pid is a leftover and is left as it is.

## A forked child (codex round 17, row 4)

"Not inherited" held across an exec, not across a plain fork: a child forked with no exec shares the holder's open file, and with it the `flock` lock, which then lived on after its holder died; and a forked child that left the lock's `with` by unwinding unlocked that shared open file, freeing its holder's lock while the holder was still inside it: two holders. Of steering's two options this change takes the at-fork hook: `os.register_at_fork(after_in_child=...)` closes, in the child, every descriptor this process holds the lock through, and never unlocks it; the release in the child's `with` then does nothing, since its descriptor is no longer the process's. A build rule against `os.fork` and the fork start method would cover agentgraph's own code only, and agentgraph is vendored into programs that may fork (multiprocessing's default start method on Linux before Python 3.14 is fork) from any thread; the hook covers every fork in the process. Windows has no fork.

## After codex round 18: what is guaranteed for children

Codex round 18 found two windows the at-fork hook cannot close: a fork from another thread between `_locked` opening its handle and listing it, and between unlisting it and closing it; a child forked there holds a handle the hook does not know. The owner decided not to change the hook further. The guarantee is narrowed to what is proven: a started subprocess (a fork followed by an exec) never keeps the lock. The hook stays, as best effort, with both windows named in its docstring, the spec and the upgrade note. The class is closed by a rule instead: product code under `graph/agentgraph` does not fork without exec (`os.fork`, `os.forkpty`, `pty.fork`, `multiprocessing`, a process pool), `test_product_code_never_forks_without_exec`, proven on fixtures and on mutants of the rule and of product code. What the rule cannot see: a dependency that forks (there is none at runtime, stdlib only), a program that vendors the graph and forks itself, and a fork reached by a name built at run time.
