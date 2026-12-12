# orchestration-core Specification

## Purpose

Moves work between agents in a graph durably and safely. Messages survive
crashes and are retried within limits. Every run ends in a known state that a
human can steer.

## Requirements

### Requirement: Edges restrict who may message whom
An agent SHALL only send messages to agents listed as its edges, or to `human` when `human` is one of its edges. Only agents marked as able to finish may end a run with a final answer. An action that breaks either rule SHALL be rejected as a whole, and none of its effects SHALL be written.

#### Scenario: Message to a non-neighbour is rejected
- **GIVEN** agent `coder` has edges `[reviewer]`
- **WHEN** `coder` returns an action that sends a message to `planner`
- **THEN** no message, artifact or final answer from that action is stored, and the incoming messages are retried

#### Scenario: Non-finisher cannot finish
- **GIVEN** agent `reviewer` is not allowed to finish
- **WHEN** it returns an action with a non-empty final answer
- **THEN** the action is rejected and the run stays running

### Requirement: Messages are leased, and a lease is renewed while work continues
A worker SHALL lease every message it takes. While its runner is still working, it SHALL renew the lease before expiry. If the worker stops renewing, the messages SHALL be claimable again once the lease expires. A renewal or completion from a worker whose lease was reclaimed SHALL have no effect. A failed renewal SHALL be retried only if, timed after it returns, the next try lands before expiry; else the runner SHALL stop as a lost lease, even if logging fails, and its result SHALL be discarded.

#### Scenario: A renewal that fails stops the runner
- **GIVEN** a runner is working and every lease renewal raises an error
- **WHEN** the next renewal is due
- **THEN** the runner is cancelled, the call is recorded as `lease_lost`, and its result is not applied

#### Scenario: One failed renewal while the lease is valid
- **GIVEN** a runner is working and one renewal raises, early in the lease
- **WHEN** the next renewal works
- **THEN** the runner keeps working, and no attempt is spent

#### Scenario: Long run keeps its lease
- **GIVEN** a lease of 1 second and a runner that takes 3 seconds
- **WHEN** the worker is healthy
- **THEN** no other worker claims those messages during the 3 seconds, and the runner is invoked exactly once

#### Scenario: Crashed worker's messages are retried
- **GIVEN** a worker leased messages and then stopped renewing
- **WHEN** the lease expires
- **THEN** another worker claims and processes the same messages

#### Scenario: Stale worker cannot complete reclaimed work
- **GIVEN** worker A's lease expired, and worker B reclaimed the same messages
- **WHEN** worker A's runner finally returns an action
- **THEN** worker A's action is discarded, neither its messages nor its artifacts are written, and only worker B's outcome marks the messages done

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

#### Scenario: A worker dies on the last attempt
- **GIVEN** a message whose worker stopped without reporting, on each of its attempts
- **WHEN** its lease expires on the last attempt
- **THEN** the message is dead, and no worker claims it again

#### Scenario: A paused run's last lease expires
- **GIVEN** a paused run whose last attempt's lease has expired
- **WHEN** another run's message is claimed, and later the run is resumed and claimed
- **THEN** the message stays leased while the run is paused, is dead after the resume, and the run ends stalled like any run whose messages are dead

### Requirement: An agent is never woken without the input it needs
A runner MAY declare the artifacts (and JSON fields) it needs. The orchestrator SHALL reject an action that messages such an agent while they are missing, naming what is missing, and SHALL NOT invoke the agent without them: its messages are dead-lettered at once, spending no call. A runner that finds its input missing SHALL fail as `precondition_missing`, which is never retried.

#### Scenario: Message to the verifier before any handoff
- **GIVEN** a verifier that needs a `handoff` artifact with `branch` and `sha`
- **WHEN** an agent messages the verifier without one, or with one that lacks `sha`
- **THEN** the action is rejected as `invalid_action` with an error naming the missing artifact or field, and the verifier is not invoked

#### Scenario: Verifier started without a handoff
- **GIVEN** a run whose entry is that verifier and no `handoff` artifact
- **WHEN** the verifier's message is claimed
- **THEN** the message is dead after one attempt with the reason, the run's call count stays 0, no run record is written, and the run ends as stalled

#### Scenario: A role sees in full the artifacts its prompt names
- **GIVEN** an agent whose system prompt names artifacts as `handoff` and `verdict`, and a board with those and others
- **WHEN** its prompt is rendered for a message that names none of them
- **THEN** `handoff` and `verdict` are inlined in full, and the other artifacts appear only in the index

#### Scenario: A missing precondition is not retried
- **GIVEN** a runner that fails with `precondition_missing`
- **WHEN** its message is processed with a maximum of 5 attempts
- **THEN** it is invoked once and the message is dead

