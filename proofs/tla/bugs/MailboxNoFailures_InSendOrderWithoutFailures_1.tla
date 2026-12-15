\* bug for: MailboxNoFailures.InSendOrderWithoutFailures
----------- MODULE MailboxNoFailures_InSendOrderWithoutFailures_1 -----------
(* MailboxNoFailures.tla with seeded bug "newest": a claim leases only the newest ready message.
   The one change is BUG in the cfg; TLC must report InSendOrderWithoutFailures violated. *)
EXTENDS MailboxNoFailures
=============================================================================
