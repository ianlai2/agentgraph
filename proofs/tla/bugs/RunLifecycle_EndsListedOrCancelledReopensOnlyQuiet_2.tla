\* bug for: RunLifecycle.EndsListedOrCancelledReopensOnlyQuiet
-------- MODULE RunLifecycle_EndsListedOrCancelledReopensOnlyQuiet_2 --------
(* RunLifecycle.tla with seeded bug "reopen": a done run is set running again.
   The one change is BUG in the cfg; TLC must report EndsListedOrCancelledReopensOnlyQuiet violated. *)
EXTENDS RunLifecycle
=============================================================================
