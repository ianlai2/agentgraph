\* bug for: HumanGate.OnlyTheHumanAnswers
------------------ MODULE HumanGate_OnlyTheHumanAnswers_1 ------------------
(* HumanGate.tla with seeded bug "humanworker": a worker claims the human's mailbox.
   The one change is BUG in the cfg; TLC must report OnlyTheHumanAnswers violated. *)
EXTENDS HumanGate
=============================================================================
