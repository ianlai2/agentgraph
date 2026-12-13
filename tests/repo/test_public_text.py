"""Public text: what a PR adds, and its body, carry no local user path, email address or reference to whose
machine ran something (scripts/check_public_text.py). The repo is public.

The patterns below are built from pieces, so this file does not itself contain what it looks for.

What this cannot observe: names of people or machines, an owner's words paraphrased or quoted without a marker,
anything in binary files, commit messages, comments on the PR, and history before the PR's base.
"""

from __future__ import annotations

import importlib.util
import subprocess

import pytest

from conftest import ROOT
from inventory import discovered

_spec = importlib.util.spec_from_file_location("check_public_text", ROOT / "scripts" / "check_public_text.py")
assert _spec and _spec.loader
cpt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cpt)

HOME = "/ho" + "me/alice/src"
MAC = "/Us" + "ers/alice/src"
WIN = "C:" + "\\Users\\alice\\src"
ROOTHOME = "/ro" + "ot/.config"
MAIL = "alice" + "@" + "example-mail.com"
PHRASES = ("my " + "PC", "on your " + "PC", "Your " + "PC's version", "the user's " + "PC", "the user’s " + "PC", "My " + "pc")
# the adversarial self-read of PR 11: each passed before (a WSL path, Silverblue's home, no slash after the name,
# a tilde path, and other words for the machine)
MISSED = ("/mnt/c/Us" + "ers/alice/Documents", "/var/ho" + "me/alice/src", "cd /ho" + "me/alice", "~ali" + "ce/src",
          "ran it on my " + "laptop", "on the owner's " + "machine", "their " + "computer")


def test_each_kind_of_private_text_is_found():
    for text in (HOME, MAC, WIN, ROOTHOME, MAIL, *PHRASES, *MISSED):
        assert cpt.problems(f"a line with {text} in it", "body"), text


def test_ordinary_text_passes():
    # the control: these look close and are fine
    ok = (
        "a run on Windows",
        "C:\\codex-probe",
        "/home/runner/work (a CI runner)",
        "noreply@anthropic.com",
        "git@github.com:org/repo",
        "x@example.com",
        "t@example.invalid",
        "npx -y @fission-ai/openspec@2.3.0",
        "C:" + "\\Users\\someone\\.codex",
        "/ho" + "me/u/.codex/bin",
        "the PC's fan",
        "~/.config and ~runner/work",
        "<tmp>/ho" + "me/.codex (a throwaway home's dot-folder, as a recorded fixture has it)",
        "a machine of its own",
        "",
    )
    for text in ok:
        assert cpt.problems(text, "body") == [], text


def test_the_diff_is_read_for_added_lines_only(tmp_path):
    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "a.md").write_text(f"old {HOME}\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "a.md").write_text(f"new line\nadded {MAIL}\n", encoding="utf-8", newline="\n")  # the old path is removed, the mail is added
    git("commit", "-qam", "head")
    found = cpt.check_diff(base, "HEAD", cwd=tmp_path)
    assert len(found) == 1 and "a.md" in found[0] and "email" in found[0]
    assert cpt.check_diff(base, base, cwd=tmp_path) == []


def test_no_change_document_names_whose_machine_ran_something():
    """Steering, after probe run 3: six archived change documents still said whose machine things ran on,
    because the diff check reads only the lines a PR adds. Every tracked file under openspec/ is read whole.
    Cannot observe: text outside openspec/ (the README addresses its reader as "you", which is not a record
    of whose machine ran something), or a phrase broken across two lines."""
    # the other vendor's second read of PR 11, row 9 (class B): an empty listing fails, never passes unobserved
    files = discovered(
        filter(None, subprocess.run(["git", "ls-files", "-z", "openspec"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8").split("\0")),
        "the tracked files under openspec/",
    )
    found = [p for f in files for p in cpt.problems((ROOT / f).read_text(encoding="utf-8", errors="replace"), f)]
    assert not found, found


def test_an_added_line_that_looks_like_a_file_header_is_still_read(tmp_path):
    """The other vendor's whole read of PR 11, row 6: an added line that itself begins `++ ` shows in the diff
    as `+++ `, and was taken for a file header, so private text on it escaped. Headers are now read by their
    place in the diff (after `diff --git`, before the first hunk), and hunk lines by the hunk's counts."""

    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "a.md").write_text("-- old\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "a.md").write_text(f"++ {MAIL}\n++ b/elsewhere.txt\nadded {MAIL}\n", encoding="utf-8", newline="\n")
    git("commit", "-qam", "head")
    found = cpt.check_diff(base, "HEAD", cwd=tmp_path)
    assert [f.split(":")[:2] for f in found] == [["a.md", "1"], ["a.md", "3"]], found


def test_a_file_whose_name_git_quotes_is_read_by_its_real_name(tmp_path):
    """The other vendor's second read of PR 11, row 8: git shows a name with a byte outside printable ASCII
    quoted (`"b/docs/\\303\\251.md"`), and the quoted form was taken as the path. It is decoded, so the problem
    is reported at the file's real name; a quoted form this reader does not know is refused."""

    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("start\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "docs" / "\u00e9.md").write_text(f"added {MAIL}\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "head")
    assert '"b/docs/\\303\\251.md"' in git("diff", base, "HEAD"), "the case: git quotes the name"
    found = cpt.check_diff(base, "HEAD", cwd=tmp_path)
    assert [f.split(":")[:2] for f in found] == [["docs/\u00e9.md", "1"]], found
    assert cpt.git_path('"b/\\303\\251"') == "b/\u00e9"


def test_a_moved_file_and_a_file_git_takes_for_binary_are_read(tmp_path):
    """The adversarial self-read of PR 11: a NUL byte made git print "Binary files ... differ", and a file
    moved whole showed no added lines, so neither was read. The diff is read as text, with no renames."""

    def git(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()

    git("init", "-q")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "a.txt").write_text(f"kept {MAIL}\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    git("mv", "old/a.txt", "docs.md")
    (tmp_path / "b.txt").write_text(f"\0\nadded {MAIL}\n", encoding="utf-8", newline="\n")
    git("add", ".")
    git("commit", "-qm", "head")
    found = sorted(f.split(":")[0] for f in cpt.check_diff(base, "HEAD", cwd=tmp_path))
    assert found == ["b.txt", "docs.md"], found
    # Found on the runner stack's PNG: read as text, a lone CR, a form feed or a byte that is not UTF-8 crashed the
    # reader or moved the lines; git ends a line at \n only, and so does the reader.
    (tmp_path / "c.png").write_bytes(b"\x89PNG\r\x1a\n\xff\x0c a\rb\n" + f"added {MAIL}\n".encode())
    git("add", ".")
    git("commit", "-qm", "an image")
    assert [f.split(":")[:2] for f in cpt.check_diff("HEAD~1", "HEAD", cwd=tmp_path)] == [["c.png", "3"]]
    assert cpt.git_path('"a\\"b\\\\c\\td"') == 'a"b\\c\td'
    for bad in ('"b/x', '"b/\\q"', '"\\377"', '"a"b"'):
        with pytest.raises(ValueError):
            cpt.git_path(bad)


def test_an_empty_body_fails(monkeypatch, capsys):
    """Checklist item 16 (the other vendor's third read): an empty body passed, so a workflow that lost it
    checked nothing. An empty or blank body fails; `problems` on an empty text still finds nothing in it."""
    for empty in ("", "  \n"):
        monkeypatch.setenv("PR_BODY", empty)
        assert cpt.main(["check_public_text.py"]) == 1
        assert "no PR body" in capsys.readouterr().err
