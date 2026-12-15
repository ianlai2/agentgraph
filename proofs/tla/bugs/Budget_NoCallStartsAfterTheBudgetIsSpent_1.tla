\* bug for: Budget.NoCallStartsAfterTheBudgetIsSpent
----------------------------- MODULE Budget_NoCallStartsAfterTheBudgetIsSpent_1 -----------------------------
(* A run's budgets (graph/agentgraph/core/orchestrator.py, Orchestrator._handle
   and _apply) with several orchestrators on one mailbox, each a separate
   process: the run's calls and tokens are columns of runs.

   A call may start only while the run's calls are under max_calls and its
   tokens under max_tokens (GPU-hours and the wall clock are checked the same
   way); the check and the increment of `calls` are one SQL statement
   (`UPDATE runs SET calls=calls+1 WHERE ... AND calls<? AND tokens<? ...`), so
   no other process acts between them. What a call spent is added when it ends.
   An action's sends add hops; _apply checks the hop limit in the transaction
   that adds them and applies nothing past it.

   BUG "twostep" is the code before this change: the row read at the start of
   _handle, then the increment, two statements another process can act between. *)
EXTENDS Naturals

CONSTANTS Orchestrators, MaxCalls, MaxTokens, MaxHops, MaxSends, BUG

VARIABLES calls, tokens, hops, read, running, startedSpent

vars == <<calls, tokens, hops, read, running, startedSpent>>

Spent == calls >= MaxCalls \/ tokens >= MaxTokens

Init == /\ calls = 0 /\ tokens = 0 /\ hops = 0
        /\ read = [o \in Orchestrators |-> FALSE]
        /\ running = [o \in Orchestrators |-> FALSE]
        /\ startedSpent = FALSE

(* The fixed start: check and increment in one statement. *)
Start(o) == /\ BUG # "twostep" /\ ~running[o] /\ ~Spent
            /\ calls' = calls + 1 /\ running' = [running EXCEPT ![o] = TRUE]
            /\ startedSpent' = (startedSpent \/ Spent)
            /\ UNCHANGED <<tokens, hops, read>>

(* The old start: read the row (and check it), then increment later. *)
Read(o) == /\ BUG = "twostep" /\ ~running[o] /\ ~read[o] /\ ~Spent
           /\ read' = [read EXCEPT ![o] = TRUE]
           /\ UNCHANGED <<calls, tokens, hops, running, startedSpent>>
Inc(o) == /\ read[o]
          /\ startedSpent' = (startedSpent \/ Spent)
          /\ calls' = calls + 1 /\ running' = [running EXCEPT ![o] = TRUE]
          /\ read' = [read EXCEPT ![o] = FALSE]
          /\ UNCHANGED <<tokens, hops>>

(* A call ends: what it spent is added, and its action's sends apply only if
   the hops stay within the limit (BUG "hopsafter": checked after the commit). *)
End(o) == /\ running[o]
          /\ \E t \in 0..1, k \in 0..MaxSends :
               /\ tokens' = tokens + t
               /\ hops' = IF BUG = "hopsafter" \/ hops + k <= MaxHops THEN hops + k ELSE hops
          /\ running' = [running EXCEPT ![o] = FALSE]
          /\ UNCHANGED <<calls, read, startedSpent>>

Next == \E o \in Orchestrators : Start(o) \/ Read(o) \/ Inc(o) \/ End(o)

Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* No call starts after the budget is spent, with orchestrators sharing the
   mailbox (the call half of P-bud-1, which Budget.dfy proves of one decision). *)
\* P-bud-2
NoCallStartsAfterTheBudgetIsSpent == ~startedSpent

(* One action never lands past the hop limit, across orchestrators sharing the
   mailbox (the hop half of P-bud-1). *)
\* P-bud-3
HopsNeverPastTheLimit == hops <= MaxHops
=============================================================================
