# Notes: terminal-runners

## Corrections

Every correction, whether from review, the user, CI or my own failed
attempts, is logged here with a class. When a class appears a second time, it
becomes a check at the highest layer that works, in this phase.

| # | Date | Source | Class | What happened | Check added |
|---|---|---|---|---|---|
| C1 | 2026-12-09 | own test run | `dup-human-ask` | Parallel review loops asked the human the same question twice | Dedupe in core (pre-change); test 3.6 |
| C2 | 2026-12-09 | own test run | `shared-db-lifecycle` | The demo deleted a SQLite database that another process still had open, causing a disk I/O error | Not yet (first occurrence) |
| C3 | 2026-12-09 | own test run | `retry-policy` | About 13% of scripted runs stalled when 3 attempts with no backoff dead-lettered flaky calls | Backoff (pre-change); test 3.3 |
| C4 | 2026-12-09 | own build | `env-proxy` | The Docker build assumed network access. pip inside the build couldn't reach PyPI through the session proxy | Not yet (first occurrence) |
| C5 | 2026-12-09 | steering | `comms-delivery` | Steering messages were lost during a container restart, so work waited on a message that never arrived | Not a code check: now confirming receipt explicitly with steering |
| C6 | 2026-12-09 | advisor review | `spec-gap` | Plan had an override test (`--allow-same-vendor`) but no gate to override, and leases had a heartbeat but no fencing | Added a vendor-gate requirement and lease fencing to the spec before coding |
| C7 | 2026-12-09 | steering review | `spec-gap` | Second spec gap: prompts on argv, no process-tree ownership, no containment or secret allowlist, handoff unspecified | Twice rule: every runner requirement now needs a "hostile input" or "failure" scenario before code. Checked in review step 9.2 and in the tasks (4.2–4.4) |
| C9 | 2026-12-09 | mutant run (3.12) | `weak-test` | `test_lost_lease_cancels_the_runner` passed even with lease-loss detection removed, because shutdown also cancels the runner | The test now requires the cancel to be seen within 1.5 s and before shutdown. The mutant prover is the check: it runs in CI |
| C10 | 2026-12-09 | own test run | `silent-worker-death` | `RunContext` was an unhashable dataclass, so adding it to the in-flight set raised inside `_handle`, which killed the worker task with no log; runs hung until timeout | Workers now catch and log (`worker_error` event) instead of dying; `RunContext` hashes by identity |
| C11 | 2026-12-09 | own commit | `masked-exit` | `check.sh` was piped through `grep \| head`, so its failure didn't stop the `&&` chain and a syntax error was committed (9d711ae), fixed in the next commit | Not yet (first occurrence). Practice now: write check output to a file and test `$?` before committing |
| C12 | 2026-12-09 | mutant run (6.2) | `weak-test` | Second weak test: the notify race test injected its event *during* the `MAX(id)` read, so it passed with the scan bound removed | **Twice rule:** the race test now injects before every statement of the poll (all statement-level interleavings) and fails on the original code; `tests/test_prove_tests.py::test_every_test_file_has_a_mutant_or_a_reason` fails when a test file has neither a named mutant nor a written exemption |
| C13 | 2026-12-09 | own build (6.3) | `env-proxy` | Second occurrence of C4: the Docker build's pip could not verify PyPI through the sandbox's TLS proxy | **Twice rule:** `graph/scripts/docker_smoke.sh` (with `BUILD_CA=` behind a proxy) builds a copy of the Dockerfile that trusts the CA for the pip step only; the ubuntu `docker` CI job runs it without one |
| C14 | 2026-12-09 | own review (6.1) | `silent-queue` | Console, CLI and orchestrator accepted a message to an agent no worker serves; it would sit queued forever | `Control` refuses unknown recipients once a graph has registered its nodes; tests in `test_console_api.py` and `tests/cli/test_commands.py`, mutant `unknown-agent-accepted` |
| C15 | 2026-12-09 | own review (6.2) | `lost-notification` | `Notifier.poll_once` read `MAX(id)` after scanning events, so a run outcome written in between was never notified | Mark first, scan up to it; mutant `notify-scans-past-its-mark` |
| C16 | 2026-12-09 | CI | `stale-check` | Two pushes (7972f0f, fbd12dd) failed CI on `ruff format` of `scripts/prove_tests.py`; most likely an edit after the last full local check (exact cause lost to a context compaction) | Not yet (first occurrence). Practice: full `check.sh` after the *last* edit, output to a file, `$?` tested, then commit |
| C17 | 2026-12-09 | CI (ubuntu) | `env-dependent-test` | `test_old_models_env_fails_at_graph_load` passed here only because `claude` is on this machine's PATH; in CI the planner's PATH check fired before the coder's legacy spec was read | Test is now hermetic (empty PATH); `live_graph` checks every spec's form (`parse_spec`) before any PATH lookup; mutant `path-checked-before-spec-form` |
| C18 | 2026-12-09 | CI (windows) | `windows-portability` | Second Windows-only break (after the CRLF stdin one, fbd12dd): argv goldens assumed `/` separators | **Twice rule:** the Windows CI leg is the check and runs every push; tests compare paths through a `posix()` normaliser, never raw strings, and prompt files are written with `write_bytes` |
| C19 | 2026-12-09 | evidence check (CI, flaky) | `lost-record` | verify-graph's `one_record_per_call` check failed once in CI: a call in flight when the workers stopped was counted but never recorded (the worker task was cancelled before `records.append`) | `_handle` records such a call as `cancelled`, then lets the task end; deterministic test `test_a_call_in_flight_at_shutdown_is_still_recorded`, mutant `shutdown-drops-the-in-flight-record`. The evidence checks are what found it |
| C20 | 2026-12-09 | advisor review | `windows-portability` | Third Windows-only break: `verify_graph --tests` split the command with POSIX `shlex`, mangling the Windows interpreter path | Already under the C18 twice-rule check (Windows CI leg); Windows gets the command line unsplit |
| C21 | 2026-12-09 | advisor review | `cli-defaults` | `graph serve --graph custom:fn` got the scripted demo's 5 s lease and ignored `--lease-seconds`; `graph start` printed a traceback for an agent the database's graph doesn't serve | Both fixed with tests and mutants (`custom-graph-gets-demo-limits`, `start-traceback-on-unknown-agent`) |
| C22 | 2026-12-09 | CI (ubuntu, vendored) | `nondeterministic-test` | Tests that drive the scripted demo to `done` stalled about one CI run in a few dozen: the demo coder failed 30% of calls at random, so a message occasionally dead-lettered | The demo coder now fails the first attempt of each message deterministically (`fail_first_attempts=1`): every run shows a retry, none can dead-letter; test runs the demo 3 times, mutant `demo-never-retries`. Rule kept: tests never depend on unseeded randomness |
| C23 | 2026-12-09 | 8.2 real `claude` run 1 (failed; evidence `8.2-claude-real-run-1-failed.json`) | `graph-topology` | The coordinator messaged implementer and verifier at once. The verifier had no `handoff` yet, failed `invalid_action` and was retried 4 times; then the coordinator distrusted the orchestrator-written `handoff` and re-sent to both. The 8-call budget ran out before any verification. Retries also never saw why they had been rejected | Structural, in core: a runner declares the input it needs (`VerifierHandoff.requires = {"handoff": ["branch", "sha"]}`); a send to it without that input is rejected naming what is missing; it is never invoked without it (dead-lettered once, no call spent, no record); `precondition_missing` is a new outcome that is never retried; a retry's input and prompt carry the previous rejection. On top: the toy graph is a strict pipeline (coordinator → implementer → verifier → coordinator) and its prompts say code writes `handoff`. Tests `tests/core/test_preconditions.py` (4), the run-1 opening replayed verbatim against the fixed graph (`rehearsal_of_run_1`: refused once, then the pipeline, 5 of 8 calls); 10 mutants; AGENTS.md rule row |
| C24 | 2026-12-09 | 8.2 real `claude` run 2 (passed) | `hidden-input` | The verifier said the `gate` artifact was "truncated in my view": the prompt inlines only artifacts the inbox names as `key`, and nothing named `gate`, so it saw one index line. Same family as C23 (an agent not given the input we think it has), first occurrence of this class | `VerifierHandoff` puts an orchestrator note naming `handoff` and `gate` at the top of the verifier's inbox, so both are inlined; the test now checks the rendered prompt, mutant `verifier-prompt-hides-the-gate`. Then, per steering, every role: the prompt also inlines every artifact the agent's own system prompt names as `key`, so a role declares its dependencies once; `test_every_role_sees_in_full_the_artifacts_its_decision_depends_on` (coordinator: handoff + verdict, verifier: handoff + gate, implementer: none) found the coordinator's prompt said "its verdict" without naming `verdict`, now fixed; mutant `role-prompt-dependencies-not-inlined` |
| C25 | 2026-12-09 | 9.1 full check (local, before push) | `env-dependent-test` | Second occurrence of C17's class: the dogfood rehearsal appended its README section to the repo's live `graph/README.md`; once 8.3 merged the graph's own section, the rehearsal's test read the wrong example and the gate failed. It passed alone before the cherry-pick, so only the full suite after it caught it | Rehearsal now replaces the section instead of appending. **Twice rule:** the check that works for "test depends on state outside its fixtures" is running the whole suite after every change to shared content; that is CI on every push plus the 9.1 run, both of which exist and caught it. No narrower mechanical check found; recorded rather than invented |
| C26 | 2026-12-09 | CI (windows, 0d10d7e) | `lost-record` | Second occurrence of C19's class: `one_record_per_call` failed (14 records, 15 calls). A second window: the runner had returned, and the workers were stopped while the worker awaited its heartbeat's wind-down in `finally`, so `CancelledError` escaped before `records.append` | `_handle` treats a cancel during the wind-down like one during the call: record, then stop; and when the call's action was already applied, its effects (log, finish, budgets, wakes) complete before the task stops, so a `final` is never lost (advisor review). Mutant `stop-after-apply-drops-the-final`. Deterministic test `test_a_stop_during_call_cleanup_still_records_the_call` (a heartbeat whose cleanup is slow), mutant `stop-during-cleanup-drops-the-record`. **Twice rule:** the check that caught both is verify-graph's `one_record_per_call`, which runs in `test_verify_graph.py` on Linux and Windows CI every push; between the increment and the record there is now no unguarded `await` |
| C27 | 2026-12-09 | CI (windows, 71b108a) | `windows-portability` | The two dogfood mutants "survived" on Windows because their tests skip there (the gate runs through `sh`) | Marked `platform="posix"`, as the prover already supports. Under the C18 twice-rule check: the Windows CI leg went red on the first push (105ba33), but I did not read CI results for the next three pushes, so it stayed red through fcf1219, 404eb0d and 71b108a. Practice: read the CI result of each push before the next push |
| C8 | 2026-12-09 | steering review | `doc-fact` | Proposal said all four CLIs were logged in on a Windows 11 machine; only `claude` is installed there | Not yet (first occurrence) |

