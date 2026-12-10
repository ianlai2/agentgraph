"""3.10 Verifiers use a different vendor from implementers, unless overridden."""

import pytest

from agentgraph.core import Limits, Node, Orchestrator

from .conftest import FnRunner, act, drive, records


def nodes():
    impl = FnRunner(lambda i, c: act(send=[("verifier", "check sha")]), vendor="anthropic")
    # A verifier states a verdict: in a graph with a verifier, a run ends only on `pass` (risk 7).
    ver = FnRunner(
        lambda i, c: act(final="verified"), vendor="anthropic", meta={"verdict": "pass", "gate_result": "none"}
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
    orc.store.close()
    orc.records.close()


def test_override_allowed_and_recorded(make_orc):
    orc = make_orc(nodes(), allow_same_vendor=True)
    row = drive(orc, "g", "impl")
    assert row["status"] == "done"
    assert [r["same_vendor_override"] for r in records(orc, row["id"])] == [1, 1]


def test_override_by_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTGRAPH_ALLOW_SAME_VENDOR", "1")
    orc = Orchestrator(nodes(), str(tmp_path / "m.db"))
    assert orc.limits.allow_same_vendor is True
    orc.store.close()
    orc.records.close()
