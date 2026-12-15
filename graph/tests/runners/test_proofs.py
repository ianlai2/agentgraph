"""Proof verification: the checker's rules (agentgraph.runners.proofs, graph/scripts/check_proofs.py; the rules
are docs/proof-verification-spec.md's) and the prover node, whose verdict is the checkers' on the handed-off
commit, never the agent's.

TLC, Dafny and Lake are faked here (`run_tlc` and `run_tool`, the places they are called), so each rule is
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

DONE = "Model checking completed. No error has been found."
OK = f"{DONE}\n10 states generated, 5 distinct states found, 0 states left on queue.\n\0exit 0"


def continued(name: str) -> str:
    """What TLC says with -continue when an invariant is violated: it searches on, says no error, exits 0."""
    return f"Error: Invariant {name} is violated.\n{OK}"


def violated(name: str, code: int = 12) -> str:
    return f"Error: Invariant {name} is violated.\n7 states generated, 4 distinct states found, 2 states left on queue.\n\0exit {code}"


TABLE = "| Id | Reads | File | Tool | Covers | Follows |\n|---|---|---|---|---|---|\n"
ROW_M = "| P-m-1 | Inv holds | proofs/tla/M.tla | tla | code.py::f | test_code.py::test_f |\n"
ROW_A = "| P-a-1 | L holds | proofs/dafny/A.dfy | dafny | code.py::f | — |\n"
M_TLA = "---- MODULE M ----\nCONSTANTS N, BUG\nVARIABLE x\nSmall == x \\in 0..N\n\\* P-m-1\nInv == Small\n====\n"
M_CFG = '\\* bound: 100\nSPECIFICATION Spec\nCONSTANTS\n  N = 2\n  BUG = "none"\nINVARIANT Inv\n'
OLD_SEED = "\\* bug for: M.Inv\n---- MODULE M_Inv_1 ----\nEXTENDS M\n====\n"  # `EXTENDS M`: bugs/ alone cannot run it


def seed(spec: str, name: str = "M_Inv_1", inv: str = "Inv") -> str:
    """A seed of M: its first line, then M written out whole under the seed's name."""
    return f"\\* bug for: M.{inv}\n" + spec.replace("MODULE M ", f"MODULE {name} ", 1)


BUG_TLA = seed(M_TLA)
A_DFY = "module A {\n  function F(x: int): int { x }\n\n  // P-a-1\n  lemma L(x: int)\n    ensures F(x) in {x}\n  {\n  }\n}\n"


def build(root: Path, **over: str | None) -> Path:
    """A proofs/ tree whose every rule holds; `over` replaces a file (path under the root -> content, or
    None to leave it out)."""
    files: dict[str, str | None] = {
        "proofs/tla/M.tla": M_TLA,
        "proofs/tla/M.cfg": M_CFG,
        "proofs/tla/bugs/M_Inv_1.tla": BUG_TLA,
        "proofs/tla/bugs/M_Inv_1.cfg": M_CFG.replace('"none"', '"x"'),
        "proofs/dafny/A.dfy": A_DFY,
        "proofs/PROPERTIES.md": TABLE + ROW_M + ROW_A,
        "code.py": "# P-m-1 and P-a-1 are about this file\ndef f():\n    return 1\n",
        "test_code.py": "def test_f():\n    pass\n",
    }
    files.update({k.replace("__", "/"): v for k, v in over.items()})
    if files["proofs/tla/bugs/M_Inv_1.tla"] is BUG_TLA and files["proofs/tla/M.tla"] is not None:
        files["proofs/tla/bugs/M_Inv_1.tla"] = seed(files["proofs/tla/M.tla"])  # M as this case writes it
    for rel, text in files.items():
        if text is not None:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
    return root


