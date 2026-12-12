"""Cached gate prep: the gate-probe job's cached step is the evidence a cached `ISOLATED_GATES` entry cites, so
it builds the cache as a project does (`graph gate-cache build` from requirements and a lockfile read at a
commit), keeps what the probe says on stderr, shows the cached gate's identity and the kernel release, and shows
the write canary red on the real engine against the same cache mounted writable."""

from __future__ import annotations

import pytest
import yaml

from conftest import ROOT

STEP = "the podman gate with the dependency cache (expected clean, pytest found in the gate)"


def cached_step(text: str) -> str:
    steps = yaml.safe_load(text)["jobs"]["measure"]["steps"]
    (step,) = [s for s in steps if s.get("name") == STEP]
    return step["run"]


def problems(run: str) -> list[str]:
    bad = []
    if "graph gate-cache build" not in run or "--lockfile" not in run or "--base" not in run:
        bad.append("the cache is not built by `graph gate-cache build` from a lockfile at a base")
    if "build_cache(" in run:
        bad.append("the cache is built around the CLI")
    probe = [line for line in run.splitlines() if "gate_probe.py" in line and "--cache" in line]
    if len(probe) != 1 or "2>/dev/null" in probe[0] or "2> /dev/null" in probe[0]:
        bad.append("the cached probe's stderr, where it names the identity, is thrown away")
    shown = [line for line in run.splitlines() if "GITHUB_STEP_SUMMARY" in line]
    if not any("identity" in line for line in shown) or not any("kernel" in line for line in shown):
        bad.append("the summary does not show the cached gate's identity and kernel release")
    if "covers" not in run:
        bad.append("the step does not check that the cache covers this checkout")
    if '"dst=/deps,ro", "dst=/deps"' not in run or 'assert (v.result, v.reached) == ("fail", ["write:cache"])' not in run:
        bad.append("the canary is not shown red against the cache mounted writable on the real engine")
    if 'test "$rc2" -eq 0' not in run:
        bad.append("the writable control's result does not decide the step")
    if 'test "$status_id" = "$probe_id"' not in run:
        bad.append("gate-status and the probe may name different cached identities")
    return bad


RUN = cached_step((ROOT / ".github/workflows/gate-probe.yml").read_text(encoding="utf-8"))


def test_the_cached_probe_step_builds_as_a_project_does_and_shows_identity_and_kernel():
    assert problems(RUN) == []


@pytest.mark.parametrize(
    "old, new",
    [
        ("graph gate-cache build", "graph gate-cache-build"),
        (" --lockfile graph/uv.lock", ""),
        ("> podman-cache.json 2> podman-cache.err", "> podman-cache.json 2>/dev/null"),
        ("'; kernel:', d.get('kernel'),", ""),
        ("""echo "- cached gate identity: $(grep -o '"identity": "[^"]*"' podman-cache.err | head -1)" """, "true "),
        ("covers", "holds"),
        ('assert (v.result, v.reached) == ("fail", ["write:cache"])', "assert True"),
        ('"dst=/deps,ro", "dst=/deps"', '"dst=/deps,ro", "dst=/deps,ro"'),
        ('test "$rc2" -eq 0 && ', ""),
        ('test "$status_id" = "$probe_id" && ', ""),
    ],
)
def test_each_rule_fails_on_its_mutant(old, new):
    assert old in RUN, old
    assert problems(RUN.replace(old, new))
