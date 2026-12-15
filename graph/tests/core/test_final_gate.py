"""Review risk 7: in a graph with a verifier, a run ends only on a passing verdict for the current handoff.

The test gate and verdict were recorded but not enforced: a coordinator could send `final` before the
verifier ran, or after a `fail`. Now a `final` needs the latest verifier verdict to be `proved` (proof
verification: the checkers' verdict, never the agent's), its gate
not failed, and its SHA the one the current handoff names. A graph with no verifier is unaffected.
"""

import json
import re
from dataclasses import dataclass, field

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from agentgraph.core import Node, RunResult
from agentgraph.core.orchestrator import GateEntry

from .conftest import FnRunner, StepClock, act, drive, records


def handoff(sha: str) -> str:
    return json.dumps({"branch": "c", "sha": sha})


@dataclass
class Verifier(FnRunner):
    """Reports the recorded test entry as its gate's identity unless its result names one (G6: these tests
    are about when a final may go, so a passing gate here counts as isolated, as it did before 3.2)."""

    role: str = "verifier"
    requires: dict[str, list[str]] = field(default_factory=lambda: {"handoff": ["branch", "sha"]})

    def run(self, inp, ctx):
        res = super().run(inp, ctx)
        if isinstance(res, RunResult):
            res.meta.setdefault("gate_isolation", PROOF.key)
            res.meta.setdefault("gate_kernel", PROOF.kernels[0])  # a release the entry's evidence covers
        return res


@pytest.fixture(autouse=True)
def isolated_gates(monkeypatch):
    """These tests are about when a final may go, not about isolation: their gate is taken as proven."""
    from agentgraph.core import orchestrator

    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({PROOF}))


# A recorded entry for these tests only; the verifier below reports its key unless told otherwise.
PROOF = GateEntry("test", "1", "test", "image", "flags", "test", "0", "0" * 40, kernels=("test-kernel",))


def verifier(
    verdict: str,
    gate: str | None = "pass",
    sha: str | None = None,
    isolation: str | None = PROOF.key,
    kernel: str = "test-kernel",
    probe: str | None = None,
):
    def run(inp, ctx):
        seen = json.loads(inp.artifacts["handoff"])["sha"]
        meta = {"verdict": verdict, "gate_result": gate, "sha": sha or seen, "gate_isolation": isolation}
        meta |= {"gate_kernel": kernel, "gate_kernel_probe": probe}
        return RunResult(act(send=[("c", verdict)]), meta)

    return Verifier(run)


def graph(make_orc, ver, coord):
    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    return make_orc(
        [
            Node("c", FnRunner(coord), "", ["i"], can_finish=True),
            Node("i", impl, "", ["v"]),
            Node("v", ver, "", ["c"]),
        ]
    )


def finish_when_told(inp, ctx):
    if any(m["from"] == "v" for m in inp.inbox):
        return act(final="shipped")
    return act(send=[("i", "build it")])


def test_a_run_ends_on_a_passing_verdict(make_orc):
    row = drive(graph(make_orc, verifier("proved"), finish_when_told), "g", "c")
    assert (row["status"], row["result"]) == ("done", "shipped")


def test_final_before_any_verdict_is_rejected(make_orc):
    def eager(inp, ctx):
        if ctx.attempt == 1 and not any(m["from"] == "v" for m in inp.inbox):
            return act(final="shipped without review")
        return finish_when_told(inp, ctx)

    orc = graph(make_orc, verifier("proved"), eager)
    row = drive(orc, "g", "c")
    recs = records(orc, row["id"])
    assert (recs[0]["agent"], recs[0]["outcome"]) == ("c", "invalid_action")
    assert "verdict" in recs[0]["detail"]
    assert (row["status"], row["result"]) == ("done", "shipped")  # only after the verifier passed it


def test_a_failing_verdict_or_gate_blocks_final(make_orc):
    for ver in (verifier("fail"), verifier("proved", gate="fail")):
        orc = graph(make_orc, ver, finish_when_told)
        row = drive(orc, "g", "c")
        assert row["status"] != "done"
        assert any(r["outcome"] == "invalid_action" and "verdict" in r["detail"] for r in records(orc, row["id"]))
        orc.close()


