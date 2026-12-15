"""Item E, the owner's rule: a test gate gives pass or fail only when it is isolated (it cannot write the
trusted tree, the registry, evidence or scoring code; no user credentials, no network), proven by a probe
with canaries. Until F2 proves one, no gate is: a passing gate counts only as "inconclusive (gate not
isolated)" and the human gate decides. The human's acceptance ends the run "accepted by the human gate
(test gate inconclusive)", never `done`. The one exception, agentgraph's own dogfood behind `--allow-full`,
reports "inconclusive (gate not isolated), accepted for dogfood", never a pass. A run whose verifier ran no
test gate ends `ungated`, never `done`.
"""

import json

import pytest

from agentgraph.core import Control, Limits, Node
from agentgraph.core.decide import final_end
from agentgraph.core.orchestrator import (
    GATE_DOGFOOD,
    GATE_ISOLATED_PASS,
    GATE_NOT_ISOLATED,
    GateEntry,
    check_graph,
)

from .conftest import FnRunner, act, drive, records
from .test_final_gate import finish_when_told, graph, handoff, verifier


def asks(orc, run_id):
    return [
        r["content"]
        for r in orc.store.db.execute(
            "SELECT content FROM messages WHERE run_id=? AND recipient='human' AND status='queued'", (run_id,)
        )
    ]


def test_a_passing_gate_that_is_not_isolated_waits_for_the_human(make_orc):
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] == "awaiting_acceptance", dict(row)
    assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"] == [GATE_NOT_ISOLATED]
    (ask,) = asks(orc, row["id"])
    assert "not isolated" in ask and "accept" in ask
    Control(orc.store).accept(row["id"])
    end = orc.store.db.execute("SELECT status, result FROM runs WHERE id=?", (row["id"],)).fetchone()
    assert (end["status"], end["result"]) == (
        "accepted",
        "[accepted by the human gate (test gate inconclusive)] shipped",
    )
    assert "pass" not in end["result"].replace("passed", "")
    assert asks(orc, row["id"]) == [], "the question is answered"


def test_the_human_may_reject_it(make_orc):
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    Control(orc.store).reject(row["id"], "the gate wrote outside its checkout")
    end = orc.store.db.execute("SELECT status, result FROM runs WHERE id=?", (row["id"],)).fetchone()
    assert end["status"] == "failed" and "rejected by the human gate" in end["result"]


def test_acceptance_is_refused_unless_the_run_waits_for_it_and_the_handoff_is_unchanged(make_orc):
    orc = graph(make_orc, verifier("proved", gate="inconclusive"), finish_when_told)
    row = drive(orc, "g", "c")
    with pytest.raises(ValueError, match="awaiting_acceptance"):
        Control(orc.store).accept(row["id"])  # an ungated run is not waiting for anyone
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    with orc.store.tx() as db:  # the handoff moved after the question was asked
        db.execute("UPDATE artifacts SET content=? WHERE run_id=? AND key='handoff'", (handoff("b" * 40), row["id"]))
    with pytest.raises(ValueError, match="handoff"):
        Control(orc.store).accept(row["id"])
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (row["id"],)).fetchone()[0] == (
        "awaiting_acceptance"
    )


def test_a_waiting_run_takes_no_more_actions_and_can_still_be_cancelled(make_orc):
    """While the human decides, nothing is claimed: a second `final` ends nothing, the run neither stalls nor
    spends its budget, and it can be cancelled."""
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    calls = orc.store.db.execute("SELECT calls FROM runs WHERE id=?", (row["id"],)).fetchone()[0]
    with pytest.raises(ValueError):
        orc.ping(row["id"], "c", "finish now")  # a steer cannot restart it either
    again = drive(orc, "g2", "c")  # workers run again, on another run, long enough to claim anything queued
    assert again["status"] == "awaiting_acceptance"
    now = orc.store.db.execute("SELECT status, calls FROM runs WHERE id=?", (row["id"],)).fetchone()
    assert (now["status"], now["calls"]) == ("awaiting_acceptance", calls)
    Control(orc.store).set_status(row["id"], "cancelled")
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (row["id"],)).fetchone()[0] == "cancelled"


