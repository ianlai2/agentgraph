## ADDED Requirements

### Requirement: A run has a wall clock of its own
Each run MAY be given a wall clock for the whole run (`Limits.max_run_seconds`), measured from when it started. It SHALL be checked before every call, so no call starts once it is spent, and by the watchdog, which SHALL stop a call in flight when it runs out. A run past it SHALL end `timed_out`, with the limit named in its result. Unset, no run SHALL be ended by it.

#### Scenario: A call in flight when the wall clock runs out
- **GIVEN** a run with a 60 s wall clock and a call still working
- **WHEN** 61 s have passed since the run started
- **THEN** the call is stopped and the run ends `timed_out`, its result naming the 60 s wall clock

#### Scenario: No call after the wall clock
- **GIVEN** a run past its wall clock with a message waiting
- **WHEN** a worker claims the message
- **THEN** no runner is invoked, no call is counted, and the run ends `timed_out`
