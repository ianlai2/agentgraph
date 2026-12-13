"""Item E, the owner's rule: a test gate gives pass or fail only when it is isolated (it cannot write the
trusted tree, the registry, evidence or scoring code; no user credentials, no network), proven by a probe
with canaries. Until F2 proves one, no gate is: a passing gate counts only as "inconclusive (gate not
isolated)" and the human gate decides. The human's acceptance ends the run "accepted by the human gate
(test gate inconclusive)", never `done`. The one exception, agentgraph's own dogfood behind `--allow-full`,
reports "inconclusive (gate not isolated), accepted for dogfood", never a pass. A run whose verifier ran no
test gate ends `ungated`, never `done`.
"""

import json
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from agentgraph.core import Control, Limits, Node, RunResult
from agentgraph.core.orchestrator import (
    GATE_DOGFOOD,
    GATE_ISOLATED_PASS,
    GATE_NOT_ISOLATED,
    GateEntry,
    check_graph,
)

from .conftest import FnRunner, StepClock, act, drive, records
from .test_final_gate import finish_when_told, graph, handoff, verifier


def asks(orc, run_id):
    return [
        r["content"]
        for r in orc.store.db.execute(
            "SELECT content FROM messages WHERE run_id=? AND recipient='human' AND status='queued'", (run_id,)
        )
    ]


def test_a_passing_gate_that_is_not_isolated_waits_for_the_human(make_orc):
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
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
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    Control(orc.store).reject(row["id"], "the gate wrote outside its checkout")
    end = orc.store.db.execute("SELECT status, result FROM runs WHERE id=?", (row["id"],)).fetchone()
    assert end["status"] == "failed" and "rejected by the human gate" in end["result"]


def test_acceptance_is_refused_unless_the_run_waits_for_it_and_the_handoff_is_unchanged(make_orc):
    orc = graph(make_orc, verifier("pass", gate="inconclusive"), finish_when_told)
    row = drive(orc, "g", "c")
    with pytest.raises(ValueError, match="awaiting_acceptance"):
        Control(orc.store).accept(row["id"])  # an ungated run is not waiting for anyone
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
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
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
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


def test_a_failing_gate_still_blocks_and_a_same_vendor_pass_is_never_offered(make_orc):
    """Precedence: a failed gate blocks as before (not isolated never makes a result weaker); a same-vendor
    verdict ends `inconclusive` without asking; no gate ran ends `ungated`."""
    row = drive(graph(make_orc, verifier("pass", gate="fail"), finish_when_told), "g", "c")
    assert row["status"] not in ("awaiting_acceptance", "accepted", "done")
    orc = graph(make_orc, verifier("inconclusive (same vendor)", gate="pass"), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] == "inconclusive" and asks(orc, row["id"]) == []


@pytest.mark.parametrize("gate", ["inconclusive", "none"])
def test_a_run_whose_verifier_ran_no_test_gate_ends_ungated_never_done(make_orc, gate):
    row = drive(graph(make_orc, verifier("pass", gate=gate), finish_when_told), "g", "c")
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
        orc = graph(make_orc, verifier("pass", gate="pass", isolation=reported), finish_when_told)
        assert drive(orc, f"g-{reported}", "c")["status"] == "awaiting_acceptance", f"nothing recorded: {reported}"
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({entry}))
    for reported in (entry.key + " | substituted", None):
        orc = graph(make_orc, verifier("pass", gate="pass", isolation=reported), finish_when_told)
        assert drive(orc, f"h-{reported}", "c")["status"] == "awaiting_acceptance", f"not the entry: {reported}"
    orc = graph(make_orc, verifier("pass", gate="pass", isolation=entry.key), finish_when_told)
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
        ver = verifier("pass", gate="pass", isolation=reported, kernel=kernel, probe=probe)
        row = drive(graph(make_orc, ver, finish_when_told), f"k{n}", "c")
        assert row["status"] == status, (reported, kernel, probe)
    assert orchestrator.kernel_unseen(entry.key, "6.2-b") and not orchestrator.kernel_unseen(entry.key, "6.1-a")
    assert not orchestrator.kernel_unseen(entry.key + " | substituted", "6.2-b"), "no entry: nothing to probe"