@pytest.mark.parametrize("proof", ["unreviewed", "failed", "pass", "inconclusive (same vendor)"])
def test_a_failing_gate_still_blocks_and_an_unproved_pass_is_never_offered(make_orc, proof):
    """Precedence: a failed gate blocks as before (not isolated never makes a result weaker); a passing gate
    with any verdict but `proved` (the agent's own `pass` and the old same-vendor label included) refuses
    the final, so it never reaches the human; no gate ran ends `ungated`."""
    row = drive(graph(make_orc, verifier("proved", gate="fail"), finish_when_told), "g", "c")
    assert row["status"] not in ("awaiting_acceptance", "accepted", "done")
    orc = graph(make_orc, verifier(proof, gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] not in ("awaiting_acceptance", "accepted", "done") and asks(orc, row["id"]) == []


@pytest.mark.parametrize("gate", ["inconclusive", "none"])
def test_a_run_whose_verifier_ran_no_test_gate_ends_ungated_never_done(make_orc, gate):
    row = drive(graph(make_orc, verifier("proved", gate=gate), finish_when_told), "g", "c")
    assert (row["status"], row["result"]) == ("ungated", "[inconclusive: no test gate ran] shipped")


def test_a_graph_without_a_verifier_ends_ungated_never_done(make_orc):
    """Codex's whole-PR read of PR 5, row 1.2: a graph with no verifier ended `done`, a lone finishing node
    reporting success that no test gate ever checked. Nothing verified it, so it ends `ungated`, saying so."""
    orc = make_orc([Node("a", FnRunner(lambda inp, ctx: act(final="ok")), "", can_finish=True)])
    row = drive(orc, "g", "a")
    assert (row["status"], row["result"]) == ("ungated", "[inconclusive: no verifier in the graph] ok")


def test_only_a_gate_proven_isolated_passes(make_orc, monkeypatch):
    """Gate isolation 3.2: a gate counts as isolated only when the identity its verifier reported for this
    run is a recorded entry's; a key reported but not recorded, a substituted engine's, or none, waits for
    the human. Its pass is then recorded as such and the run ends `done`."""
    from agentgraph.core import orchestrator

    entry = GateEntry(
        "podman-rootless", "5.7.0", "Linux x", "image@sha256:0", "f" * 16, "p", "1", "0" * 40, ("test-kernel",)
    )
    for reported in (entry.key, entry.key + " | substituted", None):
        orc = graph(make_orc, verifier("proved", gate="pass", isolation=reported), finish_when_told)
        assert drive(orc, f"g-{reported}", "c")["status"] == "awaiting_acceptance", f"nothing recorded: {reported}"
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({entry}))
    for reported in (entry.key + " | substituted", None):
        orc = graph(make_orc, verifier("proved", gate="pass", isolation=reported), finish_when_told)
        assert drive(orc, f"h-{reported}", "c")["status"] == "awaiting_acceptance", f"not the entry: {reported}"
    orc = graph(make_orc, verifier("proved", gate="pass", isolation=entry.key), finish_when_told)
    row = drive(orc, "g2", "c")
    assert (row["status"], row["result"]) == ("done", "shipped")
    assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"][-1] == GATE_ISOLATED_PASS


