"""The banned-pattern log: each pattern a past mistake, each with exactly one lint rule that refuses it.

What it cannot observe: whether a rule catches every form of its pattern; each rule's own test proves it on
the forms seen so far.
"""

from __future__ import annotations

from conftest import ROOT
from test_rules_table import TOKEN, missing

LOG = ROOT / "docs" / "banned-patterns.md"
LINT_KINDS = ("test", "ruff", "importlinter")


def entries(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    rows = []
    for line in text.split("## Log", 1)[1].split("\n## ", 1)[0].splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0] not in ("Pattern", "") and not set(cells[0]) <= {"-"}:
            rows.append((cells[0], TOKEN.findall(cells[2])))
    return rows


def problems(text: str) -> list[str]:
    rows = entries(text)
    out = [] if rows else ["the log has no entries"]
    for pattern, rules in rows:
        if len(rules) != 1:
            out.append(f"{pattern}: {len(rules)} lint rules, not one")
        elif rules[0][0] not in LINT_KINDS:
            out.append(f"{pattern}: {rules[0][0]} is not a lint rule")
        elif why := missing(*rules[0]):
            out.append(f"{pattern}: {why}")
    return out


def test_every_banned_pattern_has_exactly_one_lint_rule_that_exists():
    assert problems(LOG.read_text(encoding="utf-8")) == []


def test_the_log_check_fails_on_an_entry_without_one_rule():
    head = "## Log\n\n| Pattern | Seen in | Lint rule |\n|---|---|---|\n"
    assert problems(head) == ["the log has no entries"]  # the control: an empty log is refused
    assert problems(head + "| a | C1 | none |\n")
    assert problems(head + "| a | C1 | `ruff:TID251`; `ruff:E501` |\n")
    assert problems(head + "| a | C1 | `script:graph/scripts/prove_tests.py` |\n")
    assert problems(head + "| a | C1 | `test:graph/tests/test_guardrails.py::test_does_not_exist` |\n")
    assert problems(head + "| a | C1 | `ruff:TID251` |\n") == []
