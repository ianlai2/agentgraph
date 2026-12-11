## ADDED Requirements

### Requirement: The registry lock is the system's
The worktree registry SHALL be kept under a lock the operating system holds for one open file and frees when its holder dies; no lock SHALL be judged stale and broken, and the lock file SHALL never be deleted. Two holders in one process SHALL exclude each other, a subprocess started while the lock is held SHALL NOT keep it, and a wait that runs out SHALL name the holder's pid, whether it lives and the lock's age.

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

### Requirement: A forked child neither keeps the registry lock nor frees it
A child forked with no exec while the registry lock is held SHALL close the lock's descriptor at the fork and SHALL NOT unlock it, so the lock stays its holder's alone and is freed when the holder ends.

#### Scenario: A child forked with no exec
- **GIVEN** a holder that forked a child with no exec while holding the lock
- **WHEN** the child leaves the lock's `with` while the holder still holds it
- **THEN** the holder still holds the lock
- **AND WHEN** the holder is killed while the child runs on
- **THEN** the next waiter takes the lock
