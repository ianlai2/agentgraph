"""6.3: the deploy files point at things that exist.

The image itself is built, `/healthz` checked and a clean SIGTERM stop checked by
scripts/docker_smoke.sh, which the ubuntu `docker` CI job runs (Windows runners have no Linux containers).
"""

from __future__ import annotations

import json
import re
import shlex
import tomllib
from pathlib import Path

GRAPH = Path(__file__).resolve().parents[1]
DEPLOY = GRAPH / "deploy"


def dockerfile_instructions() -> list[tuple[str, str]]:
    text = (DEPLOY / "Dockerfile").read_text(encoding="utf-8").replace("\\\n", " ")
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            op, _, rest = line.partition(" ")
            out.append((op.upper(), rest.strip()))
    return out


def test_every_path_the_dockerfile_copies_exists():
    copies = [rest for op, rest in dockerfile_instructions() if op in {"COPY", "ADD"}]
    assert copies, "the Dockerfile copies nothing"
    for rest in copies:
        srcs = [a for a in shlex.split(rest) if not a.startswith("--")][:-1]
        for src in srcs:
            assert (GRAPH / src).exists(), f"Dockerfile copies {src}, which does not exist in graph/"


def test_the_dockerfile_runs_a_module_that_exists():
    cmd = next(rest for op, rest in dockerfile_instructions() if op == "CMD")
    argv = json.loads(cmd)
    assert argv[:2] == ["python", "-m"]
    assert (GRAPH / (argv[2].replace(".", "/") + ".py")).exists()


def test_the_build_context_keeps_secrets_and_databases_out():
    ignored = (DEPLOY / "Dockerfile.dockerignore").read_text(encoding="utf-8").split()
    for must in ("agentgraph.env", "*.db", "data/", ".git/"):
        assert must in ignored


def test_start_windows_bat_references_exist():
    bat = (DEPLOY / "start-windows.bat").read_text(encoding="utf-8")
    assert 'cd /d "%~dp0.."' in bat  # runs from graph/
    for rel in re.findall(r"copy (\S+) ", bat):
        assert (GRAPH / rel.replace("\\", "/")).exists(), rel
    for mod in re.findall(r"python -m (agentgraph[\w.]*)", bat):
        assert (GRAPH / (mod.replace(".", "/") + ".py")).exists(), mod
    assert "pip install --quiet -e ." in bat and (GRAPH / "pyproject.toml").exists()


def test_fly_toml_parses_and_matches_the_image():
    fly = tomllib.loads((DEPLOY / "fly.toml").read_text(encoding="utf-8"))
    assert (DEPLOY / fly["build"]["dockerfile"]).exists()
    assert fly["env"]["AGENTGRAPH_DB"].startswith(fly["mounts"]["destination"] + "/")
    port = int(fly["env"]["PORT"])
    assert fly["http_service"]["internal_port"] == port
    assert f"EXPOSE {port}" in (DEPLOY / "Dockerfile").read_text(encoding="utf-8")
    assert [c["path"] for c in fly["http_service"]["checks"]] == ["/healthz"]
    assert fly["env"]["AGENTGRAPH_MODE"] in {"scripted", "live"}


def test_no_deploy_file_mentions_api_keys():
    """Agents run through vendor CLIs signed in with subscriptions; nothing here takes an API key."""
    for f in DEPLOY.iterdir():
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"(?i)_API_KEY\s*=|API keys (are|is) set|set (your |the )?API keys", text), f.name
