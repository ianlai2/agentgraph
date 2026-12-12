"""F72: a mutant survived once in CI (the vendored job at 18f9beb) and never again, and which path its passing
test took is not known, as nothing of the run was kept. Every job that runs the mutants now hands the harness a
directory for the output of each mutant not killed, and keeps that directory as an artifact when it fails."""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = ROOT / ".github" / "workflows" / "ci.yml"
CHECK = ROOT / "graph" / "scripts" / "check.sh"
DIR = ".prove-evidence"
MUTANT_JOBS = ("graph", "vendored")  # the jobs whose check.sh runs prove_tests (graph-slow runs only tests)
PASSED_ON = 'evidence=(--evidence "$PROVE_EVIDENCE")'
SPLICE = '${evidence[@]+"${evidence[@]}"}'


def evidence_problems(wf: dict, check_sh: str) -> list[str]:
    """What keeps the output of a mutant not killed from reaching an artifact."""
    out = []
    lines = [line for line in check_sh.splitlines() if "scripts/prove_tests.py" in line and "run uv run" in line]
    if PASSED_ON not in check_sh or not lines or any(SPLICE not in line for line in lines):
        out.append("check.sh does not hand PROVE_EVIDENCE to prove_tests on every system")
    names = []
    for name in MUTANT_JOBS:
        job = wf["jobs"].get(name) or {}
        steps = job.get("steps") or []
        env = str((job.get("env") or {}).get("PROVE_EVIDENCE", ""))
        inline = any(f'PROVE_EVIDENCE="$GITHUB_WORKSPACE/{DIR}"' in str(s.get("run", "")) for s in steps)
        if not (env == "${{ github.workspace }}/" + DIR or inline):
            out.append(f"{name}: PROVE_EVIDENCE is not set to {DIR} in the workspace")
        checks = [i for i, s in enumerate(steps) if "check.sh" in str(s.get("run", ""))]
        uploads = [
            (i, s)
            for i, s in enumerate(steps)
            if str(s.get("uses", "")).startswith("actions/upload-artifact@")
            and (s.get("with") or {}).get("path") == DIR
        ]
        if not any(s.get("if") in ("failure()", "always()") and checks and i > max(checks) for i, s in uploads):
            out.append(f"{name}: no step after the checks uploads {DIR} when the job fails")
        named = [str((s.get("with") or {}).get("name", "")) for _, s in uploads]
        if (job.get("strategy") or {}).get("matrix") and any("${{ matrix.os }}" not in n for n in named):
            out.append(f"{name}: its evidence artifact is not named for each system: {named}")
        names += named
    if len(set(names)) != len(names):
        out.append(f"two jobs' evidence artifacts share a name: {names}")
    return out


def _load() -> tuple[dict, str]:
    return yaml.safe_load(CI.read_text(encoding="utf-8")), CHECK.read_text(encoding="utf-8")


def test_every_job_that_runs_the_mutants_keeps_the_evidence_of_one_not_killed():
    wf, check_sh = _load()
    assert evidence_problems(wf, check_sh) == []


def _step(job: str, uses: str) -> Callable[[dict], dict]:
    def find(wf: dict) -> dict:
        return next(s for s in wf["jobs"][job]["steps"] if str(s.get("uses", "")).startswith(uses))

    return find


def _upload(job: str) -> Callable[[dict], dict]:
    return _step(job, "actions/upload-artifact@")


def _drop_upload(job: str) -> Callable[[dict, str], str]:
    def edit(wf: dict, check_sh: str) -> str:
        wf["jobs"][job]["steps"].remove(_upload(job)(wf))
        return check_sh

    return edit


def _set_upload(job: str, key: str, value: object, under_with: bool = False) -> Callable[[dict, str], str]:
    def edit(wf: dict, check_sh: str) -> str:
        step = _upload(job)(wf)
        (step["with"] if under_with else step)[key] = value
        return check_sh

    return edit


def _upload_first(job: str) -> Callable[[dict, str], str]:
    def edit(wf: dict, check_sh: str) -> str:
        steps = wf["jobs"][job]["steps"]
        step = _upload(job)(wf)
        steps.remove(step)
        steps.insert(0, step)
        return check_sh

    return edit


def _no_graph_env(wf: dict, check_sh: str) -> str:
    del wf["jobs"]["graph"]["env"]["PROVE_EVIDENCE"]
    return check_sh


def _no_vendored_env(wf: dict, check_sh: str) -> str:
    for s in wf["jobs"]["vendored"]["steps"]:
        if "run" in s:
            s["run"] = s["run"].replace(f'PROVE_EVIDENCE="$GITHUB_WORKSPACE/{DIR}" ', "")
    return check_sh


def _check_sh(old: str, new: str, count: int = 1) -> Callable[[dict, str], str]:
    def edit(wf: dict, check_sh: str) -> str:
        assert check_sh.count(old) >= count, old
        return check_sh.replace(old, new, count)

    return edit


MUTANTS: dict[str, Callable[[dict, str], str]] = {
    "graph-uploads-nothing": _drop_upload("graph"),
    "vendored-uploads-nothing": _drop_upload("vendored"),
    "graph-uploads-only-on-success": _set_upload("graph", "if", "success()"),
    "vendored-uploads-another-folder": _set_upload("vendored", "path", "evidence", under_with=True),
    "graph-uploads-before-the-checks-run": _upload_first("graph"),
    "one-artifact-name-for-both-systems": _set_upload("graph", "name", "mutant-evidence", under_with=True),
    "both-jobs-share-a-name": _set_upload("vendored", "name", "mutant-evidence-${{ matrix.os }}", under_with=True),
    "graph-gives-no-evidence-folder": _no_graph_env,
    "vendored-gives-no-evidence-folder": _no_vendored_env,
    "check-sh-never-passes-it-on": _check_sh(PASSED_ON, "evidence=()"),
    "windows-does-not-pass-it-on": _check_sh(f' {SPLICE} ;;', " ;;"),
}


def test_the_evidence_rule_fails_on_each_mutant():
    wf, check_sh = _load()
    survived = []
    for name, mutate in MUTANTS.items():
        mutant = copy.deepcopy(wf)
        if not evidence_problems(mutant, mutate(mutant, check_sh)):
            survived.append(name)
    assert survived == []
