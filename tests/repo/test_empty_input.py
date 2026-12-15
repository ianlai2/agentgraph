"""Checklist item 16: every check fails on empty input.

The checks are read from the code: every script under scripts/ with a `main`. Each is run as CI runs it, with its
input empty, and must exit non-zero with a message and no traceback. A script whose input cannot be emptied here
is named with its reason and checked another way; a script in neither list fails the test, so a new check is
covered or named before it lands.

What it cannot observe: input a check reads from the network or the API (an empty answer there is each check's
own test), and a check that is not a script with a `main` under scripts/.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys

from conftest import ROOT
from inventory import discovered

# How each check takes its input in CI, with "{empty}" for an empty file and PR_BODY empty in its environment.
EMPTY = {
    "check_report.py": ["{empty}"],
    "check_pr_body.py": ["--base", "HEAD", "--head", "HEAD", "{empty}"],
    "check_public_text.py": ["--base", "HEAD", "--head", "HEAD", "{empty}"],
    "check_claims.py": ["--base", "HEAD", "--head", "HEAD"],
    "lint_workflows.py": ["{empty}"],
    "prove_judges.py": ["--only"],  # an empty list of mutants
    "check_proofs.py": ["--root", "{empty}"],  # a root with no proofs/ in it
}
# Checks whose only input is fetched: each is checked here on an empty answer, in its own process.
FETCHED = {"check_canonical.py": "its input is the pinned file, fetched from the network"}


def test_every_check_fails_on_empty_input(tmp_path):
    checks = discovered(
        sorted(p.name for p in (ROOT / "scripts").glob("*.py") if "\ndef main(" in p.read_text(encoding="utf-8")),
        "the scripts with a main",
    )
    assert set(checks) == set(EMPTY) | set(FETCHED), "a check with a main is neither run on empty input here nor named"
    empty = tmp_path / "empty"
    empty.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "GH_TOKEN", "PR_BODY")} | {"PR_BODY": ""}
    for name, args in EMPTY.items():
        cmd = [sys.executable, str(ROOT / "scripts" / name), *(str(empty) if a == "{empty}" else a for a in args)]
        res = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=120)  # a Windows child writes in its code page
        said = res.stdout + res.stderr
        assert res.returncode != 0 and said.strip() and "Traceback" not in said, (name, res.returncode, said[-300:])
    spec = importlib.util.spec_from_file_location("check_canonical", ROOT / "scripts" / "check_canonical.py")
    assert spec and spec.loader
    canonical = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(canonical)
    assert canonical.problems(b"", canonical.COPY.read_bytes()), "an empty fetch of the pinned file passed"
    copies = {p: (ROOT / p).read_bytes() for p in canonical.PROOF_COPIES}
    assert canonical.copy_problems(dict.fromkeys(copies, b""), copies), "an empty fetch of the proof checker passed"