def test_a_verdict_on_an_older_handoff_does_not_count(make_orc):
    orc = graph(make_orc, verifier("proved", sha="b" * 40), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] != "done"
    # refused for naming another commit, not because neither id parses (codex round 11)
    assert any(r["outcome"] == "invalid_action" and "now names" in r["detail"] for r in records(orc, row["id"]))


def test_a_graph_without_a_verifier_finishes_freely(make_orc):
    orc = make_orc([Node("a", FnRunner(lambda inp, ctx: act(final="ok")), "", can_finish=True)])
    assert drive(orc, "g", "a")["status"] == "ungated"


def test_a_verdict_from_a_rejected_call_does_not_count(make_orc):
    """Risk 7: a verifier call whose action was rejected still leaves a record with its verdict. Only
    verdicts from applied calls count, so a rejected `pass` can't stand in for the applied `fail`."""
    calls = []

    def ver(inp, ctx):
        calls.append(1)
        if len(calls) == 1:
            return RunResult(act(send=[("c", "fail")]), {"verdict": "fail", "gate_result": "pass", "sha": "a" * 40})
        if len(calls) == 2:  # `i` is not one of v's edges: the call is rejected, its verdict recorded
            return RunResult(act(send=[("i", "pass")]), {"verdict": "proved", "gate_result": "pass", "sha": "a" * 40})
        return act(send=[("c", "still looking")])

    def coord(inp, ctx):
        said = [m["content"] for m in inp.inbox if m["from"] == "v"]
        if "still looking" in said:
            return act(final="shipped")
        return act(send=[("i", "fix it" if said else "build it")])

    orc = graph(make_orc, Verifier(ver), coord)
    row = drive(orc, "g", "c")
    outcomes = [(r["agent"], r["verdict"], r["outcome"]) for r in records(orc, row["id"])]
    assert ("v", "proved", "edge_violation") in outcomes  # the scenario happened
    assert row["status"] != "done"


def test_a_verdict_that_does_not_say_whether_a_gate_ran_blocks_final(make_orc):
    """Steering's re-review, risk 6: a NULL gate let `final` through. A verifier states `pass`, `fail` or
    `none` (no test command); saying nothing is not a gate that passed."""
    orc = graph(make_orc, verifier("proved", gate=None), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] != "done"
    assert any("gate" in (r["detail"] or "") for r in records(orc, row["id"]) if r["outcome"] == "invalid_action")


@pytest.mark.parametrize("gate", ["inconclusive", "none"])  # `none`: what records said before runner hardening
def test_a_run_may_end_without_a_test_gate_and_says_so(make_orc, gate):
    """Steering's addendum, point 1: a run that ends without a test gate is inconclusive, not a pass. It may still
    end (D-away-19, the user's call), but its result says so, wherever it is read, and (item E) it ends with
    its own status, `ungated`, never `done`."""
    orc = graph(make_orc, verifier("proved", gate=gate), finish_when_told)
    row = drive(orc, "g", "c")
    assert (row["status"], row["result"]) == ("ungated", "[inconclusive: no test gate ran] shipped")
    events = [dict(e) for e in orc.store.db.execute("SELECT kind, detail FROM events WHERE run_id=?", (row["id"],))]
    assert any("without a test gate" in e["detail"] for e in events), events


@dataclass
class Producer(FnRunner):
    produces: frozenset = frozenset({"handoff"})


def test_a_final_is_checked_against_the_board_its_own_action_leaves(make_orc):
    """Codex round 9, row 3: a finishing node that also produces the handoff replaced it in the action that
    finished, and the `final` was checked against the board from before that action, so the run ended on a
    verdict for another commit (and the human gate would snapshot the replacement). A `final` is now checked
    against the board as it will be once its own action is applied."""

    def coord(inp, ctx):
        if not any(m["from"] == "v" for m in inp.inbox):
            return act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)})
        if ctx.attempt == 1:  # finish, and swap the verified commit for another in the same action
            return act(final="shipped", artifacts={"handoff": handoff("b" * 40)})
        return act(final="shipped")

    orc = make_orc(
        [
            Node("c", Producer(coord), "", ["v"], can_finish=True),
            Node("v", verifier("proved"), "", ["c"]),
        ]
    )
    row = drive(orc, "g", "c")
    swapped = [r for r in records(orc, row["id"]) if r["agent"] == "c"][1]
    assert swapped["outcome"] == "invalid_action" and "now names" in swapped["detail"], swapped["detail"]
    art = orc.store.db.execute("SELECT content FROM artifacts WHERE run_id=? AND key='handoff'", (row["id"],))
    assert json.loads(art.fetchone()["content"])["sha"] == "a" * 40
    assert (row["status"], row["result"]) == ("done", "shipped")