@pytest.fixture
def fake(monkeypatch):
    """What TLC says per module (default: no error for a spec, its invariant violated for a bug spec), what
    Dafny says per file (default: 2 verified) and what lake says (default: built)."""
    tlc: dict[str, str] = {}
    tool: dict[str, tuple[int | None, str]] = {}
    calls: list[tuple[str, Path]] = []

    def run_tlc(work, module, *, java, jar, timeout, meta, cont):
        calls.append((module, work))
        (work / "states").mkdir(exist_ok=True)  # TLC writes beside what it reads
        checks = proofs.read_cfg(work / f"{module}.cfg")[0]
        return tlc.get(module, violated(checks[0]) if "_" in module else OK)

    def run_tool(cmd, cwd, timeout, what):
        calls.append((" ".join(cmd[1:]), cwd))
        (cwd / "out").mkdir(exist_ok=True)
        if cmd[1:] == ["--version"]:
            return 0, "4.9.1\n"
        default = (
            (0, "built\n")
            if cmd[1:] == ["build"]
            else (0, "Dafny program verifier finished with 2 verified, 0 errors\n")
        )
        return tool.get(cmd[-1], default)

    monkeypatch.setattr(proofs, "run_tlc", run_tlc)
    monkeypatch.setattr(proofs, "run_tool", run_tool)
    return tlc, tool, calls


def check(root: Path, **kw):
    kw.setdefault("jar", "tla2tools.jar")
    kw.setdefault("dafny", "dafny")
    kw.setdefault("lake", "lake")
    return proofs.check(root, **kw)


def test_a_model_that_holds_and_whose_seeded_bug_is_rejected_is_proved(tmp_path, fake):
    root = build(tmp_path)
    rep = check(root)
    assert (rep.verdict, rep.problems, rep.properties) == ("proved", [], {"P-m-1": "proved", "P-a-1": "proved"})
    assert [(m.spec, m.ok) for m in rep.models] == [("M", True), ("M_Inv_1", True)]
    assert rep.checkers == {"dafny": "4.9.1"} and set(rep.fingerprints) == {"P-m-1", "P-a-1"}
    assert proofs.main(["--root", str(root), "--tla-jar", "j", "--dafny", "d"]) == 0
    fake[0]["M"] = violated("Inv")
    assert proofs.main(["--root", str(root), "--tla-jar", "j", "--dafny", "d"]) == 1


def _lean(**files: str) -> dict[str, str]:
    return {f"proofs__lean__{k}": v for k, v in files.items()}


