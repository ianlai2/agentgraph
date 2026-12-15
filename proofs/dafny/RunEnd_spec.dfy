// The run-status decision, the statements. Changing anything in this file is a change of statement and needs
// the owner's accept under "## Spec review". The proofs are in RunEnd_proof.dfy.
//
// The model of the code: graph/agentgraph/core/decide.py `final_end`, which the orchestrator calls when an
// action asks to finish a run whose prover's latest record is for the current handoff.
abstract module RunEndSpec {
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
  lemma DoneOnlyOnProvedAndAnIsolatedPass(p: Proof, g: Gate)
    ensures FinalEnd(p, g) == Done <==> (p == Proved && g == IsolatedPass)

  // Nothing but proved lets a run end at all; a failing gate never does.
  lemma OnlyProvedEnds(p: Proof, g: Gate)
    ensures p != Proved ==> FinalEnd(p, g) == Refused
    ensures g == GateFail ==> FinalEnd(p, g) == Refused

  // A gate not proven isolated waits for the human; dogfood is accepted, never done.
  lemma AGateNotIsolatedNeverEndsDone(p: Proof, g: Gate)
    ensures g in {NotIsolatedPass, DogfoodPass, NoGate} ==> FinalEnd(p, g) != Done
}
