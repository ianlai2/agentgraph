\* bug for: Pause.NoPushWhilePaused
------------------------------ MODULE Pause_NoPushWhilePaused_1 ------------------------------
(* Cross-session pause and resume: a steering session sends "pause" and
   "resume" to a working session, which reads its messages in the order they
   arrive and may push to the remote only while the last one it read was not
   "pause". No product code implements this: it is the rule a working session
   follows (and the hook that asks it to push must yield to it). The model
   states the rule; it proves nothing about any session's code.
   BUG "unguarded": a push that does not look at the last message read. *)
EXTENDS Naturals, Sequences

CONSTANTS MaxMsgs, MaxPushes, BUG

VARIABLES inbox, sent, paused, pushes, pushedWhilePaused

vars == <<inbox, sent, paused, pushes, pushedWhilePaused>>

Init == /\ inbox = <<>> /\ sent = 0 /\ paused = FALSE
        /\ pushes = 0 /\ pushedWhilePaused = FALSE

Steer == /\ sent < MaxMsgs
         /\ \E m \in {"pause", "resume"} : inbox' = Append(inbox, m)
         /\ sent' = sent + 1
         /\ UNCHANGED <<paused, pushes, pushedWhilePaused>>

Receive == /\ inbox # <<>>
           /\ paused' = (Head(inbox) = "pause")
           /\ inbox' = Tail(inbox)
           /\ UNCHANGED <<sent, pushes, pushedWhilePaused>>

Push == /\ pushes < MaxPushes
        /\ (BUG = "unguarded" \/ ~paused)
        /\ pushes' = pushes + 1
        /\ pushedWhilePaused' = (pushedWhilePaused \/ paused)
        /\ UNCHANGED <<inbox, sent, paused>>

Next == Steer \/ Receive \/ Push

Spec == Init /\ [][Next]_vars

(* A session that received "pause" pushes nothing until it receives "resume". *)
\* P-comms-1
NoPushWhilePaused == ~pushedWhilePaused
=============================================================================