LEAN_OK = "-- P-l-1\ntheorem t : True := trivial\n"
ROW_L = "| P-l-1 | t | proofs/lean/Proofs/T.lean | lean | code.py::f | — |\n"
BROKEN: dict[str, tuple[dict[str, str | None], dict[str, str], dict[str, tuple[int | None, str]], str]] = {
    # rule 1 and 3: every checker exits 0, and TLC finishes within its bound
    "a-false-property": ({}, {"M": violated("Inv")}, {}, "violated Inv"),
    "tlc-continue-says-no-error-beside-a-violation": ({}, {"M": continued("Inv")}, {}, "violated Inv"),
    "a-timeout": ({}, {"M": "\0timeout after 5 s"}, {}, "timeout"),
    "the-state-limit": ({}, {"M": OK.replace("5 distinct", "500 distinct")}, {}, "state limit hit: 500"),
    "states-left": ({}, {"M": OK.replace("0 states left", "3 states left")}, {}, "did not finish"),
    "no-bound": ({"proofs__tla__M.cfg": M_CFG.replace("\\* bound: 100\n", "")}, {}, {}, "no `\\* bound:` line"),
    "a-dafny-error": ({}, {}, {"A.dfy": (4, "1 error")}, "A.dfy: exit 4"),
    "nothing-verified": ({}, {}, {"A.dfy": (0, "finished with 0 verified, 0 errors")}, "nothing was proved"),
    "lake-fails": (
        {**_lean(**{"Proofs/T.lean": LEAN_OK}), "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L},
        {},
        {"build": (1, "error")},
        "lake build: exit 1",
    ),
    "lean-sorry-message": (
        {**_lean(**{"Proofs/T.lean": LEAN_OK}), "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L},
        {},
        {"build": (0, "warning: declaration uses 'sorry'")},
        "declaration uses 'sorry'",
    ),
    # seeded bugs
    "a-seeded-bug-not-rejected": ({}, {"M_Inv_1": OK}, {}, "seeded bug not rejected"),
    "a-seed-rejected-for-a-parse-error": (
        {},
        {"M_Inv_1": "Semantic errors:\n\0exit 255"},
        {},
        "seeded bug not rejected",
    ),
    "a-seed-rejected-for-another-invariant": ({}, {"M_Inv_1": violated("Other")}, {}, "seeded bug not rejected"),
    "a-seed-that-differs-in-more-than-bug": (
        {"proofs__tla__bugs__M_Inv_1.cfg": M_CFG.replace("N = 2", "N = 3").replace('"none"', '"x"')},
        {},
        {},
        "differ from M.cfg only in BUG",
    ),
    "a-seed-with-the-specs-own-bug": ({"proofs__tla__bugs__M_Inv_1.cfg": M_CFG}, {}, {}, "sets no other BUG"),
    "a-seed-that-is-not-its-spec-written-out": (
        {"proofs__tla__bugs__M_Inv_1.tla": BUG_TLA.replace("x \\in 0..N", "x \\in 1..N")},
        {},
        {},
        "written out whole",
    ),
    "a-seed-that-extends-its-spec": ({"proofs__tla__bugs__M_Inv_1.tla": OLD_SEED}, {}, {}, "written out whole"),
    "a-seed-whose-first-line-is-wrong": (
        {"proofs__tla__bugs__M_Inv_1.tla": BUG_TLA.replace("M.Inv", "M.Other")},
        {},
        {},
        "first line",
    ),
    "a-seed-misnamed": (
        {
            "proofs__tla__bugs__M_Inv_1.tla": None,
            "proofs__tla__bugs__M_Inv_1.cfg": None,
            "proofs__tla__bugs__MInv.tla": BUG_TLA,
        },
        {},
        {},
        "is named <Spec>_<Invariant>_<k>",
    ),
    "a-property-with-no-seed": (
        {"proofs__tla__bugs__M_Inv_1.tla": None, "proofs__tla__bugs__M_Inv_1.cfg": None},
        {},
        {},
        "Inv has no seeded bug",
    ),
    "a-seed-for-a-false-property": ({}, {"M": violated("Inv")}, {}, "none counts while M itself does not hold it"),
    # rule 2: escape hatches
    "lean-sorry": (
        {
            **_lean(**{"Proofs/T.lean": "-- P-l-1\ntheorem t : True := by sorry\n"}),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
        },
        {},
        {},
        "sorry is not allowed",
    ),
    "lean-admit": (
        {
            **_lean(**{"Proofs/T.lean": "-- P-l-1\ntheorem t : True := by admit\n"}),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
        },
        {},
        {},
        "admit is not allowed",
    ),
    "lean-native-decide": (
        {
            **_lean(**{"Proofs/T.lean": "-- P-l-1\ntheorem t : 1 = 1 := by native_decide\n"}),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
        },
        {},
        {},
        "native_decide is not allowed",
    ),
    "lean-axiom-not-allowed": (
        {
            **_lean(**{"Proofs/T.lean": "axiom ax : False\n-- P-l-1\ntheorem t : True := trivial\n"}),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
        },
        {},
        {},
        "axiom ax is not in",
    ),
    "a-dafny-assume": (
        {"proofs__dafny__A.dfy": A_DFY.replace("  {\n  }\n}", "  {\n    assume false;\n  }\n}")},
        {},
        {},
        "an assume statement",
    ),
    "a-dafny-axiom": ({"proofs__dafny__A.dfy": A_DFY.replace("lemma L", "lemma {:axiom} L")}, {}, {}, "{:axiom}"),
    "verify-false": (
        {"proofs__dafny__A.dfy": A_DFY.replace("lemma L", "lemma {:verify false} L")},
        {},
        {},
        "{:verify false}",
    ),
    "extern": ({"proofs__dafny__A.dfy": A_DFY.replace("function F", "function {:extern} F")}, {}, {}, "{:extern}"),
    "a-bodyless-lemma": ({"proofs__dafny__A.dfy": A_DFY.replace("  {\n  }\n}", "}")}, {}, {}, "lemma L has no body"),
    "a-bodyless-function": (
        {"proofs__dafny__A.dfy": A_DFY.replace("function F(x: int): int { x }", "function F(x: int): int")},
        {},
        {},
        "function F has no body",
    ),
    "a-property-missing-from-its-cfg": (
        {
            "proofs__tla__M.tla": M_TLA.replace("====", "Other == TRUE\n===="),
            "proofs__tla__M.cfg": M_CFG.replace("INVARIANT Inv", "INVARIANT Other"),
        },
        {},
        {},
        "Inv is not under INVARIANT or PROPERTY in M.cfg",
    ),
    # rule 4: the map both ways
    "a-checked-operator-no-id-declares": (
        {
            "proofs__tla__M.tla": M_TLA.replace("====", "Other == TRUE\n===="),
            "proofs__tla__M.cfg": M_CFG + "INVARIANT Other\n",
        },
        {},
        {},
        "checks Other, which no id declares",
    ),
    "an-id-with-no-row": ({"proofs__PROPERTIES.md": TABLE + ROW_M}, {}, {}, "P-a-1: declared in A.dfy but has no row"),
    "a-row-no-file-declares": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_A.replace("P-a-1", "P-a-2")},
        {},
        {},
        "P-a-2: no proof file declares it",
    ),
    "an-id-that-is-not-an-integer": (
        {
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("P-a-1", "P-a-1r"),
            "proofs__dafny__A.dfy": A_DFY.replace("P-a-1", "P-a-1r"),
        },
        {},
        {},
        "'P-a-1r' is not an id",
    ),
    "an-id-in-two-rows": ({"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_A}, {}, {}, "P-a-1: in two rows"),
    "an-id-in-two-files": (
        {"proofs__dafny__B.dfy": A_DFY.replace("module A", "module B")},
        {},
        {},
        "P-a-1: in two files",
    ),
    "a-file-with-no-property": (
        {"proofs__dafny__B.dfy": "module B {\n  function G(): int { 1 }\n}\n"},
        {},
        {},
        "B.dfy: holds no property",
    ),
    "an-id-comment-before-no-declaration": (
        {"proofs__dafny__A.dfy": A_DFY.replace("  // P-a-1\n", "  // P-a-1\n\n")},
        {},
        {},
        "declares no dafny statement",
    ),
    "a-row-naming-the-wrong-file": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("A.dfy", "B.dfy")},
        {},
        {},
        "it is declared in A.dfy",
    ),
    "covers-a-file-that-does-not-exist": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("code.py::f", "other.py")},
        {},
        {},
        "Covers 'other.py' is not a file",
    ),
    "covers-a-name-the-file-lacks": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("code.py::f", "code.py::g")},
        {},
        {},
        "code.py defines no g",
    ),
    "covers-an-assignment": (
        {
            "code.py": "# P-m-1 and P-a-1 are about this file\nX = 1\ndef f():\n    return X\n",
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("code.py::f", "code.py::X"),
        },
        {},
        {},
        "code.py defines no X",
    ),
    "follows-an-assignment": (
        {
            "test_code.py": "def test_f():\n    pass\n\ntest_g = test_f\n",
            "proofs__PROPERTIES.md": TABLE + ROW_M.replace("test_f |", "test_g |") + ROW_A,
        },
        {},
        {},
        "Follows 'test_code.py::test_g' is not a test",
    ),
    "code-that-does-not-name-its-id": (
        {"code.py": "def f():\n    return 1\n"},
        {},
        {},
        "does not name it, so the map is one way only",
    ),
    "follows-a-test-that-does-not-exist": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M.replace("test_f |", "test_g |") + ROW_A},
        {},
        {},
        "Follows 'test_code.py::test_g' is not a test",
    ),
    "a-tla-row-with-no-follows": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M.replace("test_code.py::test_f", "—") + ROW_A},
        {},
        {},
        "never the shipped code",
    ),
    "an-empty-reads": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M.replace("Inv holds", "") + ROW_A},
        {},
        {},
        "Reads cell is empty",
    ),
    "an-unknown-tool": (
        {"proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A.replace("| dafny |", "| coq |")},
        {},
        {},
        "tool 'coq'",
    ),
    "no-properties-md": ({"proofs__PROPERTIES.md": None}, {}, {}, "no proofs/PROPERTIES.md"),
}


