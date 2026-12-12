"""C23: a node's inputs are a precondition, checked in code (from the first real claude run).

A runner may declare `requires = {artifact_key: [fields]}`: the JSON artifact it needs before
it can do anything. The orchestrator then (1) rejects a send to that node while the artifact
is missing, naming what is missing, and (2) never invokes the node without it: such a message
is dead-lettered once, without spending a call. A runner that finds its input missing anyway
raises `PreconditionMissing`, which is not retried.
"""

import json
from dataclasses import dataclass, field

import pytest

from agentgraph.core import Node, PreconditionMissing
from agentgraph.core.prompt import render_prompt

from .conftest import FnRunner, act, drive, messages, records

HANDOFF = json.dumps({"branch": "change", "sha": "a" * 40})


@dataclass
class GatedRunner(FnRunner):
    requires: dict[str, list[str]] = field(default_factory=lambda: {"handoff": ["branch", "sha"]})


def verifier():
    return GatedRunner(lambda inp, ctx: act(final="verified " + json.loads(inp.artifacts["handoff"])["sha"][:7]))


def test_a_send_to_a_node_whose_input_is_missing_is_rejected_by_name(make_orc):
    def impl(inp, ctx):
        if ctx.attempt == 1:
            return act(send=[("v", "please verify")])  # forgot the handoff
        if ctx.attempt == 2:
            return act(send=[("v", "please verify")], artifacts={"handoff": json.dumps({"branch": "change"})})
        return act(send=[("v", "please verify")], artifacts={"handoff": HANDOFF})

    i, v = FnRunner(impl), verifier()
    orc = make_orc([Node("i", i, "", ["v"]), Node("v", v, "", can_finish=True)])
    row = drive(orc, "g", "i")
    assert row["status"] == "ungated" and row["result"] == "[inconclusive: no verifier in the graph] verified aaaaaaa"
    recs = records(orc, row["id"])
    assert [(r["agent"], r["outcome"]) for r in recs] == [
        ("i", "invalid_action"),
        ("i", "invalid_action"),
        ("i", "ok"),
        ("v", "ok"),
    ]
    assert "'handoff'" in recs[0]["detail"] and "missing" in recs[0]["detail"]
    assert "'sha'" in recs[1]["detail"] and "'branch'" not in recs[1]["detail"]
    assert len(v.calls) == 1  # the verifier never ran without its input


def test_a_retry_is_told_why_the_previous_attempt_was_rejected(make_orc):
    def impl(inp, ctx):
        if ctx.attempt == 1:
            return act(send=[("v", "please verify")])
        return act(send=[("v", "please verify")], artifacts={"handoff": HANDOFF})

    i = FnRunner(impl)
    orc = make_orc([Node("i", i, "", ["v"]), Node("v", verifier(), "", can_finish=True)])
    assert drive(orc, "g", "i")["status"] == "ungated"
    first, second = i.calls
    assert first.retry_error == ""
    assert "'handoff'" in second.retry_error
    assert "previous attempt" in render_prompt(second) and "'handoff'" in render_prompt(second)


def test_a_node_is_never_invoked_without_its_input_and_no_call_is_spent(make_orc):
    v = verifier()
    orc = make_orc([Node("v", v, "", can_finish=True)], max_attempts=5)
    row = drive(orc, "g", "v")  # the operator starts the run at the verifier, with no handoff
    assert row["status"] == "dead_lettered"
    assert v.calls == [] and row["calls"] == 0 and records(orc, row["id"]) == []
    (m,) = messages(orc, row["id"])
    assert m["status"] == "dead" and m["attempts"] == 1 and "'handoff'" in m["error"]


def test_a_runner_that_finds_its_input_missing_is_not_retried(make_orc):
    def fn(inp, ctx):
        raise PreconditionMissing("no handoff to verify")

    r = FnRunner(fn)
    orc = make_orc([Node("v", r, "", can_finish=True)], max_attempts=5)
    row = drive(orc, "g", "v")
    assert row["status"] == "dead_lettered" and row["calls"] == 1 and len(r.calls) == 1
    assert [x["outcome"] for x in records(orc, row["id"])] == ["precondition_missing"]
    (m,) = messages(orc, row["id"])
    assert m["status"] == "dead" and "no handoff" in m["error"]


