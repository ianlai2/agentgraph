\* bug for: Mailbox.NoMessageLostSilently
------------------ MODULE Mailbox_NoMessageLostSilently_1 ------------------
(* Mailbox.tla with seeded bug "droponretry": a call that fails and should be retried has its message dead-lettered.
   The one change is BUG in the cfg; TLC must report NoMessageLostSilently violated. *)
EXTENDS Mailbox
=============================================================================
