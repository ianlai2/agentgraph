\* bug for: FinalGate.DoneOnlyOnTheHandoffsProvedIsolatedPass
---------------------------- MODULE FinalGate_DoneOnlyOnTheHandoffsProvedIsolatedPass_1 ----------------------------
(* How a run reaches `done` (graph/agentgraph/core/orchestrator.py): a node's
   `final` is checked in _validate against the latest prover record and the
   board's handoff, then applied in _apply, and _after ends the run with the
   status the check chose (_final_gate_mark). The check and the apply are two
   steps: between them the worker awaits its heartbeat's end, and another
   worker, or another orchestrator on the mailbox, may apply an action, such
   as the implementer's new handoff. The prover's record names the commit it
   checked out (the handoff when it started), what the proof checkers said
   (proved, failed, unreviewed) and the test gate (isolated pass, a pass not
   isolated, fail, or none). `records` keeps, of all the records, the commits
   that had a proved record with an isolated pass: all the property reads.

   _apply re-reads the handoff in its own transaction and refuses a final
   whose handoff moved since the check. BUG "norecheck" is the code before
   that (the final applied on the check's word alone). *)
EXTENDS Naturals

CONSTANTS Commits, BUG

NONE == "none"
Proofs == {"proved", "failed", "unreviewed"}
Gates == {"isolated", "notisolated", "fail", "none"}
LIVE == {"running", "paused"}
NoRecord == [sha |-> NONE, proof |-> NONE, gate |-> NONE]
NoPending == [mark |-> NONE, sha |-> NONE]

VARIABLES status, handoff, proving, records, latest, pending

vars == <<status, handoff, proving, records, latest, pending>>

Init == /\ status = "running" /\ handoff = NONE /\ proving = NONE
        /\ records = {} /\ latest = NoRecord /\ pending = NoPending

(* The implementer's handoff: a new commit on the board. *)
Handoff == /\ status \in LIVE
           /\ \E c \in Commits : handoff' = c
           /\ UNCHANGED <<status, proving, records, latest, pending>>

(* The prover reads the handoff when it starts and records what it found when it ends. *)
ProverStart == /\ status \in LIVE /\ handoff # NONE /\ proving = NONE
               /\ proving' = handoff
               /\ UNCHANGED <<status, handoff, records, latest, pending>>
ProverEnd == /\ proving # NONE
             /\ \E p \in Proofs, g \in Gates :
                  /\ latest' = [sha |-> proving, proof |-> p, gate |-> g]
                  \* every record kept is summed up by the commits that had a proved, isolated pass
                  /\ records' = records \cup (IF p = "proved" /\ g = "isolated" THEN {proving} ELSE {})
             /\ proving' = NONE
             /\ UNCHANGED <<status, handoff, pending>>

(* _validate / _unverified: the latest record is proved, for the board's handoff,
   with a gate that is not a fail; _final_gate_mark chooses the end. *)
Mark(g) == CASE g = "isolated" -> "done"
             [] g = "notisolated" -> "awaiting_acceptance"
             [] g = "none" -> "ungated"
Validate == /\ status \in LIVE /\ pending = NoPending
            /\ latest.proof = "proved" /\ latest.sha = handoff /\ latest.gate # "fail"
            /\ pending' = [mark |-> Mark(latest.gate), sha |-> handoff]
            /\ UNCHANGED <<status, handoff, proving, records, latest>>

(* _apply then _after: the end, unless the run ended meanwhile or (the fix) the
   handoff moved since the check, which refuses the final; it may be retried. *)
Apply == /\ pending # NoPending
         /\ IF status \in LIVE /\ (BUG = "norecheck" \/ handoff = pending.sha)
            THEN status' = pending.mark
            ELSE UNCHANGED status
         /\ pending' = NoPending
         /\ UNCHANGED <<handoff, proving, records, latest>>

(* The human gate (Control.accept / reject) and any other end. *)
Decide == /\ status = "awaiting_acceptance"
          /\ \E s \in {"accepted", "failed"} : status' = s
          /\ UNCHANGED <<handoff, proving, records, latest, pending>>
OtherEnd == /\ status \in LIVE
            /\ \E s \in {"failed", "timed_out", "cancelled"} : status' = s
            /\ UNCHANGED <<handoff, proving, records, latest, pending>>

Next == Handoff \/ ProverStart \/ ProverEnd \/ Validate \/ Apply \/ Decide \/ OtherEnd

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* A run reaches done only after a passing gate (an isolated pass, with the
   proofs proved) on the exact handed-off commit. *)
\* P-gate-2
DoneOnlyOnTheHandoffsProvedIsolatedPass ==
  status = "done" =>
    /\ handoff # NONE
    /\ handoff \in records  \* some record is proved, with an isolated pass, for this commit
=============================================================================
