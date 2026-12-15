---------------------------- MODULE RunEndsAsStated ----------------------------
(* The run lifecycle of RunLifecycle.tla, checking the owner's P-run-1 alone: a
   false statement has a spec of its own, so the one that holds passes in its. *)
EXTENDS RunLifecycle

(* As the owner stated it: a run ends only with a status on the orchestrator's
   list, and never changes once ended. False: `cancelled` ends a run and is not
   on the list, and `stalled` and `dead_lettered` are revived (PROPERTIES.md). *)
\* P-run-1
EndsListedAndNeverChanges ==
  /\ Ended(status) => status \in RUN_ENDS
  /\ endedAs # NONE => status = endedAs
=============================================================================
