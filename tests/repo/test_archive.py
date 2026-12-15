"""Codex's whole-PR read of PR 5, row 3.7: an archived change kept a task unticked while its notes said it was
done. An archived change is finished, so every task in its tasks.md is ticked."""

import re

from conftest import ROOT
from inventory import discovered

OPEN = re.compile(r"^\s*[-*] \[ \] (.*)$", re.M)


def open_tasks(text: str) -> list[str]:
    """The tasks a tasks.md leaves unticked."""
    return OPEN.findall(text)


def test_every_archived_change_has_every_task_ticked():
    archived = discovered(sorted((ROOT / "openspec" / "changes" / "archive").glob("*/tasks.md")), "the archived changes")
    found = {str(p.relative_to(ROOT)): open_tasks(p.read_text(encoding="utf-8")) for p in archived}
    assert {k: v for k, v in found.items() if v} == {}


def test_the_archive_rule_fails_on_an_open_task():
    assert open_tasks("- [x] 1.1 done\n- [ ] 1.2 left\n  - [ ] 1.3 nested\n* [ ] 1.4 star\n") == ["1.2 left", "1.3 nested", "1.4 star"]
    assert open_tasks("- [x] 1.1 done\n- [X] 1.2 done\n") == []
