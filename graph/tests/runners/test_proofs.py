"""Proof verification: the checker's rules (agentgraph.runners.proofs, graph/scripts/check_proofs.py) and the
prover node, whose verdict is the checkers' on the handed-off commit, never the agent's.

TLC and Dafny are faked here (`run_tlc` and `run_dafny`, the two places they are called), so each rule is
shown on a model that breaks it, on every system; CI's `proofs` job runs the real ones on proofs/.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agentgraph.core import RunContext, RunResult
from agentgraph.runners import proofs
from agentgraph.runners.handoff import HANDOFF, VERDICT, VerifierHandoff

from .test_handoff import Inner, git, inp

OK = "Model checking completed. No error has been found.\n10 states generated, 5 distinct states found, 0 states left on queue.\n\0exit 0"


def violated(name: str) -> str:
    return f"Error: Invariant {name} is violated.\n7 states generated, 4 distinct states found, 2 states left on queue.\n\0exit 12"


def build(root: Path, **over: str) -> Path:
    """A proofs/ tree whose every rule holds; `over` replaces a file (path under proofs/ -> content)."""
    files = {
        "tla/M.tla": "---- MODULE M ----\nVARIABLE x\n====\n",
        "tla/M.main.cfg": '\\* bound: 100\nSPECIFICATION Spec\nCONSTANTS\n  N = 2\n  BUG = "none"\nINVARIANT Inv\n',
        "tla/M.bug-x.cfg": '\\* expect: Inv\n\\* bound: 100\nSPECIFICATION Spec\nCONSTANTS\n  N = 2\n  BUG = "x"\nINVARIANT Inv\n',
        "dafny/A_spec.dfy": "abstract module ASpec {\n  function F(x: int): int { x }\n  lemma L(x: int) ensures F(x) == x\n}\n",
        "dafny/A_proof.dfy": 'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma L(x: int) { }\n}\n',
        "PROPERTIES.md": (
            "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n"
            "| P-m-1 | owner | Inv holds. | tla | `Inv@M.main.cfg` | `code.py` | proved |\n"
            "| P-a-1 | owner | L holds. | dafny | `L` | `code.py` | proved |\n"
        ),
    }
    files.update(over)
    for rel, text in files.items():
        p = root / "proofs" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / "code.py").write_text("# P-m-1 and P-a-1 are about this file\n")
    return root


@pytest.fixture
def fake(monkeypatch):
    """What TLC says per cfg (default: no error for a main cfg, the expected rejection for a bug cfg) and
    what Dafny says per file (default: 2 verified)."""
    said: dict[str, str] = {}
    dafny: dict[str, tuple[bool, str]] = {}
    calls: list[tuple[str, Path]] = []

    def run_tlc(models_dir, cfg, module, *, java, jar, timeout, meta):
        calls.append((cfg.name, models_dir))
        (models_dir / "states").mkdir(exist_ok=True)  # TLC writes beside what it reads
        expect = proofs.read_cfg(cfg)[1]
        return said.get(cfg.name, violated(expect) if expect else OK)

    def run_dafny(work, name, *, dafny: str, timeout):
        calls.append((name, work))
        (work / f"{name}-py").mkdir(exist_ok=True)
        return dafny_said.get(name, (True, "2 verified"))

    dafny_said = dafny
    monkeypatch.setattr(proofs, "run_tlc", run_tlc)
    monkeypatch.setattr(proofs, "run_dafny", run_dafny)
    return said, dafny, calls


def check(root: Path, **kw):
    return proofs.check(root, jar=kw.pop("jar", "tla2tools.jar"), dafny=kw.pop("dafny", "dafny"), **kw)


def test_a_model_that_holds_and_whose_seeded_bug_is_rejected_is_proved_once_accepted(tmp_path, fake):
    root = build(tmp_path)
    rep = check(root)
    assert (rep.verdict, rep.problems, rep.properties) == ("unreviewed", [], {"P-m-1": "proved", "P-a-1": "proved"})
    rep = check(root, accepted=rep.digest)
    assert (rep.verdict, rep.accepted) == ("proved", True)
    assert proofs.main(["--root", str(root), "--tla-jar", "j", "--dafny", "d", "--accepted", rep.digest]) == 0
    assert proofs.main(["--root", str(root), "--tla-jar", "j", "--dafny", "d"]) == 1


BROKEN = {
    "a-false-property": ({}, {"M.main.cfg": violated("Inv")}, {}, None),
    "a-timeout": ({}, {"M.main.cfg": "\0timeout"}, {}, "timeout"),
    "the-state-limit": (
        {},
        {"M.main.cfg": OK.replace("5 distinct", "500 distinct")},
        {},
        "state limit hit: 500 distinct states, bound 100",
    ),
    "states-left": ({}, {"M.main.cfg": OK.replace("0 states left", "3 states left")}, {}, "TLC exited 0"),
    "no-bound": ({"tla/M.main.cfg": "SPECIFICATION Spec\nINVARIANT Inv\n"}, {}, {}, "no `\\* bound:` line"),
    "a-seeded-bug-not-rejected": ({}, {"M.bug-x.cfg": OK}, {}, "seeded bug not rejected"),
    "a-seed-that-differs-in-more-than-bug": (
        {"tla/M.bug-x.cfg": '\\* expect: Inv\n\\* bound: 100\nCONSTANTS\n  N = 3\n  BUG = "x"\nINVARIANT Inv\n'},
        {},
        {},
        "the rejection proves nothing",
    ),
    "a-property-with-no-seed": ({"tla/M.bug-x.cfg": None}, {}, {}, "no seeded-bug cfg that TLC rejects expects it"),
    "sorry": (
        {"dafny/A_proof.dfy": 'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma L(x: int) { sorry }\n}\n'},
        {},
        {},
        "sorry",
    ),
    "admit": ({"tla/M.tla": "---- MODULE M ----\n\\* admit\n====\n"}, {}, {}, "admit"),
    "an-axiom": ({"tla/M.tla": "---- MODULE M ----\nAXIOM TRUE\n====\n"}, {}, {}, "axiom"),
    "a-dafny-assume": (
        {
            "dafny/A_proof.dfy": 'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma L(x: int) { assume false; }\n}\n'
        },
        {},
        {},
        "Dafny assume",
    ),
    "a-dafny-axiom": (
        {"dafny/A_proof.dfy": 'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma {:axiom} L(x: int)\n}\n'},
        {},
        {},
        "axiom",
    ),
    "verify-false": (
        {
            "dafny/A_proof.dfy": 'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma {:verify false} L(x: int) { }\n}\n'
        },
        {},
        {},
        "{:verify false}",
    ),
    "a-property-missing-from-its-cfg": (
        {
            "PROPERTIES.md": "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n| P-m-1 | owner | x | tla | `Inv@M.main.cfg`, `Other@M.main.cfg` | `code.py` | |\n| P-a-1 | owner | L | dafny | `L` | `code.py` | |\n"
        },
        {},
        {},
        "Other is missing from M.main.cfg",
    ),
    "a-checked-property-no-p-id-names": (
        {
            "PROPERTIES.md": "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n| P-a-1 | owner | L | dafny | `L` | `code.py` | |\n"
        },
        {},
        {},
        "Inv is checked but no P-id",
    ),
    "a-stated-lemma-no-p-id-names": (
        {
            "PROPERTIES.md": "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n| P-m-1 | owner | x | tla | `Inv@M.main.cfg` | `code.py` | |\n"
        },
        {},
        {},
        "lemma L is stated but no P-id",
    ),
    "an-abstract-module-no-proof-refines": (
        {"dafny/A_proof.dfy": "module Other {\n}\n"},
        {},
        {},
        "abstract module ASpec is refined by no proof",
    ),
    "a-dafny-error": ({}, {}, {"A_proof.dfy": (False, "exit 4: 1 error")}, "A_proof.dfy: exit 4"),
    "nothing-verified": ({}, {}, {"A_proof.dfy": (False, "0 verified: nothing was proved")}, "nothing was proved"),
    "code-that-does-not-name-its-p-id": (
        {
            "PROPERTIES.md": "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n| P-m-1 | owner | x | tla | `Inv@M.main.cfg` | `other.py` | |\n| P-a-1 | owner | L | dafny | `L` | `code.py` | |\n"
        },
        {},
        {},
        "its code other.py does not exist",
    ),
    "a-verdict-column-the-checkers-contradict": (
        {
            "PROPERTIES.md": "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n| P-m-1 | owner | x | tla | `Inv@M.main.cfg` | `code.py` | failed |\n| P-a-1 | owner | L | dafny | `L` | `code.py` | |\n"
        },
        {},
        {},
        "PROPERTIES.md says failed, the checkers say proved",
    ),
    "no-properties-md": ({"PROPERTIES.md": None}, {}, {}, "no proofs/PROPERTIES.md"),
}


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_each_rule_fails_on_a_model_that_breaks_it(tmp_path, fake, case):
    files, tlc, dafny, problem = BROKEN[case]
    root = build(tmp_path, **{k: v for k, v in files.items() if v is not None})
    for rel, v in files.items():
        if v is None:
            (root / "proofs" / rel).unlink()
    fake[0].update(tlc)
    fake[1].update(dafny)
    rep = check(root)
    rep_accepted = check(root, accepted=rep.digest)
    assert rep_accepted.verdict == "failed", (case, rep_accepted)
    if problem is None:
        assert rep.properties["P-m-1"] == "failed"
    else:
        assert any(problem in p for p in rep.problems), (case, rep.problems)


def test_a_checker_that_did_not_run_fails(tmp_path, fake):
    root = build(tmp_path)
    for kw in ({"jar": None}, {"dafny": None}):
        rep = check(root, **kw)
        assert rep.verdict == "failed" and any("did not run" in p for p in rep.problems), rep.problems


def test_a_proposed_property_is_never_proved(tmp_path, fake):
    table = (
        "| P-id | Source | Statement | Kind | Checks | Code | Verdict |\n|---|---|---|---|---|---|---|\n"
        "| P-m-1r | proposed | x | tla | `Inv@M.main.cfg` | `code.py` | unreviewed |\n"
        "| P-a-1 | owner | L | dafny | `L` | `code.py` | proved |\n"
    )
    root = build(tmp_path, **{"PROPERTIES.md": table})
    (root / "code.py").write_text("# P-m-1r P-a-1\n")
    rep = check(root)
    rep = check(root, accepted=rep.digest)
    assert (rep.verdict, rep.properties["P-m-1r"]) == ("unreviewed", "unreviewed")


def test_the_statements_need_the_owners_accept(tmp_path, fake):
    """The digest covers every statement (each .tla and .cfg, bug cfgs included, each *_spec.dfy and
    PROPERTIES.md) and no proof; an accept is the digest given, or an `Accepted:` line under `## Spec
    review`; statements unchanged against the base need none."""
    root = build(tmp_path)
    first = proofs.digest(root)
    (root / "proofs" / "dafny" / "A_proof.dfy").write_text(
        'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma L(x: int) { assert true; }\n}\n'
    )
    assert proofs.digest(root) == first
    for rel in ("tla/M.tla", "tla/M.bug-x.cfg", "dafny/A_spec.dfy", "PROPERTIES.md"):
        p = root / "proofs" / rel
        before = p.read_text()
        p.write_text(before + "\n")
        assert proofs.digest(root) != first, rel
        p.write_text(before)
    review = f"## Retro\nAccepted: {first}\n\n## Spec review\n\nAccepted: {first}\n\n## Next\n"
    assert proofs.accepted_in(review, first) and not proofs.accepted_in(
        review.replace("## Spec review", "## Other"), first
    )
    assert check(root, review=review).verdict == "proved"
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    git(root, "checkout", "-qb", "change")
    (root / "proofs" / "dafny" / "A_proof.dfy").write_text(
        'include "A_spec.dfy"\nmodule AProof refines ASpec {\n  lemma L(x: int) { }\n}\n'
    )
    git(root, "commit", "-qam", "a proof only")
    assert check(root, base="main").verdict == "proved"
    (root / "proofs" / "tla" / "M.bug-x.cfg").write_text((root / "proofs" / "tla" / "M.bug-x.cfg").read_text() + "\n")
    git(root, "commit", "-qam", "a statement")
    assert check(root, base="main").verdict == "unreviewed"


def test_the_checkers_never_write_the_checkout(tmp_path, fake):
    root = build(tmp_path)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    check(root)
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
    assert all(root not in where.parents for _, where in fake[2])


def test_tlc_runs_without_trace_specs_in_a_meta_folder_of_its_own(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["cwd"] = cmd, kw["cwd"]
        return subprocess.CompletedProcess(cmd, 0, OK.rsplit("\0", 1)[0], "")

    monkeypatch.setattr(proofs.subprocess, "run", fake_run)
    out = proofs.run_tlc(
        tmp_path, tmp_path / "M.main.cfg", "M", java="java", jar="t.jar", timeout=5, meta=tmp_path / "meta"
    )
    assert out.endswith("\0exit 0")
    cmd = seen["cmd"]
    assert {"-noGenerateSpecTE", "-cleanup", "-deadlock"} <= set(cmd)
    assert cmd[cmd.index("-metadir") + 1] == str(tmp_path / "meta") and cmd[-1] == "M"


# The prover node


class _ProofBox:
    """A sandbox that answers the checker's command with a report, and runs nothing else."""

    def __init__(self, report: str):
        self.report, self.commands = report, []

    def identity(self):
        from agentgraph.runners.sandbox import Identity

        return Identity("box", "1", "test", "image", "flags")

    def covers(self, checkout):
        return True

    def run(self, command, checkout_copy, *, timeout, cap, cancelled, collect=None):
        from agentgraph.runners.procs import ProcResult

        self.commands.append((list(command), Path(checkout_copy)))
        return ProcResult(0, self.report, "", 0.1)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "t")
    (r / "model.py").write_text("W = 1\n")
    git(r, "add", ".")
    git(r, "commit", "-qm", "v1")
    return r


