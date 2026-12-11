## ADDED Requirements

### Requirement: The registry lock is the system's
The worktree registry SHALL be kept under a lock the operating system holds for one open file and frees when its holder dies; no lock SHALL be judged stale and broken, and the lock file SHALL never be deleted. Two holders in one process SHALL exclude each other, a child process SHALL NOT inherit the lock, and a wait that runs out SHALL name the holder's pid, whether it lives and the lock's age.

#### Scenario: Two waiters at a stale-looking lock
- **GIVEN** a lock held by a live holder whose file names a process that has exited
- **WHEN** another waiter tries to take it
- **THEN** its wait runs out naming the lock, and the lock file is still there

#### Scenario: A killed holder
- **GIVEN** a holder in its own process that started a child and was then killed
- **WHEN** the next waiter tries to take the lock while the child still runs
- **THEN** it takes the lock

#### Scenario: An agentgraph from before the system lock
- **GIVEN** an old-style lock file naming a live process
- **WHEN** the registry lock is taken
- **THEN** it is refused with an error naming that file and pid