@pytest.mark.parametrize("case", sorted(BROKEN))
def test_each_rule_fails_on_a_model_that_breaks_it(tmp_path, fake, case):
    files, tlc, tool, problem = BROKEN[case]
    root = build(tmp_path, **files)
    fake[0].update(tlc)
    fake[1].update(tool)
    rep = check(root)
    assert rep.verdict == "failed", (case, rep)
    assert any(problem in p for p in rep.problems), (case, rep.problems)
    if case.startswith(("a-false-property", "tlc-continue")):
        assert rep.properties["P-m-1"] == "failed"


def test_a_failed_property_is_named_and_the_others_still_hold(tmp_path, fake):
    """TLC runs with -continue, so a cfg that checks a false property and a true one reports each."""
    root = build(
        tmp_path,
        **{
            "proofs__tla__M.tla": M_TLA.replace("====", "\\* P-m-2\nBad == FALSE\n===="),
            "proofs__tla__M.cfg": M_CFG + "INVARIANT Bad\n",
            "proofs__tla__bugs__M_Bad_1.tla": seed(
                M_TLA.replace("====", "\\* P-m-2\nBad == FALSE\n===="), "M_Bad_1", "Bad"
            ),
            "proofs__tla__bugs__M_Bad_1.cfg": M_CFG.replace('"none"', '"x"').replace("Inv", "Bad"),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_M.replace("P-m-1", "P-m-2") + ROW_A,
            "code.py": "# P-m-1 P-m-2 P-a-1\ndef f():\n    return 1\n",
        },
    )
    fake[0]["M"] = continued("Bad")
    rep = check(root)
    assert rep.verdict == "failed"
    assert rep.properties == {"P-m-1": "proved", "P-m-2": "failed", "P-a-1": "proved"}


