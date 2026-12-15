// The proofs of the statements in Budget_spec.dfy. Only lemma bodies belong here.
include "Budget_spec.dfy"

module BudgetProof refines BudgetSpec {
  lemma NoCallStartsAfterTheBudgetIsSpent(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                                          gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>)
  { }

  lemma ACallStartsWhileEveryBudgetHasRoom(calls: int, maxCalls: int, tokens: int, maxTokens: Limit<int>,
                                           gpu: real, maxGpu: Limit<real>, elapsed: real, maxSeconds: Limit<real>)
  { }

  lemma OneActionNeverLandsPastTheHopLimit(hops: int, k: nat, maxHops: int)
  { }
}
