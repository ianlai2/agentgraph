--------------------------- MODULE MailboxSendOrder ---------------------------
(* The mailbox of Mailbox.tla under its bounds (two orchestrators, every kind
   of call failure, crashes), checking the owner's P-mbx-1 alone: a false
   statement has a spec of its own, so the ones that hold pass in theirs. *)
EXTENDS Mailbox

(* As the owner stated it: each message is delivered at most once, in send
   order per channel. False: a retried or crashed message is overtaken
   (PROPERTIES.md). *)
\* P-mbx-1
OnceInSendOrder == DeliveredAtMostOnce /\ DeliveredInSendOrder
=============================================================================