def test_an_entry_covers_a_kernel_by_its_evidence_or_by_a_clean_probe_in_the_same_job(make_orc, monkeypatch):
    """The kernel rule: an entry pins backend, version, OS, image and flags, not the kernel release, which is
    evidence (the releases its clean probes ran on). On a release no clean probe covered, the verifier's
    short probe, run first in the same job, must be clean; a dirty, inconclusive or missing probe leaves the
    gate not isolated. A probe never stands in for the identity, and a seen release skips nothing else."""
    from agentgraph.core import orchestrator

    entry = GateEntry("podman-rootless", "5.7.0", "Linux", "image@sha256:0", "f" * 16, "p", "1", "0" * 40, ("6.1-a",))
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({entry}))
    cases = [
        (entry.key, "6.1-a", None, "done"),  # a release the entry's evidence covers: no probe needed
        (entry.key, "6.1-a", "fail", "done"),  # a covered release is not reopened by a probe
        (entry.key, "6.2-b", "clean", "done"),  # an unseen release, probed clean first in this job
        (entry.key, "6.2-b", None, "awaiting_acceptance"),  # unseen and not probed
        (entry.key, "6.2-b", "fail", "awaiting_acceptance"),  # a dirty probe
        (entry.key, "6.2-b", "inconclusive", "awaiting_acceptance"),
        (entry.key, "6.2-b", "not run (no probe)", "awaiting_acceptance"),
        (entry.key, "", "clean", "done"),  # an empty release is unseen; a clean probe still covers it
        (entry.key, "", None, "awaiting_acceptance"),
        (entry.key + " | substituted", "6.2-b", "clean", "awaiting_acceptance"),  # a probe is not an identity
        (entry.key.replace("5.7.0", "5.8.0"), "6.1-a", None, "awaiting_acceptance"),  # seen release, other engine
        (None, "6.1-a", "clean", "awaiting_acceptance"),
    ]
    for n, (reported, kernel, probe, status) in enumerate(cases):
        ver = verifier("proved", gate="pass", isolation=reported, kernel=kernel, probe=probe)
        row = drive(graph(make_orc, ver, finish_when_told), f"k{n}", "c")
        assert row["status"] == status, (reported, kernel, probe)
    assert orchestrator.kernel_unseen(entry.key, "6.2-b") and not orchestrator.kernel_unseen(entry.key, "6.1-a")
    assert not orchestrator.kernel_unseen(entry.key + " | substituted", "6.2-b"), "no entry: nothing to probe"


def test_the_only_gate_recorded_isolated_is_the_reviewed_entry():
    """Steering's limit: an entry comes only in its own PR, with the probe's evidence and the owner's review.
    Task 3.6's entry: the uncached rootless podman gate, from the base's probe run named in it (D4 point 6)."""
    from agentgraph.core import orchestrator

    reviewed = GateEntry(
        backend="podman-rootless",
        version="5.7.0",
        os="Linux",
        image="mirror.gcr.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
        flags="933702db903c54f5",
        probe="82e6793e3f760b5fb6ee81963a2a53634ff74aa8",
        ci_run="48703327025",
        commit="17f5a061b79c0e9f6408dd936ab367f990dda1e3",
        kernels=("7.0.0-1018-aws",),
    )
    assert frozenset({reviewed}) == orchestrator.ISOLATED_GATES


def test_an_entry_names_the_identity_the_way_the_backend_does():
    """Core cannot import the runners, so the entry's key and the backend's identity key are one format."""
    from agentgraph.runners.sandbox import Identity

    fields = ("podman-rootless", "5.7.0", "Linux", "image@sha256:0", "f" * 16)
    entry = GateEntry(*fields, probe="p", ci_run="1", commit="0" * 40, kernels=("6.1-a",))
    assert entry.key == Identity(*fields, kernel="6.1-a").key() == Identity(*fields, kernel="6.2-b").key()


def test_a_runner_cannot_name_its_own_pass_isolated_or_dogfood(make_orc):
    """Codex's whole-PR read of PR 5, row 1.4: only the exact string `pass` was read as a passing gate and
    replaced by what it counts as, so a runner reporting `pass (isolated)` itself, or the dogfood label, kept
    it, and its run ended `done` with no isolation proof recorded. Each passing label is the orchestrator's to
    give: whatever passing label a runner reports, its gate counts as this graph's passing gate does."""
    from agentgraph.core.orchestrator import GATE_DOGFOOD

    for claimed in (GATE_ISOLATED_PASS, GATE_DOGFOOD, GATE_NOT_ISOLATED):
        orc = graph(make_orc, verifier("proved", gate=claimed), finish_when_told)
        row = drive(orc, "g", "c")
        assert row["status"] == "awaiting_acceptance", (claimed, row["status"], row["result"])
        assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"][-1] == GATE_NOT_ISOLATED


