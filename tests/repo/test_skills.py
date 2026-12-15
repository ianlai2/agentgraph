"""7.3: hand-written skills are real files, identical for every harness."""

from __future__ import annotations

import re

from conftest import ROOT
from inventory import discovered

TREES = [ROOT / ".agents/skills", ROOT / ".claude/skills"]


def hand_written(tree):
    """Skills not managed by `openspec update` (those are generated, and may be symlinks)."""
    return set(discovered((p.name for p in tree.iterdir() if p.is_dir() and not p.name.startswith("openspec")), f"the skills under {tree.name}"))


def test_skill_copies_are_identical_real_files():
    names = set.union(*(hand_written(t) for t in TREES))
    assert "verify-graph" in names
    for name in sorted(names):
        copies = [t / name / "SKILL.md" for t in TREES]
        for c in copies:
            assert c.is_file() and not c.is_symlink() and not c.parent.is_symlink(), f"{c} must be a real file"
        assert len({c.read_bytes() for c in copies}) == 1, f"{name}: copies differ"


def test_verify_graph_skill_has_its_steps_and_script():
    text = (ROOT / ".agents/skills/verify-graph/SKILL.md").read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert front and "name: verify-graph" in front.group(1) and "description:" in front.group(1)
    steps = re.findall(r"^## \d\. (\w+)", text, re.M)
    assert steps == ["Doctor", "Launch", "Drive", "Evidence", "Cleanup"]
    assert (ROOT / "graph/scripts/verify_graph.py").is_file()
    assert "Never answer the graph's questions" in text
