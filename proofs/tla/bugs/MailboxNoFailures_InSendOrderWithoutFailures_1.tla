\* bug for: MailboxNoFailures.InSendOrderWithoutFailures
-------------------------- MODULE MailboxNoFailures_InSendOrderWithoutFailures_1 --------------------------
(* The mailbox of Mailbox.tla with one orchestrator (one worker per recipient),
   no call failing and no worker crashing: where send order holds. *)
EXTENDS Naturals, Sequences, FiniteSets
(* The SQLite mailbox of one run, as graph/agentgraph/core/orchestrator.py
   drives it: Orchestrator._claim, _apply, _fail_batch and the lease expiry
   that the watchdog and the claim query read.

   A message is sent `queued`. A claimant (one worker of one orchestrator)
   leases every ready message of its recipient at once, bumping `attempts`,
   which is the batch's fencing token. It applies the batch only if it
   still holds every lease at that token (status `leased`, same attempts),
   which marks them `done`: that is delivery. A failed call keeps the lease
   for a backoff and is retried once it runs out, or is dead-lettered at the
   last attempt or when it must not be retried. A lease runs out when its
   holder crashes or stalls; time is not modelled, so any lease may run out
   at any step, which only adds behaviours. An expired lease on the last
   attempt is dead-lettered by the next claim.

   BUG selects a seeded bug (proofs/tla/bugs/); "none" is the code. MailboxSendOrder.tla,
   MailboxCrashes.tla and MailboxNoFailures.tla check the same model, the first under
   these bounds and the others under their own. *)

CONSTANTS Senders, Recipients, WorkersPerRecipient, MaxMsgs, MaxAttempts, CallFailures, Crashes, BUG
(* CallFailures: the ways a call may fail and report it, a subset of {"retry", "noretry"}.
   Crashes: whether a worker may die without reporting (TRUE in every cfg but the
   failure-free one that bounds where send order holds). *)

(* One claimant per worker: each orchestrator on the mailbox runs one worker per node. *)
Claimants == Recipients \X (1..WorkersPerRecipient)
RecipientOf(c) == c[1]

Ids == 1..MaxMsgs
Status == {"unsent", "queued", "leased", "done", "dead"}

VARIABLES msg, holding, delivered

vars == <<msg, holding, delivered>>

Init ==
  /\ msg = [i \in Ids |-> [st |-> "unsent", snd |-> "-", rcp |-> "-", att |-> 0, live |-> FALSE, nr |-> FALSE]]
  /\ holding = [c \in Claimants |-> {}]
  /\ delivered = <<>>

(* _enqueue: ids grow in send order (AUTOINCREMENT). *)
Send(s, r) ==
  \E i \in Ids :
    /\ msg[i].st = "unsent"
    /\ \A j \in 1..(i - 1) : msg[j].st # "unsent"
    /\ msg' = [msg EXCEPT ![i] = [st |-> "queued", snd |-> s, rcp |-> r, att |-> 0, live |-> FALSE, nr |-> FALSE]]
    /\ UNCHANGED <<holding, delivered>>

Expired(i) == msg[i].st = "leased" /\ ~msg[i].live

Ready(r) ==
  {i \in Ids : /\ msg[i].rcp = r
               /\ (msg[i].st = "queued" \/ Expired(i))
               /\ msg[i].att < MaxAttempts}

(* _claim: dead-letter expired leases on their last attempt, then lease every
   ready message of the recipient (one run, so "the oldest pending run" is it).
   Seeded bug "newest": lease only the newest ready message. *)
Claim(c) ==
  LET r == RecipientOf(c)
      dead == {i \in Ids : msg[i].rcp = r /\ Expired(i) /\ msg[i].att >= MaxAttempts}
      ready == IF BUG = "newest" /\ Ready(r) # {}
               THEN {CHOOSE i \in Ready(r) : \A j \in Ready(r) : j <= i}
               ELSE Ready(r)
  IN /\ holding[c] = {}
     /\ ready \cup dead # {}
     /\ msg' = [i \in Ids |->
                  IF i \in dead THEN [msg[i] EXCEPT !.st = "dead"]
                  ELSE IF i \in ready THEN [msg[i] EXCEPT !.st = "leased", !.att = @ + 1, !.live = TRUE]
                  ELSE msg[i]]
     /\ holding' = [holding EXCEPT ![c] = {<<i, msg[i].att + 1>> : i \in ready}]
     /\ UNCHANGED delivered

