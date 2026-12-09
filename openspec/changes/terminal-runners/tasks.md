# Tasks

Test paths below are relative to `graph/`. Every task names its test, and the test is written first and seen failing. CI
stays green after each task. Tick a task only when its test passes.

## 1. Tooling baseline

- [x] 1.1 Add `graph/pyproject.toml` (uv), with pytest, ruff, pyright and import-linter as dev dependencies. Test: `graph/tests/test_smoke.py` imports `agentgraph` and asserts that the version is set.
- [x] 1.2 Move the code into the self-contained `graph/` layout (design D1), with no behaviour change. Test: `tests/test_demo_scripted.py` runs the scripted demo graph to `done`.
- [ ] 1.3 Add the CI workflow (`.github/workflows/ci.yml`): `ruff check`, `ruff format --check`, `pyright`, `lint-imports`, `pytest`. Test: the workflow runs green on the branch.

## 2. Guardrails (lint first, to stop spread)

- [x] 2.1 Add the ruff `TID251` ban on `anthropic`, `openai`, `google.genai` and `google.generativeai`, with a message naming the fix. The legacy provider module is the one temporary per-file ignore, removed in 4.8. Test: `tests/test_guardrails.py::test_sdk_import_banned` runs ruff on a temporary file that imports `anthropic`, and asserts it fails with the message. It is proven on the real case: the current provider module fails without the ignore.
- [x] 2.2 Add the import-linter contract: `agentgraph.core` must not import runners, console, cli, notify or serve. Test: `tests/test_guardrails.py::test_core_layering` adds a temporary violating import and asserts that `lint-imports` fails.

## 3. Core tests, each with a named mutant

- [ ] 3.1 Edges and the finisher rule. Test: `tests/core/test_edges.py`.
- [ ] 3.2 Leases plus a heartbeat and fencing (new behaviour, design D4). Test: `tests/core/test_leases.py`: a long run keeps its lease and its runner is invoked once; a crashed worker's messages are retried; a stale worker's late action is discarded.
- [ ] 3.3 Retry with backoff, then dead-lettering. Test: `tests/core/test_retry.py`.
- [ ] 3.4 Budgets for messages, calls and GPU-hours (GPU-hours is new). Test: `tests/core/test_budgets.py`.
- [ ] 3.5 Stall detection, where a run waiting on the human is not a stall. Test: `tests/core/test_stall.py`.
- [ ] 3.6 Idempotency and duplicate-question suppression. Test: `tests/core/test_idempotency.py`.
- [ ] 3.7 Steering: pause, resume, reviving a stalled run, and refusing an ended run. Test: `tests/core/test_control.py`.
- [ ] 3.8 Discarding output after cancel. Test: `tests/core/test_cancel.py`.
- [ ] 3.9 Run records with outcome classes (new, design D5). Test: `tests/core/test_run_records.py`.
- [ ] 3.10 Vendor gate with the `--allow-same-vendor` override (design D9). Test: `tests/core/test_vendor_gate.py`: refused without the override, and allowed and recorded with it.
- [ ] 3.11 `scripts/prove_tests.py`, with one named mutant per test in 3.1–3.10 (design D7), wired into CI. Mutants run in a temporary copy of `graph/`. Each mutant asserts that its target snippet occurs exactly once, and a missing target is reported separately from a surviving mutant. Test: the script reports that every mutant was killed, and exits non-zero if any survives or any target is missing.

## 4. Runners

- [ ] 4.1 Runner contract (design D2), with the scripted runner ported to it. Test: `tests/runners/test_contract.py::test_scripted_and_headless_interchangeable`, which uses a fake CLI.
- [ ] 4.2 CLI command builders for the four CLIs, at each permission level (design D3). Test: `tests/runners/test_cli_specs.py` asserts the exact argv for each CLI × permission × resume combination.
- [ ] 4.3 Headless runner: subprocess, timeout, final-message extraction, Action parsing. Test: `tests/runners/test_headless.py`, run against fake CLI scripts that replay `tests/fixtures/cli/*`. It covers valid output, invalid output and timeout.
- [ ] 4.4 Session resume per (run, agent), with gemini starting fresh. Test: `tests/runners/test_resume.py`.
- [ ] 4.5 Permission mapping, and refusing `full` without opt-in. Test: `tests/runners/test_permissions.py`.
- [ ] 4.6 Runner spec validation (unknown runner, missing CLI, version pin). Test: `tests/runners/test_specs.py`, which controls `PATH` for the missing-CLI case.
- [ ] 4.7 `JobRunner` with `LocalBackend`, reporting GPU-hours. Test: `tests/runners/test_job.py`, covering success with `metrics.json`, failure on exit 1, and GPU-hours counted toward the budget.
- [ ] 4.8 **BREAKING:** delete the SDK providers. Old `AGENTGRAPH_MODELS` specs fail with a message naming the new form. Remove the temporary ignore from 2.1. Test: `tests/test_migration.py`, plus `test_sdk_import_banned` passing with an empty ignore list.

## 5. `graph` CLI

- [ ] 5.1 `serve`, `start`, `ping`, `pause`, `resume` and `cancel`, with exit codes. Test: `tests/cli/test_commands.py`, which runs the CLI as a subprocess against a temporary database.
- [ ] 5.2 `status --json`, for all runs and for a single run. Test: `tests/cli/test_status.py`.
- [ ] 5.3 `--dry-run`: prints the resolved command lines and makes no writes. Test: `tests/cli/test_dry_run.py` asserts the database is unchanged and the printed argv matches 4.2.

## 6. Console, notifications and deploy on the new layout

- [ ] 6.1 Point the console, notifications, `serve` and the deploy files at the package. Test: `tests/test_console_api.py`, covering auth 401, starting a run, a ping, and a status that shows open questions.

## 7. Docs and process

- [ ] 7.1 Fill in the AGENTS.md Project section and add the table mapping each rule to its enforcement. Test: `tests/test_rules_table.py` asserts that every row's enforcement (a test, lint rule or CI step) exists.
- [ ] 7.2 `features/` map: feature → code → tests → spec requirement. Test: `tests/test_features_map.py` asserts that every referenced path exists and every spec requirement appears.
- [ ] 7.3 `verify-graph` skill (`.agents/skills/verify-graph/SKILL.md`: Launch, Doctor, Drive, Evidence, Cleanup), plus `scripts/verify_graph.py`, which writes evidence JSON (git SHA, CLI versions, run trace, test summary). Test: `tests/test_verify_graph.py` runs it in scripted mode and asserts the evidence fields.

## 8. End to end

- [ ] 8.1 Run `verify-graph` end to end in scripted mode, and attach the evidence to the PR.
- [ ] 8.2 One real `claude-cli` run on a toy ML repo (`examples/toy_ml/`): coordinator → implementer → verifier, using `--allow-same-vendor` (documented, because only `claude` is authenticated here). Refresh the claude fixture from the real output. Report the nested-auth result as it is. Mark codex, gemini and opencode as untested live.
- [ ] 8.3 Dogfood: run one remaining task of this change (7.2 if it is still open, otherwise a docs task) through the graph, with the steering session plus the user as the human gate. Record the run records in `notes.md`.

## 9. Verification

- [ ] 9.1 Run the full suite, ruff, pyright, `lint-imports`, `scripts/prove_tests.py` and `openspec validate terminal-runners --strict`, and review against the spec deltas. Do the retro: mine the Corrections log, apply the twice rule, and put the phase metrics in the PR (review comments, CI failures by class, gate rejections, reverts, time and tokens per task). If no second vendor's CLI is authenticated, record that the cross-vendor review is pending.