def test_a_seed_is_its_spec_written_out_whole_with_what_it_extends(tmp_path):
    """The template's checker runs a seed in proofs/tla/bugs, where `EXTENDS <Spec>` finds nothing: a seed is its
    spec with every module of proofs/tla it extends written in, the library modules still extended, under its own
    name and with the spec's own closing line; a module that extends itself is refused."""
    tla = tmp_path / "tla"
    tla.mkdir()
    (tla / "P.tla").write_text("---- MODULE P ----\n(* p *)\nEXTENDS Naturals\nCONSTANT BUG\nA == 1\n=====\n")
    (tla / "S.tla").write_text("---- MODULE S ----\nEXTENDS P, Sequences\nB == A + 1\n========\n")
    (tla / "T.tla").write_text("---- MODULE T ----\nC == 2\n====\n")
    assert proofs.seed_module(tla, "S", "S_B_1") == (
        "---- MODULE S_B_1 ----\nEXTENDS Naturals, Sequences\n(* p *)\nCONSTANT BUG\nA == 1\nB == A + 1\n========\n"
    )
    assert proofs.seed_module(tla, "T", "T_C_1") == "---- MODULE T_C_1 ----\nC == 2\n====\n"
    (tla / "L.tla").write_text("---- MODULE L ----\nEXTENDS L\n====\n")
    with pytest.raises(ValueError, match="extends itself"):
        proofs.seed_module(tla, "L", "L_X_1")


def test_a_cfg_that_turns_deadlock_off_checks_only_its_invariants(tmp_path):
    """Every model is bounded, so each cfg sets CHECK_DEADLOCK FALSE (the template's checker runs TLC without
    -deadlock): the keyword ends the list of invariants before it, wherever it stands."""
    cfg = tmp_path / "M.cfg"
    cfg.write_text("SPECIFICATION Spec\nINVARIANT Inv\nCHECK_DEADLOCK FALSE\nCONSTANTS\n  N = 2\n")
    assert proofs.read_cfg(cfg)[:3] == (["Inv"], None, {"N": "2"})


