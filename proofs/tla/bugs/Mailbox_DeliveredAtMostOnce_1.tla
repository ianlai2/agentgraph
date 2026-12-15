\* bug for: Mailbox.DeliveredAtMostOnce
------------------- MODULE Mailbox_DeliveredAtMostOnce_1 -------------------
(* Mailbox.tla with seeded bug "nofence": _apply's update is not conditioned on the lease (neither status nor token), so a stale
   worker applies work another worker already applied.
   The one change is BUG in the cfg; TLC must report DeliveredAtMostOnce violated. *)
EXTENDS Mailbox
=============================================================================
