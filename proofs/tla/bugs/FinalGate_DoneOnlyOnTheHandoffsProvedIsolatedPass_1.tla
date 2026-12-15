\* bug for: FinalGate.DoneOnlyOnTheHandoffsProvedIsolatedPass
-------- MODULE FinalGate_DoneOnlyOnTheHandoffsProvedIsolatedPass_1 --------
(* FinalGate.tla with seeded bug "norecheck": the transaction that applies a final does not read the handoff again (the code
   before this change).
   The one change is BUG in the cfg; TLC must report DoneOnlyOnTheHandoffsProvedIsolatedPass violated. *)
EXTENDS FinalGate
=============================================================================
