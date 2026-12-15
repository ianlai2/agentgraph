"""Proof verification: the vendor gate no longer decides a pass.

A run with a verifier (the prover) ends done only on the checkers' `proved` for the handed-off commit and a
test gate proven isolated (decide.final_end, proofs/dafny/RunEnd.dfy). The vendor of any agent's model is recorded
and decides nothing: a same-vendor prover loads and its proof counts, and no agent's own `pass`, whatever
its vendor, ends a run. `--allow-same-vendor` is kept only as a recorded flag.
"""

import pytest

from agentgraph.core import Limits, Node, RunResult
from agentgraph.core.orchestrator import check_graph

from .conftest import FnRunner, act, drive, records
from .test_final_gate import PROOF, Verifier, handoff, isolated_gates  # noqa: F401 - the fixture is autouse

SHA = "a" * 40


def nodes(verdict: str, impl_vendor: str = "anthropic", prover_vendor: str = "anthropic", role: str = "verifier"):
    impl = FnRunner(
        lambda i, c: act(send=[("prover", "check it")], artifacts={"handoff": handoff(SHA)}), vendor=impl_vendor
    )

    def prove(inp, ctx):
        meta = {"verdict": verdict, "gate_result": "pass", "sha": SHA, "vendor": prover_vendor}
        meta |= {"gate_isolation": PROOF.key, "gate_kernel": PROOF.kernels[0]}
        # The agent's own word, as an artifact: it decides nothing.
        return RunResult(act(final="shipped", artifacts={"verdict": "pass: looks right"}), meta)

    prover = Verifier(prove, vendor=prover_vendor, role=role)
    return [
        Node("impl", impl, "", ["prover"], role="implementer"),
        Node("prover", prover, "", can_finish=True, role=role),
    ]


def test_a_same_vendor_prover_is_loaded_and_its_proof_decides(make_orc, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    orc = make_orc(nodes("proved"))
    row = drive(orc, "g", "impl")
    assert (row["status"], row["result"]) == ("done", "shipped")
    recs = [r for r in records(orc, row["id"]) if r["agent"] == "prover"]
    assert [(r["verdict"], r["vendor"]) for r in recs] == [("proved", "anthropic")]


@pytest.mark.parametrize("verdict", ["pass", "unreviewed", "failed"])
@pytest.mark.parametrize("vendors", [("anthropic", "openai"), ("anthropic", "anthropic")])
def test_no_agents_pass_ends_a_run_whatever_its_vendor(make_orc, verdict, vendors):
    """The agent's `pass` artifact, a `pass` in the record (the old verdict) and anything but `proved` refuse
    the final, with a prover of another vendor as with one of the same."""
    orc = make_orc(nodes(verdict, *vendors))
    row = drive(orc, "g", "impl")
    assert row["status"] not in ("done", "awaiting_acceptance", "accepted", "inconclusive")
    refused = [r for r in records(orc, row["id"]) if r["outcome"] == "invalid_action"]
    assert refused and all("not 'proved'" in r["detail"] for r in refused)


@pytest.mark.parametrize("role", ["verifier", "judge", "auditor"])
@pytest.mark.parametrize("model_vendor", ["anthropic", None])
def test_a_checker_of_any_vendor_or_none_is_loaded(role, model_vendor):
    """No refusal is left of the vendor gate: a same-vendor checker, or one whose vendor is unknown, loads."""
    check_graph(nodes("proved", prover_vendor=model_vendor, role=role), Limits())  # type: ignore[arg-type]


def test_the_override_is_only_recorded(make_orc):
    orc = make_orc(nodes("proved"), allow_same_vendor=True)
    row = drive(orc, "g", "impl")
    assert row["status"] == "done"
    assert {r["same_vendor_override"] for r in records(orc, row["id"])} == {1}