### Requirement: Runs stop at their budgets
Each run SHALL have limits on messages sent (hops), runner invocations, tokens (when runners report them) and GPU-hours used. A run that would exceed any of them SHALL end as failed, with the limit named in its result. GPU-hours SHALL be enforced while a job is still running, not only when it completes. The limits SHALL be checked before each invocation, including a retry after a failed call, so no call starts once a budget is exhausted.

#### Scenario: Call budget exhausted
- **GIVEN** a run with a limit of 2 invocations and agents that keep messaging each other
- **WHEN** a third invocation would start
- **THEN** the run ends as failed with a result naming the call budget, and pending messages are cancelled

#### Scenario: GPU-hours budget exhausted
- **GIVEN** a run with a limit of 1.0 GPU-hour
- **WHEN** completed jobs report 1.2 GPU-hours in total
- **THEN** the run ends as failed with a result naming the GPU-hours budget

#### Scenario: GPU-hours budget reached by a running job
- **GIVEN** a run with 0.5 GPU-hours left and a running job declared with 2 GPUs
- **WHEN** the job's elapsed GPU-hours reach the remaining budget
- **THEN** the job's process tree is killed, the outcome is `budget_exceeded`, and the run ends as failed naming the GPU-hours budget

#### Scenario: Hop budget exhausted
- **GIVEN** a run with a limit of 3 messages and two agents that keep messaging each other
- **WHEN** a send would make the fourth message
- **THEN** the run ends as failed with a result naming the hop budget

#### Scenario: Token budget exhausted
- **GIVEN** a run with a limit of 1000 tokens and a runner that reports 600 tokens per invocation
- **WHEN** the second invocation is recorded
- **THEN** the run ends as failed with a result naming the token budget

#### Scenario: Retries stop at the token budget
- **GIVEN** a node whose calls keep failing while each spends tokens, under a token budget
- **WHEN** the budget is exhausted
- **THEN** the run fails naming the token budget, and no further call is made

### Requirement: Quiet runs are reported as stalled
A running run with no pending or in-flight messages and no final answer SHALL be marked stalled after the stall timeout. Its result SHALL count the dead-lettered messages. A run waiting on a question to `human` SHALL NOT be marked stalled.

#### Scenario: Run stalls after dead-lettering
- **GIVEN** the only pending message of a run is dead-lettered
- **WHEN** the stall timeout passes
- **THEN** the run is stalled and its result counts 1 dead-lettered message

#### Scenario: Waiting on the human is not a stall
- **GIVEN** a run whose only pending message is a question to `human`
- **WHEN** the stall timeout passes
- **THEN** the run remains running

### Requirement: Repeated sends do not duplicate work
A retried action that produces the same message SHALL NOT enqueue it twice. An agent SHALL NOT ask `human` a question identical to one that is still unanswered in the same run.

#### Scenario: Duplicate question suppressed
- **GIVEN** an unanswered question "Ship it?" from `planner` in a run
- **WHEN** any agent in that run sends "Ship it?" to `human` again
- **THEN** only one unanswered question exists

### Requirement: Humans can steer a run
An operator SHALL be able to start a run, send an instruction to any agent, answer a question, and pause, resume or cancel a run. Only a running run SHALL be paused; resuming SHALL set a paused or stalled run running. Paused runs SHALL NOT be claimed by workers. Sending an instruction to a stalled run SHALL revive it. Steering an ended run SHALL be refused.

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

### Requirement: Cancelling discards in-flight output
When a run is cancelled while an agent is working, the agent's eventual action SHALL be discarded, and it SHALL NOT create messages or artifacts.

#### Scenario: Action after cancel is discarded
- **GIVEN** an agent is mid-invocation
- **WHEN** the run is cancelled and the agent then returns an action with a message
- **THEN** no new message or artifact exists for that run

### Requirement: Every runner invocation is recorded
Each invocation SHALL append a run record, with the columns in design D5, to a runs database separate from the mailbox database. Each record SHALL carry one outcome: `ok`, `invalid_action`, `edge_violation`, `runner_error`, `auth_error`, `rate_limited`, `timeout`, `budget_exceeded`, `precondition_missing`, `cancelled`, `lease_lost` or `hop_limit`. Closing the orchestrator SHALL close both databases.

#### Scenario: Records outlive the mailbox
- **GIVEN** a finished run with run records
- **WHEN** the mailbox database file is deleted
- **THEN** the run records are still readable from the runs database

#### Scenario: Invalid output is classified
- **GIVEN** a runner whose output is not a valid action
- **WHEN** it is invoked
- **THEN** a run record with outcome `invalid_action` is stored, and the messages are retried