## Decisions made while user away

The steering session relayed (about 06:30 UTC) that the user is away for
about 8 hours and asked for its review to stand in for user approval. The
user did not confirm that delegation in this session. So:

- **D-away-1:** I continue on branch `terminal-runners` behind a draft PR
  only: no merge, no deploy, no paid services, no force-push other than
  `--force-with-lease` on this branch. Everything stays reviewable and
  revertible.
- **D-away-2:** The 45-minute auto-proceed rule (proceed if steering review
  didn't arrive) is **superseded**. The user authorized implementation
  directly in this session by setting the goal "Finish Phase 1 (change
  terminal-runners) per the steering session's plan … Never merge or
  deploy." TDD began at about 06:20 UTC. Steering's review (PR #1 comment,
  06:25 UTC, reviewed at `8e38f60`) arrived after TDD began, by which time
  tasks 1.1–1.3 and 2.1–2.2 were done; it was folded into the change
  documents before any runner code. **Merge approval is still the user's.**
- **D-away-3:** Layout changed to a self-contained `graph/` directory (design
  D1) at steering's request, so Phase 2 can vendor it by copying.
- **D-away-4:** The real `claude`-CLI run is attempted once in the cloud.
  Whatever the result, steering will rerun it on a Windows 11 machine (`claude`
  2.1.303; no codex, gemini, opencode or openspec there).

