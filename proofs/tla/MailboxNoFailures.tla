-------------------------- MODULE MailboxNoFailures --------------------------
(* The mailbox of Mailbox.tla with one orchestrator (one worker per recipient),
   no call failing and no worker crashing: where send order holds. *)
EXTENDS Mailbox

(* With no call failing and no worker crashing, messages are delivered in send
   order per channel. *)
\* P-mbx-4
InSendOrderWithoutFailures == DeliveredInSendOrder
=============================================================================
