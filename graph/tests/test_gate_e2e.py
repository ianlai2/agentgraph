"""Gate wiring 4.1: the judges of CI's end-to-end podman check (`scripts/gate_e2e.py`), on scripted facts.
The hosted run cannot be mutated, so each judge is proven here: a leaking gate read as isolated, an honest
control that is never required, and a test command whose run is not checked all fail."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import gate_e2e as g  # noqa: E402  # pyright: ignore[reportMissingImports]

from agentgraph.core import orchestrator  # noqa: E402
from agentgraph.runners.handoff import GATE_OUTPUT_LABEL  # noqa: E402

KEY = "podman-rootless | 5.7.0 | Linux | image@sha256:0 | " + "f" * 16
RAN = f"$ python -m unittest\nexit 0\n{GATE_OUTPUT_LABEL}\n{g.MARKER}\n...\nRan 3 tests in 0.1s\n\nOK"
WHY = "no entry for this identity: none is recorded"


def _entry(releases: tuple[str, ...]) -> orchestrator.GateEntry:
    backend, version, os_, image, flags = KEY.split(" | ")
    return orchestrator.GateEntry(backend, version, os_, image, flags, "p", "1", "0" * 40, releases)


@pytest.fixture
def entry(monkeypatch):
    e = _entry(())
    monkeypatch.setattr(orchestrator, "ISOLATED_GATES", frozenset({e}))


def cli(**over):
    base = {
        "entry": False,
        "recorded": False,
        "identity": KEY,
        "status": g.WAITING,
        "gate_result": g.NOT_ISOLATED,
        "event": WHY,
        "readiness": WHY,
        "report": RAN.replace("exit 0\n", f"exit 0\nisolation: not isolated ({WHY})\n"),
    }
    return {**base, **over}


def test_the_test_command_counts_as_run_only_from_agentgraphs_exit_line_and_the_changes_marker():
    assert g.ran(RAN)
    assert not g.ran(RAN.replace("exit 0", "exit 1"))
    assert not g.ran(RAN.replace(g.MARKER, "another test"))
    assert not g.ran(RAN.replace("\nOK", "\nFAILED (failures=1)"))
    forged = f"$ python -m unittest\nexit 1\n{GATE_OUTPUT_LABEL}\nexit 0\n{g.MARKER}\nOK"
    assert not g.ran(forged), "the code under test cannot write agentgraph's exit line"
    assert not g.ran("inconclusive (gate not isolated: kernel probe reached connect:loopback)")


def test_the_cli_run_must_wait_for_the_human_saying_why_unless_its_identity_is_an_entrys():
    assert g.judge_cli(cli()) == []
    for bad in (
        {"status": "done"},
        {"gate_result": "pass"},
        {"event": None},
        {"event": "host sandbox"},
        {"readiness": None, "event": None},
        {"report": RAN},  # the artifact does not say why
        {"report": cli()["report"].replace(g.MARKER, "")},  # the test command's run not shown
    ):
        assert g.judge_cli(cli(**bad)), bad
    isolated = cli(entry=True, status="done", gate_result="pass", event=None, readiness=None, report=RAN)
    assert g.judge_cli(isolated) == []
    assert g.judge_cli({**isolated, "status": g.WAITING}), "an entry's identity must end done"


def test_the_podman_cli_run_must_read_back_rootless_podmans_identity_and_no_recorded_entry():
    assert g.NONE_RECORDED == WHY
    assert g.judge_podman_cli(cli(), KEY) == []
    host = "host | 1 | Linux | none | " + "0" * 16
    agreeing = cli(identity=host, event="host sandbox", readiness="host sandbox")
    agreeing["report"] = agreeing["report"].replace(WHY, "host sandbox")
    assert g.judge_cli(agreeing) == [], "the plain judge accepts any reason that agrees with itself"
    assert g.judge_podman_cli(agreeing, KEY), "a host gate must not pass the podman job"
    assert g.judge_podman_cli(cli(identity=KEY.replace("rootless", "rootful")), KEY)
    assert g.judge_podman_cli(cli(), KEY.replace("f" * 16, "e" * 16)), "the CLI and direct gates differ"
    rootful = cli(event="podman rootful", readiness="podman rootful")
    rootful["report"] = rootful["report"].replace(WHY, "podman rootful")
    assert g.judge_podman_cli(rootful, KEY)


def test_once_an_entry_is_recorded_the_cli_run_must_read_the_nearest_entry_not_none_recorded():
    """Cached gate prep: the CLI run's gate is the uncached one, so once an entry is recorded (the cached
    gate's, say) its reason names the nearest entry's differing fields; "none is recorded" is then wrong, and
    a machine reason (rootful podman) is still refused."""
    near = "no entry for this identity (the nearest entry differs in flags)"

    def recorded(why):
        f = cli(recorded=True, event=why, readiness=why)
        f["report"] = f["report"].replace(WHY, why)
        return f

    assert g.judge_podman_cli(recorded(near), KEY) == []
    assert g.judge_podman_cli(recorded(WHY), KEY), "an entry is recorded: none-recorded is false"
    assert g.judge_podman_cli(recorded("podman rootful"), KEY)


def test_each_variant_is_judged_while_the_honest_entry_is_patched_in():
    recorded = orchestrator.ISOLATED_GATES
    assert all(e.key != KEY for e in recorded), "the honest identity is not one this branch records"
    leaked = "inconclusive (gate not isolated: kernel probe reached net:loopback)"
    shown = {
        "honest": ({"gate_isolation": KEY, "gate_kernel": "6.1", "gate_kernel_probe": "clean"}, RAN),
        "leaking engine": (
            {"gate_isolation": KEY, "gate_kernel": "6.1", "gate_kernel_probe": "fail", "gate_probe_reached": ["x"]},
            leaked,
        ),
        "leaking flag": (
            {"gate_isolation": KEY.replace("f" * 16, "e" * 16), "gate_kernel": "6.1", "gate_reason": g.LEAKED_FLAGS},
            RAN,
        ),
    }
    judged = g.judge_variants(KEY, lambda name: shown[name])
    assert {name: bad for name, (_, bad) in judged.items()} == dict.fromkeys(g.JUDGES, [])
    assert orchestrator.ISOLATED_GATES is recorded, "the entry is patched in for the judging only"


def test_the_honest_control_must_read_isolated_with_a_clean_probe(entry):
    honest = {"gate_isolation": KEY, "gate_kernel": "6.1", "gate_kernel_probe": "clean", "gate_reason": None}
    assert g.judge_honest(honest, RAN) == []
    assert g.judge_honest({**honest, "gate_kernel_probe": "inconclusive"}, RAN)
    assert g.judge_honest({**honest, "gate_isolation": None}, RAN)
    assert g.judge_honest({**honest, "gate_reason": "podman rootful"}, RAN)
    assert g.judge_honest(honest, "inconclusive (gate not isolated: kernel probe reached x)")

    covered = _entry(("6.1",))
    orchestrator.ISOLATED_GATES = frozenset({covered})  # the fixture's monkeypatch restores it
    skipped = {**honest, "gate_kernel_probe": None}
    assert g.judge_honest(skipped, RAN), "a probe that never ran is no control, even on a covered release"


def test_a_leaking_engine_must_be_caught_by_the_probe_and_run_no_test(entry):
    caught = {
        "gate_isolation": KEY,
        "gate_kernel": "6.1",
        "gate_kernel_probe": "fail",
        "gate_probe_reached": "connect:loopback",
        "gate_reason": "kernel 6.1 not covered: its probe was fail",
    }
    stopped = "inconclusive (gate not isolated: kernel probe reached connect:loopback)"
    assert g.judge_engine_leak(caught, stopped) == []
    assert g.judge_engine_leak({**caught, "gate_kernel_probe": "clean"}, stopped)
    assert g.judge_engine_leak({**caught, "gate_kernel_probe": None}, stopped)
    assert g.judge_engine_leak({**caught, "gate_probe_reached": None}, stopped)
    assert g.judge_engine_leak(caught, RAN), "the test command ran"


def test_a_leaking_flag_must_read_no_entry_differing_in_flags(entry):
    other = KEY.rsplit(" | ", 1)[0] + " | " + "e" * 16
    leaked = {"gate_isolation": other, "gate_kernel": "6.1", "gate_kernel_probe": None, "gate_reason": g.LEAKED_FLAGS}
    assert g.judge_flag_leak(leaked, RAN) == []
    assert g.judge_flag_leak({**leaked, "gate_reason": None}, RAN)
    assert g.judge_flag_leak({**leaked, "gate_isolation": KEY, "gate_kernel_probe": "clean"}, RAN)
    assert g.judge_flag_leak(leaked, "inconclusive (gate not isolated: kernel probe reached x)")


@pytest.mark.skipif(sys.platform == "win32", reason="the wrapper is a POSIX shell script")
def test_the_leaking_engine_changes_only_the_network_flag(tmp_path, monkeypatch):
    """The wrapper `podman` passes every argument through but turns `--network none` into the host's
    network, so the identity's questions (version, info, image exists) get the real engine's answers."""
    real = tmp_path / "real"
    real.mkdir()
    log = tmp_path / "args"
    (real / "podman").write_text(f'#!/bin/sh\nfor a in "$@"; do echo "$a"; done > {log}\n')
    (real / "podman").chmod(0o755)
    monkeypatch.setenv("PATH", str(real))
    bin_ = g.leaking_engine(tmp_path)
    import subprocess

    subprocess.run([str(bin_ / "podman"), "run", "--network", "none", "--name", "a b", "img", "x"], check=True)
    assert log.read_text().splitlines() == ["run", "--network", "host", "--name", "a b", "img", "x"]
    subprocess.run([str(bin_ / "podman"), "version", "--format", "{{.Client.Version}}"], check=True)
    assert log.read_text().splitlines() == ["version", "--format", "{{.Client.Version}}"]
