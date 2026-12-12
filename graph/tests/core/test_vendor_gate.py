"""3.10 Verifiers use a different vendor from implementers, unless overridden."""

import json
from dataclasses import dataclass, field

import pytest

from agentgraph.core import Limits, Node, Orchestrator

from .conftest import FnRunner, act, drive, records

SHA = "a" * 40
HANDOFF = {"handoff": json.dumps({"sha": SHA})}


@dataclass
class Implementer(FnRunner):
    produces: frozenset = frozenset({"handoff"})


@dataclass
class Checker(FnRunner):
    """A verifier ties its verdict to the commit it was handed (codex round 10, row 1)."""

    requires: dict = field(default_factory=lambda: {"handoff": ["sha"]})


def nodes():
    impl = Implementer(lambda i, c: act(send=[("verifier", "check sha")], artifacts=HANDOFF), vendor="anthropic")
    # A verifier states a verdict: in a graph with a verifier, a run ends only on `pass` (risk 7).
    ver = Checker(
        lambda i, c: act(final="verified"),
        vendor="anthropic",
        meta={"verdict": "pass", "gate_result": "none", "sha": SHA},
    )
    return [
        Node("impl", impl, "", ["verifier"], role="implementer"),
        Node("verifier", ver, "", can_finish=True, role="verifier"),
    ]


def test_same_vendor_verifier_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    with pytest.raises(ValueError) as e:
        Orchestrator(nodes(), str(tmp_path / "m.db"))
    msg = str(e.value)
    assert "impl" in msg and "verifier" in msg and "--allow-same-vendor" in msg


def test_different_vendor_allowed(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    ns = nodes()
    ns[1].runner.vendor = "openai"  # type: ignore[attr-defined]
    orc = Orchestrator(ns, str(tmp_path / "m.db"), Limits())
    orc.close()


def test_override_allowed_and_recorded(make_orc):
    """The amendment of 2026-12-09: with the override the run proceeds and is recorded, but a same-vendor
    verifier's pass counts as at most "inconclusive (same vendor)", so the run never ends `done`."""
    orc = make_orc(nodes(), allow_same_vendor=True)
    row = drive(orc, "g", "impl")
    assert row["status"] == "inconclusive"
    assert row["result"].startswith("[inconclusive: same vendor]")
    recs = records(orc, row["id"])
    assert [r["same_vendor_override"] for r in recs] == [1, 1]
    assert [r["verdict"] for r in recs if r["agent"] == "verifier"] == ["inconclusive (same vendor)"]


def checker_nodes(role: str, verdict: str, artifact: str | None = None):
    impl = Implementer(lambda i, c: act(send=[("checker", "check sha")], artifacts=HANDOFF), vendor="anthropic")
    arts = {"verdict": artifact} if artifact else None
    chk = Checker(
        lambda i, c: act(final="checked", artifacts=arts),
        vendor="anthropic",
        meta={"verdict": verdict, "gate_result": "pass", "sha": SHA},
    )
    return [
        Node("impl", impl, "", ["checker"], role="implementer"),
        Node("checker", chk, "", can_finish=True, role=role),
    ]


@pytest.mark.parametrize("role", ["judge", "auditor"])
def test_a_judge_or_an_auditor_is_gated_like_a_verifier(tmp_path, monkeypatch, role):
    monkeypatch.delenv("AGENTGRAPH_ALLOW_SAME_VENDOR", raising=False)
    with pytest.raises(ValueError) as e:
        Orchestrator(checker_nodes(role, "pass"), str(tmp_path / "m.db"))
    assert "impl" in str(e.value) and "checker" in str(e.value)


def test_a_same_vendor_pass_is_capped_everywhere_it_is_read(make_orc):
    """The record, the verdict the final gate reads and the verdict artifact the next agent sees all say
    inconclusive; a same-vendor `fail` stays `fail`."""
    orc = make_orc(checker_nodes("verifier", "pass", "pass: looks right"), allow_same_vendor=True)
    row = drive(orc, "g", "impl")
    assert row["status"] == "inconclusive"
    board = {r["key"]: r["content"] for r in orc.store.db.execute("SELECT key, content FROM artifacts")}
    assert board["verdict"].startswith("inconclusive (same vendor)")
    orc2 = make_orc(checker_nodes("verifier", "fail"), allow_same_vendor=True)
    row2 = drive(orc2, "g", "impl")
    assert row2["status"] != "done"
    assert [r["verdict"] for r in records(orc2, row2["id"]) if r["agent"] == "checker"][:1] == ["fail"]


def test_override_by_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTGRAPH_ALLOW_SAME_VENDOR", "1")
    orc = Orchestrator(nodes(), str(tmp_path / "m.db"))
    assert orc.limits.allow_same_vendor is True
    orc.close()