@pytest.mark.parametrize(
    "replacement",
    ["{}", "not json", "[]", '{"sha": ""}', '{"sha": 7}', '{"sha": null}'],
    ids=["no-sha", "not-json", "not-an-object", "empty-sha", "number-sha", "null-sha"],
)
def test_a_final_whose_handoff_names_no_commit_is_refused(make_orc, replacement):
    """Codex round 10, row 1: the round 9 row 3 fix compared the verdict's commit with the handoff's only
    when the handoff's SHA could be read, so a `final` that replaced the handoff with `{}` or with text
    that is not JSON ended the run on a verdict for a commit nothing names any more. A handoff the
    verifier needs that names no commit as a non-empty string now refuses the `final`."""

    def coord(inp, ctx):
        if not any(m["from"] == "v" for m in inp.inbox):
            return act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)})
        if ctx.attempt == 1:
            return act(final="shipped", artifacts={"handoff": replacement})
        return act(final="shipped")

    orc = make_orc(
        [
            Node("c", Producer(coord), "", ["v"], can_finish=True),
            Node("v", verifier("proved"), "", ["c"]),
        ]
    )
    row = drive(orc, "g", "c")
    refused = [r for r in records(orc, row["id"]) if r["agent"] == "c"][1]
    assert refused["outcome"] == "invalid_action" and "names no commit" in refused["detail"], refused["detail"]
    assert (row["status"], row["result"]) == ("done", "shipped")


@pytest.mark.parametrize(
    ("said", "ends"),
    [
        ("a" * 40, "done"),
        ("a" * 7, "refused"),
        ("a" * 39, "refused"),
        ("A" * 40, "refused"),
        ("a" * 40 + "\n", "refused"),
    ],
)
def test_a_verdict_counts_for_a_handoff_only_by_its_full_commit_id(make_orc, said, ends):
    """Codex round 11, row 2: round 10 let a prefix of seven characters or more count, a heuristic that still
    let one verdict stand for many commits. Only a full 40-character lowercase hex id is a commit, on both
    sides; a prefix, another case or a trailing newline is no commit."""

    def coord(inp, ctx):
        if not any(m["from"] == "v" for m in inp.inbox):
            return act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)})
        return act(final="shipped")

    def run(inp, ctx):
        return RunResult(act(send=[("c", "pass")]), {"verdict": "proved", "gate_result": "pass", "sha": said})

    orc = make_orc(
        [
            Node("c", Producer(coord), "", ["v"], can_finish=True),
            Node("v", Verifier(run), "", ["c"]),
        ]
    )
    row = drive(orc, "g", "c")
    if ends == "done":
        assert (row["status"], row["result"]) == ("done", "shipped")
    else:
        assert row["status"] != "done"
        assert any(
            r["outcome"] == "invalid_action" and "verdict is for" in r["detail"] for r in records(orc, row["id"])
        )


FULL = re.compile(r"[0-9a-f]{40}")
SHA = "0123456789abcdef0123456789abcdef01234567"
ids = st.one_of(
    st.text(),
    st.from_regex(r"[0-9a-fA-F]{0,42}\n?", fullmatch=True),
    st.integers(0, 40).map(lambda n: SHA[:n]),
    st.sampled_from([SHA, SHA.upper(), SHA + "\n", " " + SHA, SHA[:-1] + "g"]),
    st.none(),
    st.integers(),
)


full_ids = st.from_regex(r"[0-9a-f]{40}", fullmatch=True)
ids = st.one_of(ids, full_ids)
# Pairs drawn apart almost never agree, so equal pairs and pairs of two full ids are drawn on purpose
pairs = st.one_of(st.tuples(ids, ids), ids.map(lambda v: (v, v)), st.tuples(full_ids, full_ids))


@settings(max_examples=500, deadline=None, derandomize=True)
@given(pairs)
def test_two_commit_ids_match_only_when_both_are_the_same_full_id(pair):
    """Codex round 11, rows 2 and 3, by design: one function reads a commit id, a full 40-character
    lowercase hex string or nothing, and two match only when both are that and equal. Checked over arbitrary
    strings, prefixes, other cases, padding and non-strings, not over the cases the fix was written for."""
    from agentgraph.core.orchestrator import _same_commit, parse_commit

    a, b = pair
    ok = isinstance(a, str) and FULL.fullmatch(a) is not None
    assert parse_commit(a) == (a if ok else None)
    assert _same_commit(a, b) is (ok and a == b)


