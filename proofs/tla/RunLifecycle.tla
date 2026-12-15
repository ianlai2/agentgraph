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

VARIABLES status, ended

vars == <<status, ended>>

(* A run has ended once it is in none of the states a run goes on from by
   itself: not live and not waiting for the human. *)
Ended(s) == s \notin LIVE \cup {AWAITING}

Init == status = "running" /\ ended = FALSE

Go(s) == status' = s /\ ended' = (ended \/ Ended(s))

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
(* P-run-1, first half: a run ends only with a status on the orchestrator's list. *)
EndsOnlyListed == Ended(status) => status \in RUN_ENDS

(* P-run-1, second half: once ended, a run's status never changes. *)
NeverChangesOnceEnded == [][Ended(status) => status' = status]_status

(* P-run-1r, proposed for the owner's review (unreviewed): a run ends only with a
   status on the list or `cancelled`; only a quiet end (stalled, dead_lettered) is
   ever left, and only for running or cancelled. *)
EndsListedOrCancelled == Ended(status) => status \in RUN_ENDS \cup {"cancelled"}
OnlyQuietEndsReopen == [][Ended(status) /\ status' # status => status \in QUIET /\ status' \in {"running", "cancelled"}]_status
=============================================================================
