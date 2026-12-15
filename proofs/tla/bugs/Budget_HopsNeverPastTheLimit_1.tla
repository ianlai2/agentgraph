\* bug for: Budget.HopsNeverPastTheLimit
------------------- MODULE Budget_HopsNeverPastTheLimit_1 -------------------
(* Budget.tla with seeded bug "hopsafter": the hop limit is checked after the action is applied.
   The one change is BUG in the cfg; TLC must report HopsNeverPastTheLimit violated. *)
EXTENDS Budget
=============================================================================