@pytest.mark.parametrize(("final_approval", "ends"), [(None, "done"), ("{}", "refused"), ("not json", "refused")])
def test_a_verifier_may_require_an_artifact_that_carries_no_commit(make_orc, final_approval, ends):
    """Codex round 11, row 3: every artifact a verifier required was read for a SHA, so one that requires an
    approval or a config with none could never let a run finish. Only the handoff carries the commit; any
    other required artifact is checked for the fields it declares, as the finishing action leaves it."""

    def coord(inp, ctx):
        if not any(m["from"] == "v" for m in inp.inbox):
            arts = {"handoff": handoff("a" * 40), "approval": json.dumps({"by": "operator"})}
            return act(send=[("v", "verify")], artifacts=arts)
        return act(final="shipped", artifacts={"approval": final_approval} if final_approval else None)

    ver = verifier("proved")
    ver.requires = {"handoff": ["branch", "sha"], "approval": ["by"]}
    orc = make_orc([Node("c", Producer(coord), "", ["v"], can_finish=True), Node("v", ver, "", ["c"])])
    row = drive(orc, "g", "c")
    if ends == "done":
        assert (row["status"], row["result"]) == ("done", "shipped"), dict(row)
    else:
        assert row["status"] != "done"
        assert any(r["outcome"] == "invalid_action" and "approval" in r["detail"] for r in records(orc, row["id"]))


def test_a_verifier_that_declares_no_input_cannot_back_a_final(make_orc):
    """Codex round 10, row 1's sweep: the verdict's commit was compared with each input the verifiers
    declare, so a verifier that declared none had its verdict compared with nothing and counted for any
    commit. Its verdict is for no handoff, so it backs no `final`."""

    def run(inp, ctx):
        return RunResult(act(send=[("c", "pass")]), {"verdict": "proved", "gate_result": "pass", "sha": "a" * 40})

    orc = graph(make_orc, Verifier(run, requires={}), finish_when_told)
    row = drive(orc, "g", "c")
    assert row["status"] != "done"
    assert any(
        r["outcome"] == "invalid_action" and "declares no 'handoff'" in r["detail"] for r in records(orc, row["id"])
    )


def test_a_final_is_not_applied_once_its_handoff_was_replaced(make_orc):
    """P-gate-2 (FinalGate.tla, seeded bug "norecheck"): a final was checked against the handoff, then the
    call waited for its heartbeat before the action was applied, and a new handoff landing in that window
    left the run `done` on a verdict for the old commit. The transaction that applies the final reads the
    handoff again: the final is not applied, and its retry is refused for the commit it no longer names."""
    impl = FnRunner(lambda inp, ctx: act(send=[("v", "verify")], artifacts={"handoff": handoff("a" * 40)}))
    nodes = [
        Node("c", FnRunner(finish_when_told), "", ["i"], can_finish=True),
        Node("i", impl, "", ["v"]),
        Node("v", verifier("proved"), "", ["c"]),
    ]
    clock = StepClock()
    orc = make_orc(nodes, clock=clock)
    validate, apply = orc._validate, orc._apply

    def then_a_new_handoff_lands(node, action, run_id, meta=None):
        checked = validate(node, action, run_id, meta)
        if checked.get("final"):  # another action lands between the check and the apply
            orc.store.db.execute(
                "UPDATE artifacts SET content=? WHERE run_id=? AND key='handoff'", (handoff("b" * 40), run_id)
            )
        return checked

    def decided(*args, **kwargs):
        got = apply(*args, **kwargs)
        if got[0] == "handoff_moved":
            clock.tick = 1000.0  # decided: from here time runs, so the refused retries dead-letter and the run ends
        return got

    orc._validate = then_a_new_handoff_lands  # type: ignore[method-assign]
    orc._apply = decided  # type: ignore[method-assign]
    row = drive(orc, "g", "c")
    assert row["status"] != "done"
    outcomes = [(r["agent"], r["outcome"]) for r in records(orc, row["id"])]
    assert ("c", "handoff_moved") in outcomes
