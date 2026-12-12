# Proposal

## Why

The worktree registry is kept under a lock file taken with `O_EXCL` that names its holder's pid. A waiter that found the holder gone removed the lock by its path, not the lock it had inspected: two waiters at one stale lock could both inspect it, the second remove it and take the lock, and the first then remove the second's live lock and take it too (codex round 9's gap; reproduced on a script by `test_two_waiters_at_one_stale_lock_never_both_take_it`). No plain file operation removes a file only if it is the one inspected, so the race cannot be closed while a lock can be judged stale and broken (steering, after codex round 16).

## What Changes

- The registry lock is the system's: `flock` on POSIX, `msvcrt.locking` on Windows, on a lock file of a new name (`<file>.oslock`) that stays on disk. The system frees it when its holder dies, so nothing is ever judged stale and broken.
- The wait runs on an injected clock and sleep; a wait that runs out names the lock, the pid the holder wrote, whether it lives and the lock's age (G9's diagnostic, kept). The pid sits at the start of the file, outside the byte Windows locks.
- An old-style `<file>.lock` that names a live process is refused by name at start; one naming a dead process is left alone.
- The stale-breaking code (`_holder_gone`, the delete-pending wait) and its tests go.

## Impact

- `graph/agentgraph/runners/worktree.py` and its tests; the AGENTS.md rule on the registry lock.
- Upgrade: stop every run before upgrading; an older agentgraph does not see the new lock. Network filesystems are not supported for the lock (`flock` there is unreliable). A started subprocess never keeps the lock; a child forked with no exec has it closed at the fork as best effort only (not across a fork from another thread just as a lock's handle is opened or closed), so a program that vendors the graph should not fork while a run is in progress.
