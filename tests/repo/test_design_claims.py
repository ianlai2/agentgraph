"""Cached gate prep, after a design sentence named a check no test carried (gate wiring D6: "caught ... by the
probe's write canary on the cache", when the probe had no canary on the cache). Every check a change's design
claims in its tests section names the test that carries it and the mutant that proves it, and each must
exist, the mutant aimed at one of that line's tests. The rule table has its own check (test_rules_table)."""

from __future__ import annotations

import ast
import re

import pytest

from conftest import ROOT
from test_rules_table import missing

TOKEN = re.compile(r"`(test|mutant):([^`]+)`")
# Each change whose design has a tests section held to this, and the heading that opens the section.
SECTIONS = {"gate-wiring": "### D6. Tests and mutants (test-first)"}


def mutants(source: str) -> dict[str, str]:
    """`prove_tests.py`'s mutants, name -> test (relative to graph/), read without running it."""
    found = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Mutant" and len(node.args) >= 2:
            name, test = node.args[0], node.args[1]
            if isinstance(name, ast.Constant) and isinstance(test, ast.Constant):
                found[name.value] = test.value
    return found


def claims(design: str, heading: str) -> list[str]:
    """The section's first bullet list: one check per bullet, a bullet's wrapped lines joined."""
    section = design.split(heading, 1)[1]
    section = re.split(r"\n#{2,3} ", section, maxsplit=1)[0]
    bullets: list[str] = []
    for line in section.splitlines():
        if line.startswith("- "):
            bullets.append(line[2:])
        elif bullets and line.startswith("  ") and not line.lstrip().startswith("- "):
            bullets[-1] += " " + line.strip()
        elif bullets and not line.strip():
            break
    return bullets


def problems(bullets: list[str], known: dict[str, str]) -> list[str]:
    bad = []
    for b in bullets:
        tests = [ref for kind, ref in TOKEN.findall(b) if kind == "test"]
        named = [ref for kind, ref in TOKEN.findall(b) if kind == "mutant"]
        if not tests or not named:
            bad.append(f"names no test or no mutant: {b[:80]}")
        bad += [f"{why}: {b[:60]}" for t in tests if (why := missing("test", t))]
        for m in named:
            if m not in known:
                bad.append(f"no mutant {m}: {b[:60]}")
            elif "graph/" + known[m] not in tests:
                bad.append(f"mutant {m} proves {known[m]}, not a test this line names")
    return bad


KNOWN = mutants((ROOT / "graph/scripts/prove_tests.py").read_text(encoding="utf-8"))


@pytest.mark.parametrize("change", sorted(SECTIONS))
def test_every_check_a_design_claims_names_an_existing_test_and_its_mutant(change):
    design = (ROOT / "openspec/changes" / change / "design.md").read_text(encoding="utf-8")
    bullets = claims(design, SECTIONS[change])
    assert len(bullets) >= 10, bullets
    assert problems(bullets, KNOWN) == []


T = "graph/tests/runners/test_gate_probe.py::test_a_cache_the_gate_can_write_is_a_reached_canary"


@pytest.mark.parametrize(
    "bullet",
    [
        "the cache is mounted read-only (caught by the probe's write canary on the cache)",  # names nothing
        f"a check (`test:{T}`)",  # no mutant
        "a check (`test:graph/tests/runners/test_gate_probe.py::test_no_such_test`; `mutant:the-cache-canary-is-not-judged`)",
        f"a check (`test:{T}`; `mutant:no-such-mutant`)",
        f"a check (`test:{T}`; `mutant:cache-is-writable-in-the-gate`)",  # a real mutant of another test
    ],
)
def test_a_claim_with_no_test_or_mutant_behind_it_fails(bullet):
    assert problems([bullet], KNOWN)
    assert problems([f"a check (`test:{T}`; `mutant:the-cache-canary-is-not-judged`)"], KNOWN) == []


def test_the_section_is_read_to_its_end_and_wrapped_lines_join():
    text = "### D6. T\n\nIntro:\n- one `test:a`\n  wrapped `mutant:b`\n- two\n\nAfter the list:\n- not a claim\n"
    assert claims(text, "### D6. T") == ["one `test:a` wrapped `mutant:b`", "two"]