def test_comments_and_strings_are_ignored_and_tla_assume_is_not_dafnys(tmp_path, fake):
    root = build(
        tmp_path,
        **{
            "proofs__dafny__A.dfy": A_DFY.replace(
                "module A {",
                'module A {\n  // assume {:axiom} {:extern} sorry\n  /* lemma X() */\n  const s := "assume";',
            ),
            "proofs__tla__M.tla": M_TLA.replace("VARIABLE x", "VARIABLE x\nASSUME N > 0\n(* axiom sorry *)"),
            **_lean(
                **{
                    "Proofs/T.lean": '-- sorry admit\n/- axiom a : False -/\ndef s := "native_decide"\n-- P-l-1\ntheorem t : True := trivial\n'
                }
            ),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
            "code.py": "# P-m-1 P-a-1 P-l-1\ndef f():\n    return 1\n",
        },
    )
    rep = check(root)
    assert (rep.verdict, rep.problems) == ("proved", [])
    assert rep.lean == "built" and rep.properties["P-l-1"] == "proved"


@pytest.mark.parametrize("missing", ["jar", "dafny", "lake"])
def test_a_checker_that_did_not_run_fails(tmp_path, fake, missing):
    root = build(
        tmp_path,
        **{
            **_lean(**{"Proofs/T.lean": LEAN_OK}),
            "proofs__PROPERTIES.md": TABLE + ROW_M + ROW_A + ROW_L,
            "code.py": "# P-m-1 P-a-1 P-l-1\ndef f():\n    return 1\n",
        },
    )
    assert check(root).verdict == "proved"
    rep = check(root, **{missing: None})
    assert rep.verdict == "failed" and any(p.startswith("missing tool") for p in rep.problems), rep.problems


