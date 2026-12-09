# agent-runners

| Feature | Code | Tests | Requirement |
|---|---|---|---|
| `Runner.run(inp, ctx) -> RunResult`, typed errors with outcomes | `graph/agentgraph/core/types.py`, `graph/agentgraph/runners/scripted.py` | `graph/tests/runners/test_contract.py` | One contract for every runner |
| Claude, Codex, Gemini and OpenCode driven headless; output parsed into an action | `graph/agentgraph/runners/headless.py`, `graph/agentgraph/runners/cli_specs.py` | `graph/tests/runners/test_headless.py`, `graph/tests/runners/test_cli_specs.py` | Headless runners drive terminal agents non-interactively |
| Prompt on stdin or as an attached file, never argv | `graph/agentgraph/runners/cli_specs.py` | `graph/tests/runners/test_cli_specs.py::test_prompt_goes_on_stdin_or_an_attached_file`, `graph/tests/runners/test_headless.py::test_hostile_goal_goes_on_stdin_only` | Prompts never travel on the command line |
| Process groups / job objects, timeout and cancel kill the tree, capped output | `graph/agentgraph/runners/procs.py` | `graph/tests/runners/test_procs.py` | Runners own and clean up their process trees |
| Project-only settings, no MCP, allowlisted environment, redaction | `graph/agentgraph/runners/cli_specs.py`, `graph/agentgraph/runners/env.py` | `graph/tests/runners/test_env.py`, `graph/tests/runners/test_headless.py::test_generated_settings_reach_the_cli` | Headless CLIs are contained |
| Sessions resumed per (run, agent), malformed ids refused | `graph/agentgraph/runners/headless.py` | `graph/tests/runners/test_resume.py` | Sessions resume per run and agent |
| read-only / edit / full mapped per CLI; full needs opt-in | `graph/agentgraph/runners/cli_specs.py`, `graph/agentgraph/core/orchestrator.py` | `graph/tests/runners/test_permissions.py` | Permissions map to each CLI's safest equivalent |
| Local jobs with metrics file and live GPU budget | `graph/agentgraph/runners/job.py` | `graph/tests/runners/test_job.py` | Job runner executes non-LLM work and reports completion |
| Pidfile; orphans killed before a retry | `graph/agentgraph/runners/job.py` | `graph/tests/runners/test_job.py::test_orphan_is_killed_before_the_retry_starts` | Orphaned jobs are killed before a retry |
| Implementer branch, verifier detached read-only checkout at the SHA; handoff wrappers commit, pass `{branch, sha}` as an artifact and run the test gate | `graph/agentgraph/runners/worktree.py`, `graph/agentgraph/runners/handoff.py`, `graph/agentgraph/examples/toy_ml_graph.py` | `graph/tests/runners/test_worktree.py`, `graph/tests/runners/test_handoff.py`, `graph/tests/runners/test_toy_graph.py` | Work is handed off by branch and SHA |
| Spec strings checked (form, CLI on PATH, version) before anything runs | `graph/agentgraph/runners/specs.py` | `graph/tests/runners/test_specs.py`, `graph/tests/test_migration.py` | Runner specs are validated before anything runs |