def test_a_ping_to_a_node_whose_input_is_missing_is_refused(make_orc, tmp_path):
    """Review risk 9: the console and `graph ping` reach any agent, so they must check its inputs too.
    The check works from any process: the inputs a node declares are stored with it."""
    from agentgraph.core import Control, Store

    orc = make_orc([Node("i", FnRunner(lambda inp, ctx: act()), "", ["v"]), Node("v", verifier(), "", can_finish=True)])
    run = orc.control.start_run("g", "i")
    other = Control(Store(str(tmp_path / "mailbox.db")))  # another process, as the console would be
    with pytest.raises(ValueError, match="'handoff' is missing"):
        other.ping(run, "v", "please verify")
    with orc.store.tx() as db:
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?)", (run, "handoff", HANDOFF, "i", 0.0))
    other.ping(run, "v", "please verify")  # with its input present, the steer goes through
    other.store.close()


def test_a_steer_answers_only_the_agent_it_is_sent_to(make_orc):
    """Review risk 9: a steer to one agent used to mark every agent's question to you as answered."""
    from agentgraph.core.control import HUMAN, _enqueue

    orc = make_orc(
        [Node("a", FnRunner(lambda inp, ctx: act()), "", ["b"]), Node("b", FnRunner(lambda inp, ctx: act()), "")]
    )
    run = orc.control.start_run("g", "a")
    with orc.store.tx() as db:
        _enqueue(db, run, "a", HUMAN, "a asks: which dataset?")
        _enqueue(db, run, "b", HUMAN, "b asks: which seed?")
    orc.control.ping(run, "a", "use the small one")
    open_qs = [
        r["sender"]
        for r in orc.store.db.execute("SELECT sender FROM messages WHERE recipient=? AND status='queued'", (HUMAN,))
    ]
    assert open_qs == ["b"]


def test_the_mailbox_may_not_sit_inside_an_agents_working_directory(tmp_path):
    """Review checkpoint 7.2: the console token and every message live next to the mailbox. A contained
    agent can read its whole working directory, so the mailbox must be outside every one of them."""
    from agentgraph.core import Orchestrator

    work = tmp_path / "repo"
    (work / "data").mkdir(parents=True)
    node = Node("coder", FnRunner(lambda inp, ctx: act()), "", workdir=str(work))
    with pytest.raises(ValueError, match="coder") as e:
        Orchestrator([node], str(work / "data" / "agentgraph.db"))
    assert "console token" in str(e.value) and "--db" in str(e.value)
    (tmp_path / "elsewhere").mkdir()
    orc = Orchestrator([node], str(tmp_path / "elsewhere" / "agentgraph.db"))  # outside: fine
    orc.close()


@dataclass
class NeedsGate(FnRunner):
    requires: dict[str, list[str]] = field(default_factory=lambda: {"gate": ["result"]})


def test_a_required_artifact_reaches_its_node_whole_however_large_and_unreferenced(make_orc):
    """Steering, after the template's live runs: its finisher "saw only the start" of the gate artifact. The
    prompt's index shows each artifact's size and its first 80 characters, a preview of the board; only an
    artifact referenced as `key` was inlined, and that cut at 12000 characters without a mark. An artifact
    the node requires is now inlined whole, referenced or not."""
    gate = json.dumps({"result": "fail", "log": "line of output " * 2000 + "THE-END"})
    seen = []
    finisher = NeedsGate(lambda inp, ctx: seen.append(inp) or act(final="read it"))
    src = FnRunner(lambda inp, ctx: act(send=[("fin", "done")], artifacts={"gate": gate}))
    row = drive(make_orc([Node("src", src, "", ["fin"]), Node("fin", finisher, "", can_finish=True)]), "g", "src")
    assert row["status"] == "ungated"
    (inp,) = seen
    assert inp.required == ("gate",)
    assert gate in render_prompt(inp), "the required artifact reached its node cut"


def test_an_artifact_cut_at_the_inline_limit_says_so_with_its_size_and_hash():
    import hashlib

    from agentgraph.core.types import AgentInput

    notes = "a note " * 2000 + "TAIL"
    prompt = render_prompt(
        AgentInput("r", "g", "a", "", [{"from": "u", "content": "see `notes`"}], {"notes": notes}, [], False)
    )
    digest = hashlib.sha256(notes.encode()).hexdigest()
    notice = f"[cut at 12000 of {len(notes)} chars, sha256 {digest}; a node that requires it sees it whole]"
    assert "TAIL" not in prompt
    assert notice in prompt
    # codex round 16: named by the role's system prompt, not required, it is cut the same way (the spec said whole)
    by_role = render_prompt(
        AgentInput("r", "g", "a", "read `notes`", [{"from": "u", "content": "go"}], {"notes": notes}, [], False)
    )
    assert "TAIL" not in by_role and notice in by_role