Held(c) == {p[1] : p \in holding[c]}

RECURSIVE SortedSeq(_)
SortedSeq(S) == IF S = {} THEN <<>>
                ELSE LET m == CHOOSE i \in S : \A j \in S : i <= j
                     IN <<m>> \o SortedSeq(S \ {m})

(* _apply: in one transaction, every message of the batch must still be leased
   at its token, or nothing is applied (lease lost). Seeded bug "nofence": the
   update is not conditioned at all (neither status nor token), so a stale
   worker applies work that another worker already applied. *)
Fenced(c) == BUG = "nofence" \/
             \A p \in holding[c] : msg[p[1]].st = "leased" /\ msg[p[1]].att = p[2]

Apply(c) ==
  /\ holding[c] # {}
  /\ IF Fenced(c)
     THEN /\ msg' = [i \in Ids |-> IF i \in Held(c) THEN [msg[i] EXCEPT !.st = "done", !.live = FALSE] ELSE msg[i]]
          /\ delivered' = delivered \o SortedSeq(Held(c))
     ELSE UNCHANGED <<msg, delivered>>
  /\ holding' = [holding EXCEPT ![c] = {}]

(* _fail_batch: fenced; a retry keeps the lease for its backoff, the last
   attempt or a no-retry failure (missing input, a budget kill) is dead.
   Seeded bug "droponretry": a retried message is dropped. *)
Fail(c, retry) ==
  /\ holding[c] # {}
  /\ msg' = [i \in Ids |->
               IF \E p \in holding[c] : p[1] = i /\ msg[i].st = "leased" /\ msg[i].att = p[2]
               THEN IF ~retry \/ msg[i].att >= MaxAttempts \/ BUG = "droponretry"
                    THEN [msg[i] EXCEPT !.st = "dead", !.live = FALSE, !.nr = ~retry]
                    ELSE [msg[i] EXCEPT !.live = TRUE]
               ELSE msg[i]]
  /\ holding' = [holding EXCEPT ![c] = {}]
  /\ UNCHANGED delivered

(* A worker dies (a crash, or its orchestrator stops): its leases stay until they run out. *)
Crash(c) ==
  /\ Crashes
  /\ holding[c] # {}
  /\ holding' = [holding EXCEPT ![c] = {}]
  /\ UNCHANGED <<msg, delivered>>

Expire(i) ==
  /\ msg[i].st = "leased" /\ msg[i].live
  /\ msg' = [msg EXCEPT ![i].live = FALSE]
  /\ UNCHANGED <<holding, delivered>>

Next ==
  \/ \E s \in Senders, r \in Recipients : Send(s, r)
  \/ \E c \in Claimants : \/ Claim(c) \/ Apply(c) \/ Crash(c)
                          \/ ("retry" \in CallFailures /\ Fail(c, TRUE))
                          \/ ("noretry" \in CallFailures /\ Fail(c, FALSE))
  \/ \E i \in Ids : Expire(i)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* Delivered in send order per channel (sender, recipient). *)
DeliveredInSendOrder ==
  \A k, l \in 1..Len(delivered) :
    (k < l /\ msg[delivered[k]].snd = msg[delivered[l]].snd /\ msg[delivered[k]].rcp = msg[delivered[l]].rcp)
      => delivered[k] < delivered[l]

(* Every sent message is delivered or still queued (a lease, which a restart
   reclaims once it runs out, counts as still queued). *)
NoMessageLost ==
  \A i \in Ids : msg[i].st \in {"unsent", "queued", "leased", "done"}

(* Each message is delivered (its result applied) at most once. *)
\* P-mbx-3
DeliveredAtMostOnce ==
  \A k, l \in 1..Len(delivered) : k # l => delivered[k] # delivered[l]

(* What the code does by design: no message is lost silently: every sent
   message is delivered, still queued or leased, or dead only after its last
   attempt or a failure that must not be retried (which ends the run
   dead_lettered, naming it). *)
\* P-mbx-5
NoMessageLostSilently ==
  \A i \in Ids : msg[i].st = "dead" => (msg[i].att >= MaxAttempts \/ msg[i].nr)


(* With no call failing and no worker crashing, messages are delivered in send
   order per channel. *)
\* P-mbx-4
InSendOrderWithoutFailures == DeliveredInSendOrder
=============================================================================