#### Scenario: A call in flight at shutdown is recorded
- **GIVEN** an agent mid-call when the workers stop
- **WHEN** the worker stops
- **THEN** a run record with outcome `cancelled` is stored for that call, so there is one record per counted call

#### Scenario: Verdicts and test gates are recorded
- **GIVEN** a verifier that runs behind the handoff wrapper with a test command
- **WHEN** it is invoked
- **THEN** its run record carries the SHA it actually checked out, the test gate's result (`pass` or `fail`) and the verifier's verdict (`pass`, `fail` or `unclear`)

#### Scenario: Closing releases both databases
- **GIVEN** an orchestrator
- **WHEN** it is closed
- **THEN** neither the mailbox nor the runs database stays open

### Requirement: Verifiers use a different vendor from implementers
A checking agent (verifier, judge or auditor) SHALL use a different vendor from every implementer in its graph; an agent's vendor is that of the model its runner pins, not of its CLI, and a role the runner declares decides over the node's label. A graph that breaks this, or has an implementer or checker with no known vendor, SHALL fail to load. The documented same-vendor override lifts only the first, and caps a same-vendor pass at `inconclusive (same vendor)`.

#### Scenario: Same-vendor verifier refused
- **GIVEN** an implementer and a verifier that both use vendor `anthropic`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails with an error naming both agents and the override

#### Scenario: Override allowed and recorded
- **GIVEN** the same graph, loaded with the same-vendor override set
- **WHEN** a run executes and the verifier passes the work
- **THEN** each run record shows the override was in effect, the verifier's verdict is recorded as `inconclusive (same vendor)`, and the run ends with status `inconclusive`, not `done`

#### Scenario: An unlabelled verifier is still gated
- **GIVEN** an implementer handoff and a verifier handoff on the same vendor, on nodes with no role labels
- **WHEN** the graph is loaded without the override
- **THEN** loading fails as for labelled nodes

#### Scenario: The same CLI with models of different vendors passes
- **GIVEN** an implementer and a verifier that both run through `opencode-cli`, one pinned to an Anthropic model and one to an OpenAI model
- **WHEN** the graph is loaded without the override
- **THEN** it loads

#### Scenario: Different CLIs with models of the same vendor are refused
- **GIVEN** an implementer on `claude-cli` pinned to `opus` and a verifier on `opencode-cli` pinned to `anthropic/claude-sonnet-4-5`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails naming both agents and vendor `anthropic`

#### Scenario: No pinned model, or an unknown vendor, is refused
- **GIVEN** a verifier whose runner pins no model, or a model id that matches no known family, or whose provider prefix contradicts its family
- **WHEN** the graph is loaded, with or without the override
- **THEN** loading fails naming the agent and why its vendor is unknown

#### Scenario: A judge or an auditor is gated like a verifier
- **GIVEN** an implementer and a judge, or an auditor, on the same vendor
- **WHEN** the graph is loaded without the override
- **THEN** loading fails naming both agents

### Requirement: Only the producer may write a reserved artifact
A runner MAY declare the artifact keys it produces. A key that any node produces SHALL be reserved, and an action from any other node that writes it SHALL be rejected by name before anything is applied. The implementer handoff SHALL produce `handoff`, and the verifier handoff SHALL produce `verdict`.

#### Scenario: A forged handoff is rejected
- **GIVEN** an implementer whose runner produces `handoff`, and a coordinator that writes a `handoff` artifact of its own
- **WHEN** the coordinator's action is validated
- **THEN** it is rejected as an invalid action naming the key and its producer, and the verifier sees only the implementer's handoff

### Requirement: Steers respect declared inputs and answer only their recipient
A steer (`graph ping` or the console) SHALL be refused, naming what is missing, when its recipient's declared inputs are absent; the check SHALL work from any process, so each node's declared inputs are stored with it. A steer from the human SHALL mark as answered only the open questions its recipient asked.

#### Scenario: A steer to a verifier without a handoff is refused
- **GIVEN** a verifier that requires `handoff`, and a run with no `handoff` artifact
- **WHEN** the operator pings the verifier from another process
- **THEN** the ping fails naming the missing artifact, and succeeds once the artifact exists

#### Scenario: A steer answers only its recipient's question
- **GIVEN** open questions to the human from agents `a` and `b`
- **WHEN** the operator pings `a`
- **THEN** only `a`'s question is marked answered

### Requirement: A run with a verifier ends only on a passing verdict
In a graph with a verifier, a `final` action SHALL be rejected unless the latest verifier verdict from a call whose action was applied is `pass`, its test gate is `pass` or a stated `none` (a NULL gate blocks; see "The gate artifact is reserved and a missing gate is plain"), and its SHA is the one the verifier's required input currently names. A graph with no verifier SHALL finish as before.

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

