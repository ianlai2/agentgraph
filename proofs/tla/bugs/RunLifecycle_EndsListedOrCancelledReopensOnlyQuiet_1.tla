\* bug for: RunLifecycle.EndsListedOrCancelledReopensOnlyQuiet
-------- MODULE RunLifecycle_EndsListedOrCancelledReopensOnlyQuiet_1 --------
(* RunLifecycle.tla with seeded bug "unlisted": a finish with a status not on the list.
   The one change is BUG in the cfg; TLC must report EndsListedOrCancelledReopensOnlyQuiet violated. *)
EXTENDS RunLifecycle
=============================================================================
