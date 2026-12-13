"""Codex round 12: a lint over every workflow file for what the checks that read workflows assume.

- Job names, as GitHub lists them, are unique; step names are unique within a job; every `run` step is
  named. `check_report.py` and `check_claims.py` key jobs and steps by name and leave unnamed steps out.
- No `run` step names a variable the shard audit sets or reads (`GRAPH_SHARD`, `GRAPH_LIST_TESTS`): the audit
  (tests/repo/test_ci_cost.py) reads the shard from the job's and step's `env`, never from a command line.
- A workflow the checks' reader cannot read, or one with no jobs, is a failure too, and so is a call that
  names no file (codex round 13: fail closed). The inventory is every `.yml` and `.yaml` file.

Enforced by tests/repo/test_workflow_lint.py over every file in .github/workflows.

    python3 scripts/lint_workflows.py .github/workflows/*.yml .github/workflows/*.yaml
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("check_report", Path(__file__).with_name("check_report.py"))
assert _spec and _spec.loader
check_report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_report)

SHARD_VARS = ("GRAPH_SHARD", "GRAPH_LIST_TESTS")


def workflow_files(folder: Path) -> list[Path]:
    """Every workflow GitHub runs from `folder`: `.yml` and `.yaml` (codex round 13, row 4)."""
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix in (".yml", ".yaml"))


def lint(text: str) -> list[str]:
    """Every way this workflow breaks what the checks assume; empty when it keeps all of it."""
    try:
        jobs = check_report.parse_jobs(text)
        out = check_report.name_problems(text)
    except check_report.WorkflowError as e:
        return [f"the checks' reader cannot read it: {e}"]
    if not jobs:
        return ["no jobs: the checks cannot read a workflow that has none"]
    for job_id, job in jobs.items():
        for step in job["steps"]:
            text = step.get("run") or ""
            joined = text.replace("\\\n", "")  # round 14, row 2: the shell joins a continued line
            # the adversarial self-read of PR 11: the shell joins quoted pieces too (`"GRAPH_""SHARD=fast"`), and
            # an action's input can set a variable (`core.exportVariable`); both are read with quotes removed
            joined = re.sub(r"[\"'\\]", "", joined)
            given = re.sub(r"[\"'\\]", "", " ".join(str(v) for k, v in step.items() if k not in ("name", "run", "env")))
            out += [
                f"a run step names {var}{'' if var in text else ' across a continued line or in quotes'} in job"
                f" {job_id!r}: set it in the job's or the step's env, where the shard audit reads it"
                for var in SHARD_VARS
                if var in joined
            ]
            out += [f"a step's input names {var} in job {job_id!r}: set it in an env" for var in SHARD_VARS if var in given]
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("lint_workflows: no workflow file named", file=sys.stderr)
        return 2
    found = [f"{path}: {p}" for path in argv[1:] for p in lint(Path(path).read_text(encoding="utf-8"))]
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
