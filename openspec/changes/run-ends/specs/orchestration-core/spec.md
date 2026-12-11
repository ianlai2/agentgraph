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

### Requirement: A commit id is read one way
A commit id SHALL be a full 40-character lowercase hex string, read by one function in the gate path, and two ids SHALL match only when both are commit ids and equal: no prefix, other case or padding counts, so a handoff that names none refuses a `final`. Only `handoff` SHALL carry the commit a verifier checks: every verifier SHALL declare it, and any other input a verifier requires SHALL be checked for its declared fields only.

#### Scenario: Only a full commit id ties a verdict to the handoff
- **GIVEN** a handoff naming a full commit id and a passing verdict whose SHA is a prefix of it, another case of it, or it with a trailing newline
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end

#### Scenario: A verifier may require an input that carries no commit
- **GIVEN** a verifier that requires `handoff` and an `approval` artifact with no SHA, and a passing verdict for the handoff's commit
- **WHEN** the coordinator sends `final`
- **THEN** the run ends, unless the `final` leaves the approval without its declared fields

### Requirement: A finishing node may end a run as failed
A node that may finish a run SHALL be able to end it as failed by setting the action's `fail` to the reason; the run SHALL end `goal_failed` with that reason as its result, the action's artifacts applied, distinct from `done`, `failed`, `stalled`, `dead_lettered` and `timed_out`. `fail` SHALL be validated like `final`: a string, refused from a node that may not finish, and refused beside a `final`. As it claims no pass, it SHALL need no verdict.

#### Scenario: A finisher reports that the goal failed
- **GIVEN** a finishing node whose action writes a FAIL outcome artifact and sets `fail`
- **WHEN** the action is applied
- **THEN** the run ends `goal_failed` with the reason as its result, the artifact stored and the end in the event log

#### Scenario: A node that may not finish sets fail
- **GIVEN** a node that may not finish the run
- **WHEN** its action sets `fail`
- **THEN** the action is refused and the run does not end

## MODIFIED Requirements

### Requirement: Failed work is retried with backoff and then dead-lettered
When a runner fails, the messages SHALL be retried after a delay that doubles with each attempt, up to the lease length. After the maximum number of attempts, the messages SHALL be marked dead and kept with the last error. No message SHALL be claimed past the maximum: a lease that expires on the last attempt of a running run, because its worker stopped without reporting, SHALL be marked dead, not reclaimed. A retry SHALL be shown why the previous attempt at the same messages was rejected.

#### Scenario: Retry succeeds
- **GIVEN** a runner that fails once and then succeeds, and a maximum of 3 attempts
- **WHEN** a message is processed
- **THEN** it ends as done after 2 attempts, with no earlier retry than the backoff delay

#### Scenario: Retries exhausted
- **GIVEN** a runner that always fails, and a maximum of 2 attempts
- **WHEN** a message is processed
- **THEN** the message is marked dead with the error recorded, and no further attempt is made

#### Scenario: A retry is told why
- **GIVEN** an agent whose action was rejected because a message it sent lacked a required artifact
- **WHEN** the same messages are retried
- **THEN** the agent's input and prompt carry the rejection, naming the missing artifact

#### Scenario: The record keeps a long rejection whole
- **GIVEN** an agent whose action was rejected with a reason longer than the prompt's bound
- **WHEN** the call is recorded and the messages are retried
- **THEN** the run record holds the whole reason, redacted, and the retry prompt its first 500 characters and how many more there were

#### Scenario: A worker dies on the last attempt
- **GIVEN** a message whose worker stopped without reporting, on each of its attempts
- **WHEN** its lease expires on the last attempt
- **THEN** the message is dead, and no worker claims it again

#### Scenario: A paused run's last lease expires
- **GIVEN** a paused run whose last attempt's lease has expired
- **WHEN** another run's message is claimed, and later the run is resumed and claimed
- **THEN** the message stays leased while the run is paused, is dead after the resume, and the run ends `dead_lettered` like any run that went quiet with a message dead

### Requirement: An agent is never woken without the input it needs
A runner MAY declare the artifacts (and JSON fields) it needs. The orchestrator SHALL reject an action that messages such an agent while they are missing, naming what is missing, and SHALL NOT invoke the agent without them: its messages are dead-lettered at once, spending no call. A runner that finds its input missing SHALL fail as `precondition_missing`, which is never retried.

#### Scenario: Message to the verifier before any handoff
- **GIVEN** a verifier that needs a `handoff` artifact with `branch` and `sha`
- **WHEN** an agent messages the verifier without one, or with one that lacks `sha`
- **THEN** the action is rejected as `invalid_action` with an error naming the missing artifact or field, and the verifier is not invoked

#### Scenario: Verifier started without a handoff
- **GIVEN** a run whose entry is that verifier and no `handoff` artifact
- **WHEN** the verifier's message is claimed
- **THEN** the message is dead after one attempt with the reason, the run's call count stays 0, no run record is written, and the run ends `dead_lettered`, naming the verifier

