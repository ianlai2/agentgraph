# Tasks

Test paths below are relative to `graph/`, except `tests/repo/`, which is at the repo root. Every task names its test, and
the test is written first and seen failing. CI stays green after each task. Tick a task only when its test passes.

Evidence for sections 8 and 9 goes in `openspec/changes/terminal-runners/evidence/`, and each file is linked from the PR.

## 1. Tooling baseline

- [x] 1.1 Add `graph/pyproject.toml` (uv), with pytest, ruff, pyright and import-linter as dev dependencies. Test: `graph/tests/test_smoke.py` imports `agentgraph` and asserts that the version is set.
- [x] 1.2 Move the code into the self-contained `graph/` layout (design D1), with no behaviour change. Test: `tests/test_demo_scripted.py` runs the scripted demo graph to `done`. (Done before the steering review asked for move-then-split: the characterization test was written and passed against the flat module first, then the split was made with the test kept green. See notes.md.)
- [x] 1.3 Add the CI workflow (`.github/workflows/ci.yml`) calling `graph/scripts/check.sh`: `ruff check`, `ruff format --check`, `pyright`, `lint-imports`, `pytest`. Test: the workflow runs green on the branch (run 48243616508).
- [x] 1.4 CI matrix adds `windows-latest`, plus a job that copies `graph/` alone into an empty directory and runs its suite there. Test: both jobs green on the branch.

## 2. Guardrails (lint first, to stop spread)

- [x] 2.1 Add the ruff `TID251` ban on `anthropic`, `openai`, `google.genai` and `google.generativeai`, with a message naming the fix. The legacy provider module is the one temporary per-file ignore, removed in 4.11. Test: `tests/test_guardrails.py::test_sdk_import_banned` runs ruff on a temporary file importing each of the four, and asserts it fails with the message; `test_sdk_ban_proven_on_real_case` shows the legacy module fails without the ignore.
- [x] 2.2 Add the import-linter contract: `agentgraph.core` must not import runners, console, cli, notify, serve, examples or the legacy providers. Test: `tests/test_guardrails.py::test_core_layering` adds a temporary violating import for each and asserts that `lint-imports` fails.

## 3. Core tests, each with a named mutant

- [x] 3.1 Edges and the finisher rule. Test: `tests/core/test_edges.py`.
- [x] 3.2 Leases plus a heartbeat and fencing (design D4), with an injectable clock, and `Store.close()`. Test: `tests/core/test_leases.py`: a long run keeps its lease and its runner is invoked once; a crashed worker's messages are retried; a stale worker's late action is discarded; a lost lease sets `cancelled()`.
- [x] 3.3 Retry with backoff, then dead-lettering. Test: `tests/core/test_retry.py`.
- [x] 3.4 Budgets for hops, calls, tokens and GPU-hours (tokens and GPU-hours are new). Test: `tests/core/test_budgets.py`.
- [x] 3.5 Stall detection, where a run waiting on the human is not a stall. Test: `tests/core/test_stall.py`.
- [x] 3.6 Idempotency and duplicate-question suppression. Test: `tests/core/test_idempotency.py`.
- [x] 3.7 Steering: pause, resume, reviving a stalled run, and refusing an ended run. Test: `tests/core/test_control.py`.
- [x] 3.8 Discarding output after cancel. Test: `tests/core/test_cancel.py`.
- [x] 3.9 Run records in the separate runs database, with the D5 columns and outcome classes. Test: `tests/core/test_run_records.py`, including "records outlive the mailbox".
- [x] 3.10 Vendor gate with the `--allow-same-vendor` override (design D9). Test: `tests/core/test_vendor_gate.py`: refused without the override, and allowed and recorded with it.
- [x] 3.11 Human gate: a question to `human` is never claimed or answered by an agent, and the run waits. Test: `tests/core/test_human_gate.py`.
- [x] 3.12 `scripts/prove_tests.py`, with one named mutant per test in 3.1–3.11 (design D7), wired into `check.sh`. Mutants run in a temporary copy of `graph/`. Each mutant asserts that its target snippet occurs exactly once, and a missing target is reported separately from a surviving mutant. Test: `tests/test_prove_tests.py` asserts the script exits non-zero for a mutant whose patch doesn't apply and for one that survives; the real run reports every mutant killed.

## 4. Runners

- [x] 4.1 Runner contract (design D2), with typed errors and the scripted runner ported to it. Test: `tests/runners/test_contract.py::test_scripted_and_headless_interchangeable`, which uses a fake CLI.
- [x] 4.2 Process trees (design D10): process group or job object, kill on timeout and cancel, output cap, UTF-8 decoding. Test: `tests/runners/test_procs.py`: grandchild killed, unrelated process survives, 5 MiB with invalid UTF-8 capped.
- [x] 4.3 Child environment allowlist, deny list and redaction (D10). Test: `tests/runners/test_env.py`: secrets not inherited even when allowlisted; redaction of token shapes and deny-listed values.
- [x] 4.4 CLI command builders for the four CLIs (D3): prompt never in argv, containment flags, distinct permission levels, session-id validation. Test: `tests/runners/test_cli_specs.py` asserts the exact argv for each CLI × permission × resume combination, the hostile-goal case, and the malformed session id.
- [x] 4.5 Headless runner: run via 4.2 with the 4.3 environment, structured-field extraction, Action parsing, error classes. Test: `tests/runners/test_headless.py`, run against fake CLI scripts that replay `tests/fixtures/cli/*` (each with a provenance file: real or documented shape). It covers valid, invalid, auth-error, rate-limit and timeout.
- [x] 4.6 Session resume per (run, agent), with gemini starting fresh. Test: `tests/runners/test_resume.py`.
- [x] 4.7 Permission mapping, and refusing `full` without opt-in. Test: `tests/runners/test_permissions.py`.
- [x] 4.8 Runner spec validation (unknown runner, missing CLI, version pin). Test: `tests/runners/test_specs.py`, which controls `PATH` for the missing-CLI case.
- [x] 4.9 `JobRunner` with `LocalBackend`: timeout, live GPU-hour enforcement, orphan kill on reclaim. Test: `tests/runners/test_job.py`, covering success with `metrics.json`, failure on exit 1, the GPU budget reached mid-job, and an orphan killed before the retry.
- [x] 4.10 Worktree handoff by branch and SHA (D11). Test: `tests/runners/test_worktree.py`: verifier checkout at exactly the SHA and read-only; cleanup removes only what was created.
- [x] 4.11 **BREAKING:** delete the SDK providers. Old `AGENTGRAPH_MODELS` specs fail with a message naming the new form. Remove the temporary ignore from 2.1, and the API-key lines from `deploy/agentgraph.env.example` (`requirements.txt` with the SDK lines was already deleted in 1.2). Test: `tests/test_migration.py`, plus `test_sdk_ban_proven_on_real_case` passing with no legacy module and no ignore.