def _commit(root: Path, msg: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", msg)


def test_the_statements_need_the_owners_accept(tmp_path, fake):
    """Each id's fingerprint covers its statement (a TLA+ operator with its cfg and every operator either
    uses, a Dafny signature with what its requires and ensures use, a Lean statement up to `:=`) and its
    PROPERTIES.md row, and no proof; with a base, each changed id needs `- Accepted: <id> <fingerprint>` under
    `## Spec review` in the PR body."""
    root = build(tmp_path)
    first = proofs.fingerprints(root)
    a = root / "proofs" / "dafny" / "A.dfy"
    a.write_text(A_DFY.replace("  {\n  }\n}", "  {\n    assert F(x) == x;\n  }\n}"))
    assert proofs.fingerprints(root) == first  # a proof body is no statement
    for rel, old, new, pid in (
        ("proofs/dafny/A.dfy", "ensures F(x) in {x}", "ensures F(x) in {x, 1}", "P-a-1"),
        ("proofs/dafny/A.dfy", "function F(x: int): int { x }", "function F(x: int): int { x + 0 }", "P-a-1"),
        ("proofs/tla/M.tla", "Small == x \\in 0..N", "Small == x \\in 1..N", "P-m-1"),
        ("proofs/tla/M.cfg", "N = 2", "N = 3", "P-m-1"),
        ("proofs/PROPERTIES.md", "L holds", "L always holds", "P-a-1"),
    ):
        p = root / rel
        before = p.read_text()
        p.write_text(before.replace(old, new))
        now = proofs.fingerprints(root)
        assert now[pid] != first[pid], rel
        assert all(now[i] == first[i] for i in now if i != pid), rel
        p.write_text(before)
    a.write_text(A_DFY)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.invalid")
    git(root, "config", "user.name", "t")
    _commit(root, "base")
    git(root, "checkout", "-qb", "change")
    assert (check(root, base="main").verdict, check(root, base="main").changed) == ("proved", [])
    a.write_text(A_DFY.replace("ensures F(x) in {x}", "ensures F(x) == x"))
    _commit(root, "a statement")
    rep = check(root, base="main")
    fp = rep.fingerprints["P-a-1"]
    assert (rep.verdict, rep.changed, rep.properties["P-a-1"]) == ("unreviewed", ["P-a-1"], "unreviewed")
    body = f"## Spec review\n\n- Statements changed: P-a-1\n- Accepted: P-a-1 {fp}\n\n## Next\n"
    assert check(root, base="main", pr_body=body).verdict == "proved"
    assert check(root, base="main", pr_body=body.replace("## Spec review", "## Retro")).verdict == "unreviewed"
    assert check(root, base="main", pr_body=body.replace(fp, first["P-a-1"])).verdict == "unreviewed"
    assert check(root, base="no-such-ref").verdict == "failed"
    (root / "proofs" / "PROPERTIES.md").write_text(TABLE + ROW_M)
    a.unlink()
    _commit(root, "a removed property")
    rep = check(root, base="main", pr_body="## Spec review\n- Accepted: P-a-1 removed\n")
    assert (rep.changed, rep.accepted, rep.verdict) == (["P-a-1"], ["P-a-1"], "proved")


def test_the_checkers_never_write_the_checkout(tmp_path, fake):
    root = build(tmp_path)
    before = sorted(p.relative_to(root).as_posix() for p in root.rglob("*"))
    check(root)
    assert sorted(p.relative_to(root).as_posix() for p in root.rglob("*")) == before
    assert fake[2] and all(root not in where.parents and where != root for _, where in fake[2])


def test_tlc_runs_without_trace_specs_in_a_meta_folder_of_its_own(tmp_path, monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"], seen["cwd"] = cmd, kw["cwd"]
        return subprocess.CompletedProcess(cmd, 0, OK.rsplit("\0", 1)[0], "")

    monkeypatch.setattr(proofs.subprocess, "run", fake_run)
    out = proofs.run_tlc(tmp_path, "M", java="java", jar="t.jar", timeout=5, meta=tmp_path / "meta", cont=True)
    assert out.endswith("\0exit 0")
    cmd = seen["cmd"]
    assert {"-noGenerateSpecTE", "-cleanup", "-continue"} <= set(cmd)
    assert "-deadlock" not in cmd, "a cfg decides whether TLC looks for a deadlock, as the template's checker has it"
    assert cmd[cmd.index("-metadir") + 1] == str(tmp_path / "meta") and cmd[-1] == "M"
    assert cmd[cmd.index("-config") + 1] == "M.cfg"
    assert cmd[cmd.index("-workers") + 1] == "1", "TLC 1.7.4 with -continue and two workers sometimes throws"


def test_a_tlc_that_writes_trace_specs_only_when_asked_runs_without_the_flag(tmp_path, monkeypatch):
    """TLC 1.7.4 (the release CI pins) refuses -noGenerateSpecTE: it writes a trace spec only on -generateSpecTE.
    That one refusal is run again without the flag; any other refusal is TLC's answer."""
    cmds = []

    def fake_run(cmd, **kw):
        cmds.append(cmd)
        if "-noGenerateSpecTE" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "Error: Error: unrecognized option: -noGenerateSpecTE\n", "")
        return subprocess.CompletedProcess(cmd, 0, OK.rsplit("\0", 1)[0], "")

    monkeypatch.setattr(proofs.subprocess, "run", fake_run)
    out = proofs.run_tlc(tmp_path, "M", java="java", jar="t.jar", timeout=5, meta=tmp_path / "meta", cont=False)
    assert out.endswith("\0exit 0") and len(cmds) == 2
    assert "-noGenerateSpecTE" not in cmds[1] and "-generateSpecTE" not in cmds[1]
    assert cmds[1] == [c for c in cmds[0] if c != "-noGenerateSpecTE"]

    cmds.clear()
    monkeypatch.setattr(
        proofs.subprocess,
        "run",
        lambda cmd, **kw: (
            cmds.append(cmd) or subprocess.CompletedProcess(cmd, 1, "Error: unrecognized option: -x\n", "")
        ),
    )
    out = proofs.run_tlc(tmp_path, "M", java="java", jar="t.jar", timeout=5, meta=tmp_path / "meta", cont=False)
    assert out.endswith("\0exit 1") and len(cmds) == 1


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
    box = _ProofBox(json.dumps({"verdict": verdict, "properties": {}, "problems": []}))
    res = prove(repo, box, tla_jar="t.jar", dafny="dafny", proof_timeout=60)
    assert res.meta["verdict"] == verdict
    art = next(a["content"] for a in res.action["artifacts"] if a["key"] == VERDICT)
    assert art.startswith(f"{verdict} (agentgraph's proof checkers") and "decides nothing" in art
    ((cmd, where),) = box.commands
    assert cmd[2] == str(Path(proofs.__file__).resolve()) and cmd[cmd.index("--tlc-timeout") + 1] == "60"
    assert "--base" not in cmd and "--pr-body" not in cmd  # rule 5 is CI's (design D5)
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