- **D-away-5:** Task 1.2 split the module after the characterization test
  passed against the flat file, in the same step as the move. Steering later
  asked for move-whole, test, then split. The intent (behaviour proven
  unchanged before restructuring) was met, so the work was not redone.
- **D-away-6 (steering suggestions, all taken):** separate `runs.db` with
  the extra columns (D5); injectable clock (D4); `Store.close()` (D12); real
  skill copies, not symlinks (D12, task 7.3); fix-naming messages and
  broken-variant tests that fail when the patch doesn't apply (3.12); auth
  and rate-limit error classes and structured-field extraction (D2, D3);
  permission as a node field, a token budget, and `--graph module:callable`
  as the graph format (D12). The generated `openspec-*` skill symlinks in
  `.claude/skills/` are left as `openspec update` made them (AGENTS.md says
  not to hand-edit them); only skills this change adds are real copies.
- **D-away-7:** `claude --bare` was rejected for containment, because it
  ignores OAuth and would move runs onto paid API billing.
  `--setting-sources project --strict-mcp-config` is used instead (D3).
- **D-away-8:** The child environment allowlist has an explicit extension
  (`AGENTGRAPH_CHILD_ENV_ALLOW`) for site-specific needs. API keys and
  agentgraph's own tokens are always denied (D10). It is **not** used to
  forward this cloud session's ingress or messaging tokens to a child agent
  to make nested auth pass: that would be the workaround the proposal rules
  out. If the clean environment fails auth, the failure is the 8.2 result.
