\* bug for: HumanGate.OnlyTheHumanAnswers
---------------------------- MODULE HumanGate_OnlyTheHumanAnswers_1 ----------------------------
(* Questions to the human (graph/agentgraph/core/control.py HUMAN). An agent
   asks by sending to "human" (Orchestrator._apply, _enqueue); the orchestrator
   asks when a run waits for acceptance (_await_acceptance). A message is
   answered when it is marked done. Only these mark one done:
   - an agent's applied batch (Orchestrator._apply), which holds only messages
     its own worker claimed; workers exist only for the graph's nodes, and
     check_graph refuses a node named "human" (Orchestrator._claim(agent));
   - the operator: Control.ping with sender "human" (answers the questions the
     recipient asked), Control.accept and Control.reject.
   A run's end cancels what is queued (_finish), which answers nothing.
   BUG "humanworker": a worker claims the human's mailbox. *)
EXTENDS Naturals, FiniteSets

CONSTANTS Agents, MaxMsgs, BUG

HUMAN == "human"
Ids == 1..MaxMsgs
(* The mailboxes an agent's worker claims: its own (and, in the seeded bug, the human's). *)
Inboxes(a) == {a} \cup (IF BUG = "humanworker" THEN {HUMAN} ELSE {})

VARIABLES msg, ended

vars == <<msg, ended>>

Init == /\ msg = [i \in Ids |-> [st |-> "unsent", snd |-> "-", rcp |-> "-", by |-> "-"]]
        /\ ended = FALSE

Send(s, r) == \E i \in Ids :
  /\ ~ended
  /\ msg[i].st = "unsent" /\ \A j \in 1..(i - 1) : msg[j].st # "unsent"
  /\ msg' = [msg EXCEPT ![i] = [st |-> "queued", snd |-> s, rcp |-> r, by |-> "-"]]
  /\ UNCHANGED ended

(* An agent asks the human or messages another agent; the orchestrator asks the human. *)
Ask == \/ \E a \in Agents, r \in (Agents \cup {HUMAN}) : Send(a, r)
       \/ Send("orchestrator", HUMAN)

(* A worker's batch for its own recipient, claimed and applied (fencing is Mailbox.tla's). *)
WorkerDone(a) == \E i \in Ids :
  /\ ~ended /\ msg[i].st = "queued" /\ msg[i].rcp \in Inboxes(a)
  /\ msg' = [msg EXCEPT ![i].st = "done", ![i].by = a]
  /\ UNCHANGED ended

(* Control.ping(sender="human", to=a): answers the questions a asked. *)
Ping(a) == /\ ~ended
           /\ msg' = [i \in Ids |-> IF msg[i].rcp = HUMAN /\ msg[i].snd = a /\ msg[i].st = "queued"
                                    THEN [msg[i] EXCEPT !.st = "done", !.by = HUMAN] ELSE msg[i]]
           /\ UNCHANGED ended
(* Control.accept / reject (_answered): every open question to the human; the run ends. *)
Decide == /\ ~ended
          /\ msg' = [i \in Ids |-> IF msg[i].rcp = HUMAN /\ msg[i].st = "queued"
                                   THEN [msg[i] EXCEPT !.st = "done", !.by = HUMAN] ELSE msg[i]]
          /\ ended' = TRUE
(* Orchestrator._finish / Control.set_status("cancelled"). *)
Finish == /\ ~ended
          /\ msg' = [i \in Ids |-> IF msg[i].st = "queued" THEN [msg[i] EXCEPT !.st = "cancelled"] ELSE msg[i]]
          /\ ended' = TRUE

Next == Ask \/ (\E a \in Agents : WorkerDone(a)) \/ (\E a \in Agents : Ping(a)) \/ Decide \/ Finish

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* A question to the human is only ever answered by the human. *)
\* P-gate-1
OnlyTheHumanAnswers == \A i \in Ids : (msg[i].rcp = HUMAN /\ msg[i].st = "done") => msg[i].by = HUMAN
=============================================================================
