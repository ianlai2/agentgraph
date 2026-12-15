\* bug for: Pause.NoPushWhilePaused
--------------------- MODULE Pause_NoPushWhilePaused_1 ---------------------
(* Pause.tla with seeded bug "unguarded": a push that does not look at the last message read.
   The one change is BUG in the cfg; TLC must report NoPushWhilePaused violated. *)
EXTENDS Pause
=============================================================================