- **D-away-9:** Steering sent a backlog after Phase 1 (items 2–7, then
  reserve items 8–12) and a stop rule (no new task after 12:30 UTC, a
  morning report on each open PR by 13:00 UTC). Each item is its own change
  on a stacked branch. Phase 1 comes first and is not rushed. Rule: no
  handoff to another session.

- **D-away-10:** The verify-graph skill orders its steps Doctor, Launch,
  Drive, Evidence, Cleanup (task 7.3 listed Launch first). Checking the CLIs
  before starting anything is the safer order; `tests/repo/test_skills.py`
  pins it.
- **D-away-11:** `verify_graph.py` never answers a question to the human. It
  stops the drive with outcome `needs_human` and records the question, so a
  person can answer with `graph ping`. This follows the standing rule, and a
  mutant shows the test catches a drive that carries on past the question.
- **D-away-12:** The console, the CLI and the orchestrator now refuse a
  message to an agent no worker serves, once a graph has registered its nodes
  (C14). The check is skipped on a database no graph has opened yet, so
  `graph start` against a fresh database still works.
- **D-away-13:** Steering offered to let me answer the graph's human questions with "the most
  conservative option" after 10 minutes. I declined: the user's standing instruction (and AGENTS.md's
  Never-do list) is that only a human answers them. Questions are relayed to steering; an unanswered
  one ends the run as waiting, recorded with class `human-unanswered`. No real run has asked one yet.
- **D-away-14:** 8.3's docs change was written by the graph (author `agentgraph`, commit 956c465 in
  the temp clone) and cherry-picked onto this branch unchanged after I reviewed the diff, because the
  task is "run one task of this change through the graph"; the cherry-pick keeps that visible in history.
## 2026-12-09 — Claude (agentgraph cloud session)

- Done (all pushed, CI green on ubuntu, windows and the vendored copy):
  - Change written, reviewed by steering, review folded in (67e0e8f).
  - 1.1–1.4: `graph/` package, uv, ruff, pyright, CI matrix, vendored-copy job.
  - 2.1–2.2: SDK import ban, core layering contract.
  - 3.1–3.12: runner contract in core, heartbeat and fencing, budgets, separate
    `runs.db`, vendor gate, human gate, 24 named mutants all killed (c93bdc1).
- Next (updated 07:55 UTC): 8.2, one real claude-cli run on a toy ML repo,
  via a handoff wrapper runner (implementer commits and writes `{branch, sha}`
  as an artifact; verifier checks out that SHA read-only). Rehearse the exact
  command against the replay fake first, then exactly one real run. Then 8.3
  dogfood through `graph serve` with questions relayed to steering, then
  section 9.
- Done since: sections 5, 6 and 7 and 8.1 (commits 1690e90 to 9e1029d), with
  corrections C12 to C21 logged above.
- Watch out:
  - uv in this container needs `export UV_SYSTEM_CERTS=1
    SSL_CERT_FILE=<the container proxy's CA bundle>` and `unset UV_NATIVE_TLS`. Run from
    `graph/`. All checks: `graph/scripts/check.sh`.
  - Core tests use real time with short leases (0.3 s). If one flakes in CI,
    widen the lease; don't re-run.
  - Mutant targets must match the source exactly once. After editing
    `orchestrator.py`, run `uv run python scripts/prove_tests.py`.
  - Nested auth in the cloud rides on session tokens. Don't widen the child
    allowlist to make it pass; record the failure (advisor, D-away-8 revised).
  - Steering rules: no handoff, no merge or deploy, no review waits until
    13:00 UTC, stop new work at 12:30 UTC, morning report on each open PR.

## 2026-12-09 08:50 UTC — Claude (agentgraph cloud session)
- Done: 8.2 (real run 1 failed `graph-topology`, fixed structurally as C23; run 2 `done`), C24 (every
  role sees in full the artifacts its prompt names), 8.3 dogfood (`done`; the graph wrote the README
  section "Writing your own graph" and its test), C25, C26, 9.1–9.3. All tasks ticked except 9.4.
- Next: 9.4 `openspec archive terminal-runners` as the last commit on this branch. Then the backlog,
  each item as its own change on a branch stacked on `terminal-runners`, with its own draft PR.
- Watch out: real `claude` runs use at most 3 per change, each within 900 s and 12 calls, rehearsed
  on the replay fake first. Never answer the graph's human questions (D-away-13). Run `ruff format`
  before writing mutant anchors, and grep for each anchor after formatting.
