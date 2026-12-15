\* bug for: Budget.NoCallStartsAfterTheBudgetIsSpent
------------- MODULE Budget_NoCallStartsAfterTheBudgetIsSpent_1 -------------
(* Budget.tla with seeded bug "twostep": the budget is read in one statement and the call counted in another (the code
   before this change).
   The one change is BUG in the cfg; TLC must report NoCallStartsAfterTheBudgetIsSpent violated. *)
EXTENDS Budget
=============================================================================
