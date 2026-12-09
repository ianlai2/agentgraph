## 1. Probe and defects 1, 2, 4 (claude permissions)

- [x] 1.1 Containment probe (`graph/scripts/containment_probe.py`) with baseline evidence on 2.1.340 and 2.1.303: defects seen failing in the real engine
- [x] 1.2 Scope-lint test: no file or shell allow rule without a path or subcommand scope, for every CLI at every level (mutant: Phase 1's line 64)
- [x] 1.3 Claude: `--restricted`, `dontAsk`, cwd-scoped rules, no git; probe evidence after the fix on both versions
- [x] 1.4 Verifier checkouts lose agent-tool configuration; HEAD stays the SHA; removed paths recorded

## 2. Defect 3 (agent-written code)

- [x] 2.1 `runs_agent_code`: an edit agent with a test command, and a verifier with a gate, need `--allow-full`
- [x] 2.2 The gate runs with a throwaway home and CLI config directories

## 3. Defect 6 (handoff)

- [x] 3.1 Reserved artifacts: only a runner that declares `produces` may write the key
- [x] 3.2 The verifier checks the branch is the change's branch and the SHA is its head

## 4. Defect 5 (orphan kill)

- [x] 4.1 The pid file records start time; unverifiable or mismatched processes are not killed (Linux test, Windows test in CI)

## 5. Risks

- [x] 5.1 (15) The `--version` probe gets the child environment
- [x] 5.2 (9) `ping` respects declared inputs
- [x] 5.3 (8) The vendor gate takes the role from the runner
- [x] 5.4 (7) `final` is blocked without a passing verdict on the current handoff when the graph has a verifier
- [x] 5.5 (10) Budgets are checked before a call

## 6. Finish

- [x] 6.1 AGENTS.md rule rows, the features map, Corrections; check.sh, CI green
- [ ] 6.2 Retro with metrics; morning report on the PR; archive

## 7. Fixes from the review checkpoint before reporting

- [x] 7.1 The gate runs in its own checkout, so implementer code it runs can't undo the strip or change the tree the agent reviews
- [x] 7.2 The console token and mailbox can't sit inside an agent's working directory; the token is redacted
- [x] 7.3 Risk 7 counts only verdicts from calls that were applied (`outcome='ok'`)
- [x] 7.4 Smaller items: `gate_env` covers every `XDG_*`; a chained probe case that writes outside; scope lint over every CLI spec; console replies go to the asking agent. The console reply goes to the agent the human picks, and answers only that agent's questions (`control.py:97-101`, `test_a_steer_answers_only_the_agent_it_is_sent_to`); no change needed
