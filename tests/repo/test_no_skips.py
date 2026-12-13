"""A repo test that skips or is expected to fail fails the run (tests/repo/conftest.py): the judges' tests run on
Linux and on Windows, and a leg that skipped its checks must not show green; nor one that stopped before every
collected test ran. What it cannot observe: a test that ends its own process (`os._exit(0)`, or a C `exit`)
ends the run with that status before this check runs, green included; and what a workflow does with the exit
status (the judge reads the steps' results, scripts/check_report.py)."""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest
from conftest import ROOT

CASES = {
    "a skip at run time": "import pytest\n\ndef test_a():\n    pytest.skip('no')\n",
    "a skip at collection": "import pytest\npytest.skip('no', allow_module_level=True)\n\ndef test_a():\n    pass\n",
    "a skipif": "import pytest\n\nskipped = pytest.mark.skipif(True, reason='no')\n\n\n@skipped\ndef test_a():\n    pass\n",
    "an xfail": "import pytest\n\nexpected = pytest.mark.xfail(reason='no')\n\n\n@expected\ndef test_a():\n    assert False\n",
    "an xfail that passes": "import pytest\n\nexpected = pytest.mark.xfail(reason='no')\n\n\n@expected\ndef test_a():\n    pass\n",
    "a session ended early": "import pytest\n\ndef test_a():\n    pytest.exit('x', returncode=0)\n\ndef test_zz():\n    assert False\n",
}


def _run(tmp_path, source: str) -> subprocess.CompletedProcess:
    shutil.copy(ROOT / "tests" / "repo" / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_case.py").write_text(source, encoding="utf-8", newline="\n")
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), str(tmp_path)]
    return subprocess.run(cmd, cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_skipped_or_expected_failure_fails_the_run(tmp_path, case):
    """The control: a test that passes leaves the run green."""
    (tmp_path / "pass").mkdir()
    (tmp_path / "case").mkdir()
    assert _run(tmp_path / "pass", "def test_a():\n    pass\n").returncode == 0
    r = _run(tmp_path / "case", CASES[case])
    assert r.returncode != 0, r.stdout[-500:]
    assert "fails the run here" in r.stdout, r.stdout[-500:]
