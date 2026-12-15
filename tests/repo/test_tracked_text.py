"""The repository is public: no tracked text file holds the address of an agent session page or names a
machine's system version (the patterns the PR body check refuses), and no tracked file has a name a shell slip
makes (a space or `#`: a comment read as a file name left one at the root, removed in registry-os-lock R6)."""

from __future__ import annotations

import importlib.util
import subprocess

from conftest import ROOT
from inventory import discovered

_spec = importlib.util.spec_from_file_location("check_pr_body", ROOT / "scripts" / "check_pr_body.py")
assert _spec is not None and _spec.loader is not None
cpb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpb)


def text_problems(name: str, text: str) -> list[str]:
    """What a tracked file's name or text holds that the public repository must not; never the text itself."""
    out = []
    if " " in name or "#" in name:
        out.append(f"{name!r}: a file name with a space or '#'")
    for n, line in enumerate(text.splitlines(), 1):
        if cpb.SESSION_PAGE.search(line):
            out.append(f"{name}:{n}: the address of an agent session page")
    for m in cpb.MACHINE_SYSTEM.finditer(text):  # across lines too: a wrapped line can split the phrase
        out.append(f"{name}:{text.count(chr(10), 0, m.start()) + 1}: a machine's system version")
    return out


def _tracked() -> list[str]:
    return discovered(
        [f for f in subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\0") if f],
        "the tracked files",
    )


def test_no_tracked_file_holds_a_session_page_or_a_machines_system_version():
    found = []
    for name in _tracked():
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # not text
        found += text_problems(name, text)
    assert found == []


def test_the_tracked_text_rule_fails_on_each_case():
    page = "claude.ai/code/" + "session_"  # built from parts, so this file holds no address itself
    cases = {
        "a session page": ("notes.md", f"see https://{page}01AbC\n"),
        "a system version": ("notes.md", f"ran on a Windows {11} machine\n"),
        "one split across lines": ("notes.md", f"ran on a Windows {11}\nmachine, read-only\n"),
        "a name with a space": ("as a path in the container#", "cd graph\n"),
        "a name with a hash": ("x#", ""),
    }
    missed = [what for what, (name, text) in cases.items() if not text_problems(name, text)]
    assert missed == []
    assert text_problems("notes.md", "a run on Windows; the mailbox state machine; Python 3.12\n") == []
