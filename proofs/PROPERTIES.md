# Properties

Every property the proofs state, one row each, in the columns of docs/proof-verification-spec.md (section 2).
`graph/scripts/check_proofs.py` reads this table: each row's file declares the id on the line before the
statement, its Covers file names the id back, and its Follows test exists. A change to a row, a statement or
a cfg needs the owner's accept, by fingerprint, under `## Spec review` in the PR (rule 5).

The owner stated P-mbx-1, P-mbx-2, P-run-1, P-gate-1, P-gate-2, P-comms-1 and P-bud-1. The others are
restatements and companions written with them, for the owner to accept or refuse. Every TLA+ invariant has
a seeded bug in `proofs/tla/bugs/` that TLC must reject while the spec without it holds; a false property
has none that counts. A seed is its spec written out whole (every module of `proofs/tla` it extends
written in) under the seed's name, so TLC reads it alone, its one change the `BUG` its cfg sets. A false
statement has a spec and cfg of its own (`MailboxSendOrder`, `MailboxCrashes`, `RunEndsAsStated`), so a
cfg that checks one never fails the statements that hold beside it.

| Id | Reads | File | Tool | Covers | Follows |
|---|---|---|---|---|---|
| P-mbx-1 | Each message is delivered at most once, in send order per channel (as the owner stated it; false, see below) | proofs/tla/MailboxSendOrder.tla | tla | graph/agentgraph/core/orchestrator.py::_claim | graph/tests/core/test_mailbox_invariants.py::test_a_completion_from_before_a_restart_is_applied_at_most_once |
| P-mbx-2 | No message is lost when a worker crashes and restarts: it is delivered or still queued (as the owner stated it; false, see below) | proofs/tla/MailboxCrashes.tla | tla | graph/agentgraph/core/orchestrator.py::_claim | graph/tests/core/test_retry.py::test_an_expired_lease_on_the_last_attempt_is_dead_lettered_not_reclaimed |
| P-mbx-3 | Each message is delivered at most once, with two orchestrators on one mailbox, calls failing and workers crashing | proofs/tla/Mailbox.tla | tla | graph/agentgraph/core/orchestrator.py::_claim | graph/tests/core/test_leases.py::test_stale_worker_cannot_complete_reclaimed_work |
| P-mbx-4 | With no call failing and no worker crashing, one channel's messages are delivered in send order | proofs/tla/MailboxNoFailures.tla | tla | graph/agentgraph/core/orchestrator.py::_claim | graph/tests/core/test_leases.py::test_a_claimed_batch_reaches_the_agent_in_send_order |
| P-mbx-5 | No message is lost silently: it is delivered, queued, leased, or dead only after its last attempt or a failure that must not be retried | proofs/tla/Mailbox.tla | tla | graph/agentgraph/core/orchestrator.py::_claim | graph/tests/core/test_mailbox_invariants.py::test_a_message_is_dead_only_after_its_last_attempt |
| P-run-1 | A run ends only with a status on the orchestrator's list, and never changes once ended (as the owner stated it; false, see below) | proofs/tla/RunEndsAsStated.tla | tla | graph/agentgraph/core/orchestrator.py::_finish | graph/tests/test_notify.py::test_the_orchestrator_ends_a_run_only_with_a_listed_status |
| P-run-2 | A run ends only with a status on the list or cancelled; once ended it changes only from stalled or dead_lettered, and only to running or cancelled | proofs/tla/RunLifecycle.tla | tla | graph/agentgraph/core/orchestrator.py::_finish | graph/tests/core/test_run_ends.py::test_a_dead_lettered_run_revives_and_ends_like_a_stalled_one |
| P-gate-1 | A question to the human is only ever answered by the human | proofs/tla/HumanGate.tla | tla | graph/agentgraph/core/orchestrator.py::check_graph | graph/tests/core/test_human_gate.py::test_question_to_human_is_never_claimed_by_an_agent |
| P-gate-2 | A run reaches done only after a passing gate, with the proofs proved, on the exact handed-off commit | proofs/tla/FinalGate.tla | tla | graph/agentgraph/core/orchestrator.py::_apply | graph/tests/core/test_final_gate.py::test_a_final_is_not_applied_once_its_handoff_was_replaced |
| P-comms-1 | A session that received pause pushes nothing until it receives resume | proofs/tla/Pause.tla | tla | — | — |
| P-bud-1 | No call starts after the budget is spent, and one action never lands past the hop limit | proofs/dafny/Budget.dfy | dafny | graph/agentgraph/core/decide.py::budget_refusal | proofs/tests/test_agreement.py::test_budget_refusal_is_may_start |
| P-bud-2 | No call starts after the call budget is spent, with orchestrators sharing a mailbox | proofs/tla/Budget.tla | tla | graph/agentgraph/core/decide.py::claim_call | graph/tests/core/test_budgets.py::test_orchestrators_sharing_a_mailbox_never_both_start_the_last_call |
| P-bud-3 | No action lands past the hop limit, with orchestrators sharing a mailbox | proofs/tla/Budget.tla | tla | graph/agentgraph/core/decide.py::hop_lands | graph/tests/core/test_budgets.py::test_an_action_that_would_pass_the_hop_limit_is_not_applied |
| P-bud-4 | A call starts whenever every budget has room | proofs/dafny/Budget.dfy | dafny | graph/agentgraph/core/decide.py::budget_refusal | proofs/tests/test_agreement.py::test_budget_refusal_is_may_start |
| P-end-1 | A run ends done exactly when the proofs are proved and the test gate passed isolated | proofs/dafny/RunEnd.dfy | dafny | graph/agentgraph/core/decide.py::final_end | proofs/tests/test_agreement.py::test_final_end_is_final_end |
| P-end-2 | Anything but proved, or a failed gate, refuses the final | proofs/dafny/RunEnd.dfy | dafny | graph/agentgraph/core/decide.py::final_end | proofs/tests/test_agreement.py::test_final_end_is_final_end |
| P-end-3 | A gate not proven isolated, dogfood or no gate never ends a run done | proofs/dafny/RunEnd.dfy | dafny | graph/agentgraph/core/decide.py::final_end | proofs/tests/test_agreement.py::test_final_end_is_final_end |

