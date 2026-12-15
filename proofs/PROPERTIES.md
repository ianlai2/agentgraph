# Properties

Every property the proofs check, mapped to its statement, its checks and the code it is about. The map is
read by `graph/scripts/check_proofs.py` (the rules: `docs/proof-verification-spec.md`) both ways: every
P-id names its checks and its code, the code names the P-id, and every checked TLA+ property and every
lemma a `*_spec.dfy` states has a row here.

- **Source** `owner`: the statement the owner gave, as given. `proposed`: a statement written here, for the
  owner's review. A proposed property is never `proved`, whatever the checkers say: it is `unreviewed`.
- **Kind** `tla`: **Checks** are `<property>@<cfg>` under `proofs/tla`; each cfg states its bounds.
  `dafny`: **Checks** are lemmas a `proofs/dafny/*_spec.dfy` states, proved in its `*_proof.dfy`.
- **Verdict** is what the checkers give the row; `check_proofs` fails when this column says otherwise.

| P-id | Source | Statement | Kind | Checks | Code | Verdict |
|---|---|---|---|---|---|---|
| P-mbx-1 | owner | Each message is delivered at most once, in send order per channel. | tla | `DeliveredAtMostOnce@Mailbox.once.cfg`, `DeliveredInSendOrder@Mailbox.order.cfg` | `graph/agentgraph/core/orchestrator.py` | failed |
| P-mbx-1o | proposed | With no call failing and no worker crashing, messages are delivered in send order per channel. | tla | `DeliveredInSendOrder@Mailbox.order-nofail.cfg` | `graph/agentgraph/core/orchestrator.py` | unreviewed |
| P-mbx-2 | owner | No message is lost when a worker crashes and restarts (it is delivered or still queued). | tla | `NoMessageLost@Mailbox.noloss.cfg` | `graph/agentgraph/core/orchestrator.py` | failed |
| P-mbx-2r | proposed | No message is lost silently: it is delivered, still pending, or dead only after its last attempt or a failure that must not be retried. | tla | `NoMessageLostSilently@Mailbox.lossless.cfg` | `graph/agentgraph/core/orchestrator.py` | unreviewed |
| P-run-1 | owner | A run ends only with a status on the orchestrator's list, and never changes once ended. | tla | `EndsOnlyListed@RunLifecycle.ends.cfg`, `NeverChangesOnceEnded@RunLifecycle.final.cfg` | `graph/agentgraph/core/orchestrator.py` | failed |
| P-run-1r | proposed | A run ends only with a status on the list or `cancelled`; once ended it changes only from `stalled` or `dead_lettered`, and only to `running` or `cancelled`. | tla | `EndsListedOrCancelled@RunLifecycle.proposed.cfg`, `OnlyQuietEndsReopen@RunLifecycle.proposed.cfg` | `graph/agentgraph/core/orchestrator.py` | unreviewed |
| P-gate-1 | owner | A question to the human is only ever answered by the human. | tla | `OnlyTheHumanAnswers@HumanGate.main.cfg` | `graph/agentgraph/core/orchestrator.py` | proved |
| P-gate-2 | owner | A run reaches done only after a passing gate on the exact handed-off commit. | tla | `DoneOnlyOnTheHandoffsProvedIsolatedPass@FinalGate.main.cfg` | `graph/agentgraph/core/orchestrator.py` | proved |
| P-comms-1 | owner | A session that received "pause" pushes nothing until it receives "resume". | tla | `NoPushWhilePaused@Pause.main.cfg` | none (a rule for agent sessions; no product code carries it) | proved |
| P-bud-1 | owner | No call starts after the budget is spent; one action never lands past the hop limit. | dafny | `NoCallStartsAfterTheBudgetIsSpent`, `OneActionNeverLandsPastTheHopLimit` | `graph/agentgraph/core/decide.py`, `graph/agentgraph/core/orchestrator.py` | proved |
| P-bud-1 | owner | The same, across orchestrators sharing a mailbox. | tla | `NoCallStartsAfterTheBudgetIsSpent@Budget.calls.cfg`, `HopsNeverPastTheLimit@Budget.hops.cfg` | `graph/agentgraph/core/orchestrator.py` | proved |
| P-bud-2 | proposed | A call starts whenever every budget has room. | dafny | `ACallStartsWhileEveryBudgetHasRoom` | `graph/agentgraph/core/decide.py` | unreviewed |
| P-end-1 | proposed | The run-status decision: done only on `proved` and a gate proven isolated; anything but `proved`, or a failed gate, refuses the final; a gate not isolated never ends done. | dafny | `DoneOnlyOnProvedAndAnIsolatedPass`, `OnlyProvedEnds`, `AGateNotIsolatedNeverEndsDone` | `graph/agentgraph/core/decide.py` | unreviewed |

## Counterexamples (TLC)

- **P-mbx-1, send order** (`Mailbox.order.cfg`, one worker): send m1; claim it; send m2; the call fails and
  is retried, so m1 waits out its backoff under a live lease; m2 is claimed alone and applied; m1's lease
  runs out, it is claimed and applied: delivered m2 before m1 on one channel. A worker that dies holding m1
  does the same. At most once holds (`Mailbox.once.cfg`, two workers sharing the mailbox).
- **P-mbx-2** (`Mailbox.noloss.cfg`): a worker crashes holding m1 on each of its two attempts; the next claim
  finds the lease run out on its last attempt and dead-letters m1, by design (AGENTS.md: "No message is
  claimed past its last attempt"). The run then ends `dead_lettered`, naming it: nothing is lost silently
  (P-mbx-2r), but the statement as given is false.
- **P-run-1**: `cancelled` ends a run (`Control.set_status`) and is not on `RUN_ENDS`; `stalled` and
  `dead_lettered` are on it and are revived to `running`.

## What the models are of

Nothing mechanical ties a TLA+ model to the Python: each `.tla` names the functions it models, and the
models are read against the code in review. The Dafny functions are tied to the Python by
`proofs/tests/test_agreement.py`, which compares their answers on a generated grid with the functions the
orchestrator calls. P-gate-2 and the call half of P-bud-1 model the code as this change leaves it: the
transaction that applies a final reads the handoff again, and the call budget is tested and counted in one
statement; the seeded bugs `norecheck` and `twostep` are the code before it.