def test_a_runner_never_gets_more_than_the_gate_it_reported(make_orc, monkeypatch):
    """Row 1.4, its other side: the orchestrator gives a passing label, and never one stronger than the runner
    reported. A runner whose isolation proof is recorded, reporting its gate not isolated (or the dogfood
    label), is not recorded as an isolated pass: its run still waits for the human."""
    from agentgraph.core import orchestrator
    from agentgraph.core.orchestrator import GATE_DOGFOOD

    entry = GateEntry("podman-rootless", "5.7.0", "Linux", "image@sha256:0", "f" * 16, "p", "1", "0" * 40, ("6.1-a",))
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({entry}))
    for weaker in (GATE_NOT_ISOLATED, GATE_DOGFOOD):
        ver = verifier("proved", gate=weaker, isolation=entry.key, kernel="6.1-a")
        orc = graph(make_orc, ver, finish_when_told)
        row = drive(orc, "g", "c")
        assert row["status"] == "awaiting_acceptance", (weaker, row["status"], row["result"])
        assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"][-1] == GATE_NOT_ISOLATED


def test_a_plain_pass_in_the_record_counts_as_not_isolated(make_orc):
    """A record written before this change says `pass` without saying whether the gate was isolated; it is
    read as not isolated, so the human decides (the conservative reading)."""
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    assert final_end("proved", "pass") == final_end("proved", GATE_NOT_ISOLATED) == "awaiting"
    row = drive(orc, "g", "c")
    assert row["status"] == "awaiting_acceptance"


def test_dogfood_is_an_operator_opt_in_behind_allow_full_and_is_never_a_pass(make_orc):
    with pytest.raises(ValueError, match="dogfood"):
        check_graph([Node("a", FnRunner(lambda inp, ctx: act()), "", can_finish=True)], Limits(dogfood=True))
    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    orc = make_orc(
        [
            Node("c", FnRunner(finish_when_told), "", ["i"], can_finish=True),
            Node("i", impl, "", ["v"]),
            Node("v", verifier("proved", gate="pass"), "", ["c"]),
        ],
        dogfood=True,
        allow_full=True,
    )
    row = drive(orc, "g", "c")
    assert (row["status"], row["result"]) == (
        "accepted",
        "[inconclusive (gate not isolated), accepted for dogfood] shipped",
    )
    assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"] == [GATE_DOGFOOD]
    assert asks(orc, row["id"]) == []


def test_an_action_cannot_claim_acceptance(make_orc):
    """Only the operator's Control call accepts: an agent's artifact or message naming acceptance is data."""
    orc = graph(
        make_orc,
        verifier("proved", gate="pass"),
        lambda inp, ctx: (
            act(final="shipped", artifacts={"acceptance": json.dumps({"accepted": True})})
            if any(m["from"] == "v" for m in inp.inbox)
            else act(send=[("i", "build it")])
        ),
    )
    assert drive(orc, "g", "c")["status"] == "awaiting_acceptance"


@pytest.mark.parametrize("decide", ["accept", "reject"])
def test_the_human_gates_end_and_its_event_are_one_commit(make_orc, monkeypatch, decide):
    """The audit of 1e2291e (`control.py` accept and reject): the run-end event was written after the
    transaction that ended the run, so a process that died between the two left a run ended at the human gate
    with no event, and notify never sent its notice. A failing event write now leaves the run waiting."""
    orc = graph(make_orc, verifier("proved", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    ctl = Control(orc.store)

    def dies(*a, **k):
        raise RuntimeError("the process died here")

    monkeypatch.setattr(orc.store, "log", dies)
    with pytest.raises(RuntimeError):
        ctl.accept(row["id"]) if decide == "accept" else ctl.reject(row["id"], "no")
    assert orc.store.db.execute("SELECT status FROM runs WHERE id=?", (row["id"],)).fetchone()[0] == (
        "awaiting_acceptance"
    )