## 5. `graph` CLI

- [x] 5.1 `start`, `ping`, `pause`, `resume` and `cancel`, with exit codes and `--graph module:callable`. Test: `tests/cli/test_commands.py`, which runs the CLI as a subprocess against a temporary database.
- [x] 5.2 `serve` (workers, console and notifications) under the CLI. Test: `tests/cli/test_serve.py` starts it on a free port, checks `/healthz`, and stops it cleanly.
- [x] 5.3 `status --json`, for all runs and for a single run. Test: `tests/cli/test_status.py`.
- [x] 5.4 `--dry-run`: prints the resolved command lines and makes no writes. Test: `tests/cli/test_dry_run.py` asserts the database is unchanged and the printed argv matches 4.4.

## 6. Console, notifications and deploy on the new layout

- [x] 6.1 Console API on the package. Test: `tests/test_console_api.py`, covering auth 401, starting a run, a ping, and a status that shows open questions.
- [x] 6.2 Notifications on the package. Test: `tests/test_notify.py` with a fake ntfy server: a new question publishes once, with the console link.
- [x] 6.3 Deploy files. Test: `tests/test_deploy.py` asserts every path the Dockerfile copies and the `start-windows.bat` commands reference exists, and `fly.toml` parses. The Docker image is built once and `/healthz` checked, or marked untested in notes.md with the reason.

## 7. Docs and process

- [x] 7.1 Fill in the AGENTS.md Project section and add the table mapping each rule to its enforcement. Test: `tests/repo/test_rules_table.py` asserts that every row's enforcement (a test, lint rule or CI step) exists.
- [x] 7.2 `features/` map: feature → code → tests → spec requirement. Test: `tests/repo/test_features_map.py` asserts that every referenced path exists and every spec requirement appears.
- [x] 7.3 `verify-graph` skill (`.agents/skills/verify-graph/SKILL.md` and a real copy in `.claude/skills/verify-graph/`: Launch, Doctor, Drive, Evidence, Cleanup), plus `graph/scripts/verify_graph.py`, which writes evidence JSON (git SHA, CLI versions, run trace, test summary). Test: `graph/tests/test_verify_graph.py` runs the script in scripted mode and asserts the evidence fields; `tests/repo/test_skills.py` asserts both skill copies are real files with identical content.

## 8. End to end

- [x] 8.1 Run `verify-graph` end to end in scripted mode. Evidence: `evidence/8.1-verify-graph-scripted.json`. Pass: run status `done`, every check in the evidence `ok`, SHA equals the PR head at the time.
- [x] 8.2 One real `claude-cli` run on a toy ML repo (`graph/agentgraph/examples/toy_ml/`, copied to a temp directory outside this repo): coordinator → implementer → verifier, with `--allow-same-vendor` (documented, because only `claude` is authenticated here) and the containment flags. Exactly one graph run, hard timeout. Evidence: `evidence/8.2-claude-real-run-2.json` (passed; run 1 kept as `8.2-claude-real-run-1-failed.json`, class `graph-topology`) (run records, events, CLI version, nested-auth result) and the refreshed `tests/fixtures/cli/claude/*` with provenance `real`. Pass: either the run ends `done` with the verifier's verdict recorded and the handoff SHA matching, or the nested-auth failure is recorded verbatim. Mark codex, gemini and opencode as untested live.
- [x] 8.3 Dogfood: run one remaining task of this change (a docs task) through the graph, with steering plus the user as the human gate; questions are relayed to steering, never answered by me. Evidence: `evidence/8.3-dogfood.json` with the run records and who answered each human question. Pass: the run ends `done` or its failure class is recorded, and the task's own test passes.

## 9. Verification

- [x] 9.1 Full verification. Evidence: `evidence/9.1-checks.txt` with the output of `graph/scripts/check.sh` (suite, ruff, pyright, `lint-imports`, mutants), the repo tests, and `openspec validate terminal-runners --strict`. Pass: all green, the core suite run 3 times with no flake.
- [x] 9.2 Review against the spec deltas, requirement by requirement. Evidence: `evidence/9.2-spec-review.md`. Pass: every requirement maps to a passing test, or is listed as a gap. If no second vendor's CLI is authenticated, record that the cross-vendor review is pending.
- [x] 9.3 Retro: mine the Corrections log, apply the twice rule, and put the phase metrics in the PR (review comments, CI failures by class, gate rejections, reverts, time and tokens per task). Evidence: `evidence/9.3-retro.md`.
- [ ] 9.4 `openspec archive terminal-runners` as the last commit on the branch. The PR stays a draft; merging is the user's decision.