## What is false, and why (TLC's counterexamples)

- **P-mbx-1** (`MailboxSendOrder.cfg`, Mailbox's bounds): a message whose call fails and is retried keeps its lease for the backoff;
  a later message on the same channel is claimed alone and applied first. A worker that dies holding a
  message does the same until its lease runs out. At most once holds (P-mbx-3), and send order holds with
  no failure (P-mbx-4).
- **P-mbx-2** (`MailboxCrashes.cfg`): a worker crashes holding a message on each of its attempts; the next
  claim finds the lease run out on the last attempt and dead-letters it, by design (AGENTS.md: "No message
  is claimed past its last attempt"). The run then ends `dead_lettered`, naming it: nothing is lost
  silently (P-mbx-5), but the statement as given is false.
- **P-run-1** (`RunEndsAsStated.cfg`): `cancelled` ends a run (`Control.set_status`) and is not on `RUN_ENDS`;
  `stalled` and `dead_lettered` are on it and are revived to `running`. P-run-2 states what the code does.

## What is not proved

- **P-comms-1** has no Covers and no Follows: no product code carries the cross-session pause. It is the
  rule a working session follows when a steering session sends "pause" and "resume", and the model states
  the rule, not any session's code. agentgraph's own run pause (`Control.set_status("paused")`) is a
  different thing: an action already in flight may still be applied while a run is paused (`LIVE`). The
  checker fails the row until code that carries the rule exists.
- The TLA+ models are written from the code and cite the functions they model; nothing mechanical ties a
  model to the Python. Each row's Follows test checks the code on the cases it runs. The Dafny functions
  are tied to the Python by `proofs/tests/test_agreement.py`, which compares their answers on a generated
  grid with the functions the orchestrator imports.
- TLC checks the finite model its cfg sets up; each cfg states its constants and a `\* bound:` on distinct
  states. Every model is bounded, so each cfg sets `CHECK_DEADLOCK FALSE`: a state with no next step is
  where a bounded behaviour stops. TLC therefore does not look for a state where the code itself would be
  stuck; no property here says the code never is.
