// Prints the Dafny functions' answers over a generated grid, one case a line, for
// proofs/tests/test_agreement.py to compare with the Python the orchestrator calls. Not a proof: it lives
// outside proofs/dafny, so check_proofs neither verifies nor maps it.
include "../dafny/Budget.dfy"
include "../dafny/RunEnd.dfy"

module Agreement {
  import B = Budget
  import R = RunEnd

  method Main() {
    var ints := [0, 1, 2];
    var lims: seq<B.Limit<int>> := [B.Unlimited, B.Max(1), B.Max(2)];
    var rlims: seq<B.Limit<real>> := [B.Unlimited, B.Max(1.0), B.Max(2.0)];
    var i0 := 0;
    while i0 < 3 {
      var i1 := 0;
      while i1 < 3 {
        var i2 := 0;
        while i2 < 3 {
          var i3 := 0;
          while i3 < 3 {
            var i4 := 0;
            while i4 < 3 {
              var i5 := 0;
              while i5 < 3 {
                var i6 := 0;
                while i6 < 3 {
                  var i7 := 0;
                  while i7 < 3 {
                    var w := B.MayStart(ints[i0], ints[i1], ints[i2], lims[i3],
                                        ints[i4] as real, rlims[i5], ints[i6] as real, rlims[i7]);
                    print "budget ", i0, " ", i1, " ", i2, " ", i3, " ", i4, " ", i5, " ", i6, " ", i7, " ", W(w), "\n";
                    i7 := i7 + 1;
                  }
                  i6 := i6 + 1;
                }
                i5 := i5 + 1;
              }
              i4 := i4 + 1;
            }
            i3 := i3 + 1;
          }
          i2 := i2 + 1;
        }
        i1 := i1 + 1;
      }
      i0 := i0 + 1;
    }
    var h := 0;
    while h < 5 {
      var m := 0;
      while m < 5 {
        print "hops ", h, " ", m, " ", if B.HopLands(h, m) then "lands" else "refused", "\n";
        m := m + 1;
      }
      h := h + 1;
    }
    var proofs := [R.Proved, R.Failed, R.Unreviewed];
    var gates := [R.IsolatedPass, R.NotIsolatedPass, R.DogfoodPass, R.NoGate, R.GateFail];
    var p := 0;
    while p < 3 {
      var g := 0;
      while g < 5 {
        print "end ", P(proofs[p]), " ", G(gates[g]), " ", E(R.FinalEnd(proofs[p], gates[g])), "\n";
        g := g + 1;
      }
      p := p + 1;
    }
  }

  function W(w: B.Why): string {
    match w case Start => "start" case Wall => "wall" case Calls => "calls" case Tokens => "tokens" case Gpu => "gpu"
  }
  function P(p: R.Proof): string {
    match p case Proved => "proved" case Failed => "failed" case Unreviewed => "unreviewed"
  }
  function G(g: R.Gate): string {
    match g
    case IsolatedPass => "isolated" case NotIsolatedPass => "not_isolated" case DogfoodPass => "dogfood"
    case NoGate => "none" case GateFail => "fail"
  }
  function E(e: R.End): string {
    match e
    case Done => "done" case Awaiting => "awaiting" case AcceptedDogfood => "accepted_dogfood"
    case Ungated => "ungated" case Refused => "refused"
  }
}