### Requirement: The mailbox lives outside every agent's working directory
A graph SHALL fail to load when the directory holding the mailbox or the run records (and so the console token) is, or is inside, any node's working directory, naming the agent and the `--db` setting. The console token SHALL be redacted wherever agentgraph redacts output.

#### Scenario: A mailbox inside a workdir is refused
- **GIVEN** an agent whose working directory contains the mailbox's directory
- **WHEN** the graph is loaded
- **THEN** loading fails naming the agent, the console token and `--db`

### Requirement: The gate artifact is reserved and a missing gate is plain
Only the verifier handoff SHALL produce `gate`. A verdict from a verifier with no test command SHALL be recorded with gate `inconclusive` (an older `none` reads the same), the run log SHALL say a `final` was accepted without a test gate, and the run's result SHALL begin `[inconclusive: no test gate ran]`. A verdict whose gate is NULL SHALL NOT satisfy `final`.

#### Scenario: A verdict with no gate is recorded as such
- **GIVEN** a verifier with no test command that passes the handoff
- **WHEN** the coordinator sends `final`
- **THEN** the run ends, its record's gate is `inconclusive`, its result begins `[inconclusive: no test gate ran]`, and the log says it ended without a test gate

### Requirement: The mailbox keeps its invariants under any sequence of operations
Under any sequence of steering, claims, completions, failures and lease expiries, the mailbox SHALL keep its invariants: each message has one known status; done, dead and cancelled messages never change; attempts never decrease; a run's hop count equals its stored messages; a cancelled run holds no queued or leased messages; a claim takes only ready messages of one running run for one agent; and a stale worker's completion or failure changes nothing.

#### Scenario: Stale completion after reclaim
- **GIVEN** a worker holds a batch, its lease expires, and another worker claims the same messages
- **WHEN** the first worker completes its batch
- **THEN** the completion is refused as `lease_lost`, and no message, artifact or status changes

#### Scenario: Failure after the run is cancelled
- **GIVEN** a worker holds a batch and the run is then cancelled
- **WHEN** the worker fails its batch without retry
- **THEN** its messages stay `cancelled`, not `dead`

#### Scenario: Random operation sequences
- **GIVEN** a two-agent graph and the Hypothesis state machine
- **WHEN** it runs its derandomized examples
- **THEN** every invariant holds after every step

#### Scenario: Each invariant is proven
- **GIVEN** a named mutant that breaks one invariant
- **WHEN** the state machine runs against it
- **THEN** it fails

### Requirement: The mailbox stays bounded across crashes and budgets
Under the same sequences, with crashes and restarts on the same database, no message SHALL be claimed past the maximum attempts or lost, a run that has ended SHALL stay ended, no run SHALL make a call past its call budget, and a call that reaches a spending budget SHALL end the run.

#### Scenario: Crash and restart
- **GIVEN** the state machine with a rule that closes the orchestrator and reopens it on the same files
- **WHEN** it runs its derandomized examples, with call, token and GPU-hour limits set
- **THEN** after every step, every message ever stored still exists, attempts never pass the maximum, ended runs keep their status, and calls never pass the call budget

### Requirement: One action is bounded and lands only within the hop limit
An action SHALL send at most `max_sends_per_action` messages and write at most `max_artifacts_per_action` artifacts (20 each by default); more is an invalid action. An action whose messages would take the run past `max_hops` SHALL NOT be applied at all: the call is recorded as `hop_limit` and the run ends as failed naming the hop limit.

#### Scenario: Too many sends in one action
- **GIVEN** a limit of 2 sends per action and a runner that sends 3
- **WHEN** its action is validated
- **THEN** the call is recorded as `invalid_action` and nothing is sent

#### Scenario: The message past the hop limit is never stored
- **GIVEN** a run with a limit of 3 messages and agents that keep messaging each other
- **WHEN** an action would store the fourth
- **THEN** the run holds 3 messages, the call is recorded as `hop_limit`, and the run fails naming the hop limit

### Requirement: Parallel calls share the run's GPU-hours
The calls of one run in a process SHALL charge one pool of the run's remaining GPU-hours as they use them, so calls running at once cannot each spend the whole remainder. A call SHALL stop once the pool is empty.

#### Scenario: Two jobs at once
- **GIVEN** a run with 1.0 GPU-hour left and two jobs that start together and spend until told to stop
- **WHEN** both run
- **THEN** together they spend about 1.0 GPU-hour, not 2.0, and the run fails naming the GPU-hours budget
