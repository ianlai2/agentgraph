// The budget decisions: graph/agentgraph/core/decide.py `budget_refusal` and `hop_lands`, which the
// orchestrator calls before every call (and whose test the atomic claim of a call repeats in SQL), and at the
// end of the transaction that applies an action. proofs/tests/test_agreement.py checks the Python against
// these functions on a generated grid. Each lemma's statement is its signature with its requires and
// ensures; a change to one, or to a function it uses, needs the owner's accept under "## Spec review"
// (docs/proof-verification-spec.md, rule 5).
module Budget {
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

  // No call starts after the budget is spent, and one action never lands past the hop limit: from any run
  // within the limit, an action of k sends (k >= 0) is applied only when HopLands leaves the run within it.
  // P-bud-1
  lemma NoCallAfterTheBudgetIsSpentAndNoActionPastTheHopLimit(
    calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>, gpu: real, maxGpu: Limit<real>,
    elapsed: real, maxSeconds: Limit<real>, hops: int, k: nat, maxHops: int)
    requires hops <= maxHops
    ensures (calls >= maxCalls
             || (maxTokens.Max? && tokens >= maxTokens.n)
             || (maxGpu.Max? && gpu >= maxGpu.n)
             || (maxSeconds.Max? && elapsed >= maxSeconds.n))
            ==> MayStart(calls, maxCalls, tokens, maxTokens, gpu, maxGpu, elapsed, maxSeconds) != Start
    ensures (if HopLands(hops + k, maxHops) then hops + k else hops) <= maxHops
  {
  }

  // A call starts whenever every budget has room: the check refuses nothing it need not.
  // P-bud-4
  lemma ACallStartsWhileEveryBudgetHasRoom(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                                           gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>)
    requires calls < maxCalls
    requires maxTokens.Unlimited? || tokens < maxTokens.n
    requires maxGpu.Unlimited? || gpu < maxGpu.n
    requires maxSeconds.Unlimited? || elapsed < maxSeconds.n
    ensures MayStart(calls, maxCalls, tokens, maxTokens, gpu, maxGpu, elapsed, maxSeconds) == Start
  {
  }
}
