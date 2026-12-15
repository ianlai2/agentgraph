// The proofs of the statements in RunEnd_spec.dfy. Only lemma bodies belong here.
include "RunEnd_spec.dfy"

module RunEndProof refines RunEndSpec {
  lemma DoneOnlyOnProvedAndAnIsolatedPass(p: Proof, g: Gate) { }
  lemma OnlyProvedEnds(p: Proof, g: Gate) { }
  lemma AGateNotIsolatedNeverEndsDone(p: Proof, g: Gate) { }
}
