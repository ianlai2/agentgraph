# graph-cli

| Feature | Code | Tests | Requirement |
|---|---|---|---|
| `graph start / ping / pause / resume / cancel`, one-line errors | `graph/agentgraph/cli.py` | `graph/tests/cli/test_commands.py` | Start, steer and inspect runs from the command line |
| `graph serve`: workers, console and notifications; `python -m agentgraph.serve` shim | `graph/agentgraph/cli.py`, `graph/agentgraph/serve.py` | `graph/tests/cli/test_serve.py` | Start, steer and inspect runs from the command line |
| `--graph module:callable` | `graph/agentgraph/cli.py` | `graph/tests/cli/test_commands.py::test_unknown_graph_definition`, `graph/tests/cli/test_dry_run.py` | Graph definitions are loaded from a callable |
| `graph status [RUN] --json` from a read-only connection | `graph/agentgraph/cli.py` | `graph/tests/cli/test_status.py` | Status is machine-readable |
| `--dry-run` prints the worker's own argv and writes nothing | `graph/agentgraph/cli.py` | `graph/tests/cli/test_dry_run.py` | Dry run shows what would execute without executing it |
| Deploy: Docker image, Fly, Windows launcher | `graph/deploy/Dockerfile`, `graph/deploy/fly.toml`, `graph/deploy/start-windows.bat`, `graph/scripts/docker_smoke.sh` | `graph/tests/test_deploy.py` | Start, steer and inspect runs from the command line |
