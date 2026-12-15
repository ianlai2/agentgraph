// The run-status decision: graph/agentgraph/core/decide.py `final_end`, which the orchestrator calls when an
// action asks to finish a run whose prover's latest record is for the current handoff.
// proofs/tests/test_agreement.py checks the Python against FinalEnd on every case.
module RunEnd {
  // The prover's verdict, from running the checkers read-only on the handed-off commit (never the agent's).
  datatype Proof = Proved | Failed | Unreviewed
  // The test gate, as the orchestrator labels it.
  datatype Gate = IsolatedPass | NotIsolatedPass | DogfoodPass | NoGate | GateFail
  // How the run ends: Refused means the final is refused and the run goes on.
  datatype End = Done | Awaiting | AcceptedDogfood | Ungated | Refused

  function FinalEnd(p: Proof, g: Gate): End
  {
    if p != Proved then Refused
    else match g
      case GateFail => Refused
      case NoGate => Ungated
      case IsolatedPass => Done
      case DogfoodPass => AcceptedDogfood
      case NotIsolatedPass => Awaiting
  }

  // A run ends done only on proved plus a passing test gate proven isolated.
  // P-end-1
  lemma DoneOnlyOnProvedAndAnIsolatedPass(p: Proof, g: Gate)
    ensures FinalEnd(p, g) == Done <==> (p == Proved && g == IsolatedPass)
  {
  }

  // Nothing but proved lets a run end at all; a failing gate never does.
  // P-end-2
  lemma OnlyProvedEnds(p: Proof, g: Gate)
    ensures p != Proved ==> FinalEnd(p, g) == Refused
    ensures g == GateFail ==> FinalEnd(p, g) == Refused
  {
  }

  // A gate not proven isolated waits for the human; dogfood is accepted, never done.
  // P-end-3
  lemma AGateNotIsolatedNeverEndsDone(p: Proof, g: Gate)
    ensures g in {NotIsolatedPass, DogfoodPass, NoGate} ==> FinalEnd(p, g) != Done
  {
  }
}
