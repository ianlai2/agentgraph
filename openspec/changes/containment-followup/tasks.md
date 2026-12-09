## 1. Unprobed CLIs (defect 2, risks 3 and 9)

- [x] 1.1 `CliSpec.probed`; `HeadlessRunner.unprobed`; `check_graph` refuses `edit` and `full` on an unprobed CLI without `allow_unprobed`; `--allow-unprobed` on the CLI and `verify_graph`

## 2. Scope check at build time (risk 13)

- [x] 2.1 `scope_problems` moves into `cli_specs`; `build()` refuses a test command whose rule fails it; names normalised; inline-code interpreters refused; the every-spec check covers resume

## 3. `.git` (steering's question)

- [x] 3.1 Probe case: an `edit` agent writes `./.git/hooks/pre-commit`; deny it if allowed; the handoff commits with hooks disabled

## 4. Verifier inputs (risks 5, 6, 7, 8)

- [x] 4.1 Strip `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` at any depth, case-insensitively; the gate's checkout is not stripped
- [ ] 4.2 `gate` is reserved to the verifier handoff; no gate is recorded as `none` and logged on `final`

## 5. Jobs and handoffs (risks 10 and 14)

- [ ] 5.1 The job pidfile lives in agentgraph's state directory, not the job's workdir
- [ ] 5.2 `VerifierHandoff` requires `change_id`

## 6. Finish

- [ ] 6.1 Corrections, rules table, features map, check-all, CI green, morning reports
