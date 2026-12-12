"""C68: CI's openspec job ran `openspec validate --all --strict` and failed a change that the local
check-all passed, because check-all never ran openspec at all. Every check CI's graph and openspec jobs
run must have its local form in scripts/check-all.sh, so a step added to CI without one fails here."""

from __future__ import annotations

import yaml
from conftest import ROOT

CI = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
CHECK_ALL = (ROOT / "scripts" / "check-all.sh").read_text(encoding="utf-8")

# Each command a CI step of these jobs runs, and the text check-all runs for it. Setup steps (an install
# the local checkout already has) map to None.
LOCAL = {
    "uv sync --locked": None,
    "graph/scripts/check.sh": "bash scripts/check.sh",
    "npx -y @fission-ai/openspec@2.3.0 validate --all --strict --no-interactive": (
        "npx -y @fission-ai/openspec@2.3.0 validate --all --strict --no-interactive"
    ),
    'if [ -d tests/repo ]; then uv run --project graph --with pyyaml==6.0.2 pytest tests/repo; else echo "no repo '
    'tests yet"; fi': "uv run --project graph --with pyyaml==6.0.2 pytest",
}


def test_check_all_runs_every_check_ci_runs():
    runs = [s["run"].strip() for job in ("graph", "openspec") for s in CI["jobs"][job]["steps"] if "run" in s]
    unmapped = [r for r in runs if r not in LOCAL]
    assert not unmapped, f"a CI step with no local form in this table: {unmapped}"
    missing = [r for r in runs if LOCAL[r] and LOCAL[r] not in CHECK_ALL]
    assert not missing, f"scripts/check-all.sh does not run what CI runs for: {missing}"
