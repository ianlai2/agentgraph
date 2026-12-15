--------------------------- MODULE MailboxCrashes ---------------------------
(* The mailbox of Mailbox.tla with one orchestrator (one worker per recipient),
   no call reporting a failure, and workers that may die at any time with their
   leases held: the model the owner's P-mbx-2 is about. *)
EXTENDS Mailbox

(* As the owner stated it: no message is lost when a worker crashes and
   restarts (it is delivered or still queued). False: a message whose worker
   dies on its last attempt is dead-lettered by the next claim (PROPERTIES.md). *)
\* P-mbx-2
NoMessageLostWhenAWorkerCrashes == NoMessageLost
=============================================================================
