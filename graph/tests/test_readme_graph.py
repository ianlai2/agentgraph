"""The README's 'Writing your own graph' example must run as written."""

import re
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"
HEADING = "## Writing your own graph"


def example() -> str:
    text = README.read_text(encoding="utf-8")
    assert HEADING in text
    m = re.search(r"```python\n(.*?)```", text.split(HEADING, 1)[1], re.S)
    assert m, "no python block after the heading"
    return m.group(1)


def test_readme_example_runs_to_its_end_ungated(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    ns: dict = {}
    exec(compile(example(), "README.md", "exec"), ns)  # noqa: S102
    assert ns["result"]["status"] == "ungated"  # no verifier: nothing checked it (codex, PR 5 row 1.2)
    assert "hello from worker" in capsys.readouterr().out
