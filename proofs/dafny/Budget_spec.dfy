// P-bud-1, the statements. Changing anything in this file is a change of statement and needs the owner's
// accept under "## Spec review" (docs/proof-verification-spec.md). The proofs are in Budget_proof.dfy.
//
// The model of the code: graph/agentgraph/core/decide.py `budget_refusal` and `hop_lands`, which the
// orchestrator calls before every call (and whose test the atomic claim of a call repeats in SQL), and at
// the end of the transaction that applies an action.
abstract module BudgetSpec {
  datatype Limit<T> = Unlimited | Max(n: T)

  // Why no call may start, in the order the orchestrator says so; Start when one may.
  datatype Why = Start | Wall | Calls | Tokens | Gpu

  predicate Under<T(==)>(used: T, lim: Limit<T>, less: (T, T) -> bool) {
    lim.Unlimited? || less(used, lim.n)
  }

  function IntLess(a: int, b: int): bool { a < b }
  function RealLess(a: real, b: real): bool { a < b }

  function MayStart(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                    gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>): Why
  {
    if !Under(elapsed, maxSeconds, RealLess) then Wall
    else if !(calls < maxCalls) then Calls
    else if !Under(tokens, maxTokens, IntLess) then Tokens
    else if !Under(gpu, maxGpu, RealLess) then Gpu
    else Start
  }

  // One action lands only if the run's hops after it are within the limit.
  function HopLands(hopsAfter: int, maxHops: int): bool { hopsAfter <= maxHops }

  // P-bud-1a: no call starts after the budget is spent.
  lemma NoCallStartsAfterTheBudgetIsSpent(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                                          gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>)
    requires calls >= maxCalls
          || (maxTokens.Max? && tokens >= maxTokens.n)
          || (maxGpu.Max? && gpu >= maxGpu.n)
          || (maxSeconds.Max? && elapsed >= maxSeconds.n)
    ensures MayStart(calls, maxCalls, tokens, maxTokens, gpu, maxGpu, elapsed, maxSeconds) != Start

  // and a call starts whenever every budget has room (the check refuses nothing it need not).
  lemma ACallStartsWhileEveryBudgetHasRoom(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                                           gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>)
    requires calls < maxCalls
    requires maxTokens.Unlimited? || tokens < maxTokens.n
    requires maxGpu.Unlimited? || gpu < maxGpu.n
    requires maxSeconds.Unlimited? || elapsed < maxSeconds.n
    ensures MayStart(calls, maxCalls, tokens, maxTokens, gpu, maxGpu, elapsed, maxSeconds) == Start

  // P-bud-1b: one action never lands past the hop limit: from any run within the limit, applying an action
  // of k sends (k >= 0) only when HopLands leaves the run within the limit.
  lemma OneActionNeverLandsPastTheHopLimit(hops: int, k: nat, maxHops: int)
    requires hops <= maxHops
    ensures (if HopLands(hops + k, maxHops) then hops + k else hops) <= maxHops
}
