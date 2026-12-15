--------------------------- MODULE RunLifecycle ---------------------------
(* A run's status, as graph/agentgraph/core/orchestrator.py (_finish,
   _await_acceptance, the watchdog in _watch_once) and core/control.py
   (set_status, ping, accept, reject) change it. Every transition the code
   makes is here; nothing else writes runs.status.

   RUN_ENDS is the orchestrator's one list (orchestrator.RUN_ENDS); QUIET is
   control.QUIET; LIVE is orchestrator.LIVE. BUG selects a seeded bug. *)
EXTENDS Naturals

CONSTANTS BUG

RUN_ENDS == {"done", "failed", "stalled", "inconclusive", "ungated", "accepted",
             "timed_out", "dead_lettered", "goal_failed"}
QUIET == {"stalled", "dead_lettered"}
LIVE == {"running", "paused"}
AWAITING == "awaiting_acceptance"
Statuses == RUN_ENDS \cup LIVE \cup {AWAITING, "cancelled", "oops"}

(* prev: the status before the last change; endedAs: the first status the run
   ended with, or NONE: history the properties read, which the code does not keep. *)
NONE == "none"

VARIABLES status, prev, endedAs

vars == <<status, prev, endedAs>>

(* A run has ended once it is in none of the states a run goes on from by
   itself: not live and not waiting for the human. *)
Ended(s) == s \notin LIVE \cup {AWAITING}

Init == status = "running" /\ prev = "running" /\ endedAs = NONE

Go(s) == /\ status' = s
         /\ prev' = status
         /\ endedAs' = IF endedAs = NONE /\ Ended(s) THEN s ELSE endedAs

(* Orchestrator._finish: only from LIVE, only with a status on RUN_ENDS (it raises
   otherwise). The watchdog ends a quiet run stalled or dead_lettered from running.
   Seeded bug "unlisted": a finish with a status not on the list. *)
Finish == /\ status \in LIVE
          /\ \E s \in (RUN_ENDS \ QUIET) \cup (IF BUG = "unlisted" THEN {"oops"} ELSE {}) : Go(s)
Quiet == status = "running" /\ \E s \in QUIET : Go(s)
Await == status \in LIVE /\ Go(AWAITING)
Accept == status = AWAITING /\ Go("accepted")
Reject == status = AWAITING /\ Go("failed")
(* Control.set_status *)
Pause == status = "running" /\ Go("paused")
Resume == status = "paused" /\ Go("running")
Revive == status \in QUIET /\ Go("running")           (* set_status("running") or a ping *)
Cancel == status \in LIVE \cup QUIET \cup {AWAITING} /\ Go("cancelled")
(* Seeded bug "reopen": a done run is set running again. *)
Reopen == BUG = "reopen" /\ status = "done" /\ Go("running")

Next == Finish \/ Quiet \/ Await \/ Accept \/ Reject \/ Pause \/ Resume \/ Revive \/ Cancel \/ Reopen

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* As the owner stated it: a run ends only with a status on the orchestrator's
   list, and never changes once ended. False: `cancelled` ends a run and is not
   on the list, and `stalled` and `dead_lettered` are revived (PROPERTIES.md). *)
\* P-run-1
EndsListedAndNeverChanges ==
  /\ Ended(status) => status \in RUN_ENDS
  /\ endedAs # NONE => status = endedAs

(* What the code does: a run ends only with a status on the list or
   `cancelled`; once ended it changes only from a quiet end (stalled,
   dead_lettered), and only to running or cancelled. *)
\* P-run-2
EndsListedOrCancelledReopensOnlyQuiet ==
  /\ Ended(status) => status \in RUN_ENDS \cup {"cancelled"}
  /\ (Ended(prev) /\ prev # status) => (prev \in QUIET /\ status \in {"running", "cancelled"})
=============================================================================