#### Scenario: A role sees in full the artifacts its prompt names
- **GIVEN** an agent whose system prompt names artifacts as `handoff` and `verdict`, each shorter than the prompt's inline limit, and a board with those and others
- **WHEN** its prompt is rendered for a message that names none of them
- **THEN** `handoff` and `verdict` are inlined in full, and the other artifacts appear only in the index

#### Scenario: A named artifact past the inline limit is cut with a notice
- **GIVEN** an artifact longer than the prompt's inline limit, which a message or the agent's system prompt names and its node does not require
- **WHEN** the prompt is rendered
- **THEN** the artifact is inlined up to the limit, followed by a notice of its size and sha256 that says a node requiring it sees it whole

#### Scenario: A required artifact reaches its node whole
- **GIVEN** a node that requires an artifact longer than the prompt's inline limit, named in none of its messages
- **WHEN** its prompt is rendered
- **THEN** the artifact is inlined whole, and an artifact inlined only because a message names it is cut at the limit with its size and hash said

#### Scenario: A missing precondition is not retried
- **GIVEN** a runner that fails with `precondition_missing`
- **WHEN** its message is processed with a maximum of 5 attempts
- **THEN** it is invoked once and the message is dead

### Requirement: Quiet runs are reported as stalled
A running run with no pending or in-flight messages and no final answer SHALL end after the stall timeout: `dead_lettered` when a message of the run was dead-lettered, its result counting them and naming each node and the last error, the latest in time to be dead-lettered, and `stalled` otherwise. Both SHALL be on the orchestrator's one list of end statuses. A run waiting on a question to `human` SHALL NOT be marked stalled.

#### Scenario: Run stalls after dead-lettering
- **GIVEN** the only pending message of a run, to `impl`, is dead-lettered with the error "worktree could not be created"
- **WHEN** the stall timeout passes
- **THEN** the run ends `dead_lettered`, and its result counts 1 dead-lettered message and names `impl` and that error

#### Scenario: Run goes quiet with nothing dead
- **GIVEN** a run whose agents finished their messages without a final answer and with nothing dead-lettered
- **WHEN** the stall timeout passes
- **THEN** the run ends `stalled`

#### Scenario: Waiting on the human is not a stall
- **GIVEN** a run whose only pending message is a question to `human`
- **WHEN** the stall timeout passes
- **THEN** the run remains running

### Requirement: A run with a verifier ends only on a passing verdict
In a graph with a verifier, a `final` action SHALL be rejected unless the latest verifier verdict from a call whose action was applied is `pass`, its test gate is `pass` or `inconclusive` (no test command; `none` in old records; a NULL gate blocks; see "The gate artifact is reserved and a missing gate is plain"), and its SHA is the commit the `handoff` names as the `final` action leaves the board (see "A commit id is read one way"). A graph with no verifier SHALL finish as before.

#### Scenario: Final before any verdict is rejected
- **GIVEN** a coordinator that sends `final` before the verifier has run
- **WHEN** the action is validated
- **THEN** it is rejected naming the missing verdict, and the run ends only after a passing verdict

#### Scenario: A failing or stale verdict blocks final
- **GIVEN** a latest verdict of `fail`, a failed gate, or a verdict on an older handoff SHA
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end

#### Scenario: A verdict from a rejected call does not count
- **GIVEN** a verifier whose applied call said `fail` and whose later call said `pass` but was rejected
- **WHEN** the coordinator sends `final`
- **THEN** the action is rejected and the run does not end

### Requirement: Humans can steer a run
An operator SHALL be able to start a run, send an instruction to any agent, answer a question, and pause, resume or cancel a run. Only a running run SHALL be paused; resuming SHALL set a paused, stalled or dead-lettered run running. Paused runs SHALL NOT be claimed by workers. Sending an instruction to a stalled or dead-lettered run SHALL revive it. Steering an ended run SHALL be refused.

#### Scenario: Pause holds work
- **GIVEN** a paused run with a queued message
- **WHEN** workers poll
- **THEN** the message stays queued until the run is resumed

#### Scenario: A question to the human waits for the human
- **GIVEN** an agent that sends a question to `human`
- **WHEN** workers poll for any length of time
- **THEN** no worker claims the question, no agent answers it, and the run stays `running` until an operator instruction arrives

#### Scenario: Answer clears the question
- **GIVEN** an unanswered question to `human`
- **WHEN** the operator sends an instruction to that run
- **THEN** the question is marked answered and the instruction is delivered

#### Scenario: A message to an agent no worker serves is refused
- **GIVEN** a database where a graph has registered its agents
- **WHEN** an operator starts a run at, or sends an instruction to, an agent not among them
- **THEN** the request is refused naming the agent, and no message is queued