def test_the_only_gate_recorded_isolated_is_the_reviewed_cached_entry():
    """Steering's limit: an entry comes only in its own PR, with the probe's evidence and the owner's review.
    The cached entry: the rootless podman gate with the dependency cache, from the base's probe run named in
    it (D4 point 6)."""
    from agentgraph.core import orchestrator
    from agentgraph.core.orchestrator import GateEntry

    reviewed = GateEntry(
        backend="podman-rootless",
        version="5.7.0",
        os="Linux",
        image="mirror.gcr.io/library/python@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016",
        flags="b19c969620634a97",
        probe="cce2f0e7a606e9e534897c38072bfcb403a7488a",
        ci_run="48757011328",
        commit="67bd12e2566ad224b6326e21ca245036343575d0",
        kernels=("7.0.0-1020-azure",),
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
        orc = graph(make_orc, verifier("pass", gate=claimed), finish_when_told)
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
        ver = verifier("pass", gate=weaker, isolation=entry.key, kernel="6.1-a")
        orc = graph(make_orc, ver, finish_when_told)
        row = drive(orc, "g", "c")
        assert row["status"] == "awaiting_acceptance", (weaker, row["status"], row["result"])
        assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"][-1] == GATE_NOT_ISOLATED


def test_a_plain_pass_in_the_record_counts_as_not_isolated(make_orc):
    """A record written before this change says `pass` without saying whether the gate was isolated; it is
    read as not isolated, so the human decides (the conservative reading)."""
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
    assert orc._final_gate_mark("pass", "pass") == orc._final_gate_mark("pass", GATE_NOT_ISOLATED)


def test_dogfood_is_an_operator_opt_in_behind_allow_full_and_is_never_a_pass(make_orc):
    with pytest.raises(ValueError, match="dogfood"):
        check_graph([Node("a", FnRunner(lambda inp, ctx: act()), "", can_finish=True)], Limits(dogfood=True))
    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    orc = make_orc(
        [
            Node("c", FnRunner(finish_when_told), "", ["i"], can_finish=True),
            Node("i", impl, "", ["v"]),
            Node("v", verifier("pass", gate="pass"), "", ["c"]),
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
        verifier("pass", gate="pass"),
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
    orc = graph(make_orc, verifier("pass", gate="pass"), finish_when_told)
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


def test_a_gate_whose_kernel_probe_reached_a_canary_waits_for_the_human_saying_nothing_was_tested(make_orc):
    """Gate wiring 1.2, D2: a kernel probe that reached a canary stops the test command. The verifier records
    `GATE_PROBE_FAILED`, an event names the canaries, and the human gate decides, dogfood included (a run
    whose tests never ran is never accepted for it); the question says the test command did not run."""
    from agentgraph.core.orchestrator import GATE_PROBE_FAILED

    from .test_final_gate import Verifier

    def run(inp, ctx):
        sha = json.loads(inp.artifacts["handoff"])["sha"]
        meta = {"verdict": "pass", "gate_result": GATE_PROBE_FAILED, "sha": sha, "gate_isolation": "k"}
        meta |= {"gate_kernel": "new", "gate_kernel_probe": "fail", "gate_probe_reached": "read:mailbox, signal:host"}
        return RunResult(act(send=[("c", "pass")]), meta)

    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    for dogfood in (False, True):
        clock = StepClock()

        def finishes(inp, ctx, clock=clock):
            out = finish_when_told(inp, ctx)
            if out["final"]:  # decided: from here time runs, so a final the gate refuses still ends the run
                clock.tick = 1000.0
            return out

        nodes = [
            Node("c", FnRunner(finishes), "", ["i"], can_finish=True),
            Node("i", impl, "", ["v"]),
            Node("v", Verifier(run), "", ["c"]),
        ]
        orc = make_orc(nodes, dogfood=dogfood, allow_full=dogfood, clock=clock, max_attempts=1)
        row = drive(orc, "g", "c")
        assert row["status"] == "awaiting_acceptance", (dogfood, dict(row))
        assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"] == [GATE_PROBE_FAILED]
        events = orc.store.db.execute(
            "SELECT agent, detail FROM events WHERE run_id=? AND kind='gate_probe_failed'", (row["id"],)
        ).fetchall()
        assert [tuple(e) for e in events] == [("v", "read:mailbox, signal:host")]
        (ask,) = asks(orc, row["id"])
        assert "test command did not run" in ask and "passed" not in ask, ask


_FIELDS = ("backend", "version", "OS", "image", "flags")


@settings(max_examples=600, deadline=None, derandomize=True)
@given(
    differ=st.sets(st.sampled_from(_FIELDS)),
    substituted=st.booleans(),
    kernel=st.sampled_from(["6.1-a", "6.2-b", ""]),
    probe=st.sampled_from([None, "clean", "fail", "inconclusive", "not run (no probe)"]),
    wired=st.booleans(),
    entries=st.integers(0, 2),
)
def test_the_reason_a_gate_is_not_isolated_is_none_exactly_when_it_is(
    differ, substituted, kernel, probe, wired, entries
):
    """Gate wiring 3.1, D3: one function says why a gate is not isolated, from the identity, the kernel release
    and the probe, in fixed words: no entry (and which fields differ from the nearest one, or that none is
    recorded), or a kernel release no clean probe covered with no probe wired, or a probe that was not clean.
    Its answer is None exactly when the gate counts as isolated; for the dry run a wired probe not yet run
    counts as clean."""
    from agentgraph.core import orchestrator
    from agentgraph.core.orchestrator import gate_isolated, gate_reason

    entry = GateEntry("podman-rootless", "5.7.0", "Linux", "image@sha256:0", "f" * 16, "p", "1", "0" * 40, ("6.1-a",))
    other = GateEntry("podman-rootless", "5.8.0", "Linux", "image@sha256:1", "f" * 16, "p", "2", "1" * 40, ("6.1-a",))
    parts = [("x" if f in differ else v) for f, v in zip(_FIELDS, entry.key.split(" | "), strict=True)]
    key = " | ".join(parts) + (" | substituted" if substituted else "")
    saved = orchestrator.ISOLATED_GATES
    orchestrator.ISOLATED_GATES = frozenset([entry, other][:entries])
    try:
        reason = gate_reason(key, kernel, probe, wired)
        ran = probe if probe is not None else ("clean" if wired else None)
        assert (reason is None) == gate_isolated(key, kernel, ran), reason
    finally:
        orchestrator.ISOLATED_GATES = saved
    unseen = kernel != "6.1-a"
    if entries == 0:
        assert reason == "no entry for this identity: none is recorded"
    elif entries == 1 and (differ or substituted):
        named = ", ".join(f for f in _FIELDS if f in differ) or "a substituted engine"
        assert reason == f"no entry for this identity (the nearest entry differs in {named})"
    elif not differ and not substituted and unseen:
        release = kernel or "unknown"
        if probe == "not run (no probe)" or (probe is None and not wired):
            assert reason == f"kernel {release} not covered and no probe wired"
        elif probe not in (None, "clean"):
            assert reason == f"kernel {release} not covered: its probe was {probe}"


def test_a_gate_not_isolated_says_why_in_an_event_and_in_the_humans_question(make_orc):
    """Gate wiring 3.3, D3: the verifier reports why its gate is not isolated (`gate_reason`, one fixed
    reason); the record's gate result keeps its fixed words, an event carries the reason, and the human
    gate's question says it."""
    from .test_final_gate import Verifier

    def run(inp, ctx):
        sha = json.loads(inp.artifacts["handoff"])["sha"]
        meta = {"verdict": "pass", "gate_result": "pass", "sha": sha, "gate_reason": "podman rootful"}
        return RunResult(act(send=[("c", "pass")]), meta)

    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    nodes = [
        Node("c", FnRunner(finish_when_told), "", ["i"], can_finish=True),
        Node("i", impl, "", ["v"]),
        Node("v", Verifier(run), "", ["c"]),
    ]
    orc = make_orc(nodes, clock=StepClock())
    row = drive(orc, "g", "c")
    assert row["status"] == "awaiting_acceptance", dict(row)
    assert [r["gate_result"] for r in records(orc, row["id"]) if r["agent"] == "v"] == [GATE_NOT_ISOLATED]
    events = orc.store.db.execute(
        "SELECT agent, detail FROM events WHERE run_id=? AND kind='gate_not_isolated'", (row["id"],)
    ).fetchall()
    assert [tuple(e) for e in events] == [("v", "podman rootful")]
    (ask,) = asks(orc, row["id"])
    assert "not isolated (podman rootful)" in ask, ask
    from agentgraph.console.server import Console  # the console shows both: the question and the event

    console = Console(orc.store.path, "t" * 32)
    try:
        shown: Any = console.get(f"/api/runs/{row['id']}")
    finally:
        console.control.store.close()
    assert any("not isolated (podman rootful)" in a["content"] for a in shown["asks"]), shown["asks"]
    assert ("gate_not_isolated", "podman rootful") in [(e["kind"], e["detail"]) for e in shown["events"]]
