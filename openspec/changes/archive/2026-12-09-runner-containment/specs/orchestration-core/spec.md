## MODIFIED Requirements

### Requirement: Verifiers use a different vendor from implementers
An agent with the verifier role SHALL use a different vendor from every agent with the implementer role in the same graph. A runner that declares its role (the handoff wrappers) SHALL decide it, whatever the node is labelled. A graph that breaks this rule SHALL fail to load, unless the documented same-vendor override is set explicitly. When the override is set, every run record SHALL show that the override was in effect.

#### Scenario: Same-vendor verifier refused
- **GIVEN** an implementer and a verifier that both use vendor `anthropic`
- **WHEN** the graph is loaded without the override
- **THEN** loading fails with an error naming both agents and the override

#### Scenario: Override allowed and recorded
- **GIVEN** the same graph, loaded with the same-vendor override set
- **WHEN** a run executes
- **THEN** the run proceeds, and each run record shows the override was in effect

#### Scenario: An unlabelled verifier is still gated
- **GIVEN** an implementer handoff and a verifier handoff on the same vendor, on nodes with no role labels
- **WHEN** the graph is loaded without the override
- **THEN** loading fails as for labelled nodes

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

## ADDED Requirements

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
In a graph with a verifier, a `final` action SHALL be rejected unless the latest verifier verdict from a call whose action was applied is `pass`, its test gate did not fail, and its SHA is the one the verifier's required input currently names. A graph with no verifier SHALL finish as before.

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