def prove(repo: Path, box, **kw) -> RunResult:
    sha = git(repo, "rev-parse", "HEAD")
    inner = Inner(action={"artifacts": [{"key": VERDICT, "content": "pass: I checked it, trust me"}]})
    ver = VerifierHandoff(inner, change_id="main", sandbox=box, **kw)
    return ver.run(
        inp({HANDOFF: json.dumps({"branch": "main", "sha": sha})}),
        RunContext("r1", "ver", 1, str(repo), state_dir=str(repo.parent / "state")),
    )


@pytest.mark.parametrize("verdict", ["proved", "failed", "unreviewed"])
def test_the_provers_verdict_is_the_checkers_on_the_handed_off_commit(repo, verdict):
    """The verdict in the record and the `verdict` artifact the next agent reads are the checkers', run by
    agentgraph's own checker on a fresh checkout of exactly the handed-off commit; the agent's `pass` is kept
    after it as its review and decides nothing."""
    box = _ProofBox(json.dumps({"verdict": verdict, "digest": "d", "accepted": True, "problems": []}))
    res = prove(repo, box, tla_jar="t.jar", dafny="dafny", accepted_statements="d")
    assert res.meta["verdict"] == verdict
    art = next(a["content"] for a in res.action["artifacts"] if a["key"] == VERDICT)
    assert art.startswith(f"{verdict} (agentgraph's proof checkers") and "decides nothing" in art
    ((cmd, where),) = box.commands
    assert cmd[2] == str(Path(proofs.__file__).resolve()) and cmd[cmd.index("--accepted") + 1] == "d"
    assert git(where, "rev-parse", "HEAD") == git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    ("report", "kw"),
    [
        ("not json", {"tla_jar": "t.jar", "dafny": "dafny"}),
        (json.dumps({"verdict": "pass"}), {"tla_jar": "t.jar", "dafny": "dafny"}),
        (json.dumps({"verdict": "proved"}), {}),  # no checkers given: nothing runs, nothing is proved
        (json.dumps({"verdict": "proved"}), {"tla_jar": "t.jar"}),
    ],
)
def test_a_prover_whose_checkers_did_not_report_fails_closed(repo, report, kw):
    res = prove(repo, _ProofBox(report), **kw)
    assert res.meta["verdict"] == "failed" and res.meta["proof"]["problems"]


def test_a_prover_runs_agent_code_and_so_needs_allow_full():
    assert VerifierHandoff(Inner(), change_id="main", tla_jar="t.jar", dafny="d").runs_agent_code
    assert not VerifierHandoff(Inner(), change_id="main").runs_agent_code
