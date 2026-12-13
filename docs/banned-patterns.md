# Banned patterns

Each pattern below is a mistake this repo has made. Each has exactly one lint rule (a lint, a layering
contract or a test that reads the code) that refuses it. `tests/repo/test_banned_patterns.py` fails when an
entry has no rule, more than one, or a rule that no longer exists.

The gardener pass, when this log changes: lint first, so the pattern stops spreading, then clean up what is
already there. A PR that changes this log says what it linted and cleaned under `## Gardener` in its body
(`scripts/check_pr_body.py`).

## Log

| Pattern | Seen in | Lint rule |
|---|---|---|
| Calling an LLM API or SDK from `graph/` | the project's first rule | `ruff:TID251` |
| `agentgraph.core` importing runners, console, CLI, notify or serve | the project's first rule | `importlinter:core is stdlib-only` |
| A test that waits on real time past its file's budget (fixed sleeps, polls, clock reads) | C37, C41 | `test:graph/tests/test_guardrails.py::test_tests_wait_on_real_time_only_within_their_budget` |
| A cap under 10 s on waiting for an event, by keyword or by position | C71, codex round 6 row 9 | `test:graph/tests/test_guardrails.py::test_no_test_caps_a_wait_for_an_event_below_the_floor` |
| A skip or xfail that is not declared | item E (strict skips) | `test:graph/tests/test_guardrails.py::test_an_undeclared_skip_fails_the_run` |
| A Windows-only test with no Windows mutant and no reviewed reason | C46, C50, C57, C60, C63 | `test:graph/tests/test_prove_tests.py::test_every_windows_only_test_is_proven_on_the_windows_leg` |
| A mutant whose anchor does not occur exactly once | C33 | `test:graph/tests/test_prove_tests.py::test_every_mutant_target_occurs_exactly_once` |
| An allow rule with no path or subcommand scope | runner containment | `test:graph/tests/runners/test_containment.py::test_no_allow_rule_without_a_scope` |
| An interpreter's inline-code flag, or an option the parser cannot read, in a shell allow rule | codex rounds 5, 6 and 7 | `test:graph/tests/runners/test_containment.py::test_an_inline_code_flag_attached_or_bundled_is_still_refused` |
| A local user path, an email address or whose machine ran something, in public text | item D, PR 5's retro | `test:tests/repo/test_public_text.py::test_each_kind_of_private_text_is_found` |
| "Ready to merge: yes" without a green full run of the head | the stack's first reports, heads verified only by fast Linux jobs | `test:tests/repo/test_check_report.py::test_ready_without_a_full_run_is_refused` |
| A CI result or mutant count claimed that CI did not record | item D | `test:tests/repo/test_claims.py::test_each_false_claim_fails` |
| A design line that claims a check (a test, a mutant, a canary) no test carries | C100 (gate wiring D6, the canary on the cache) | `test:tests/repo/test_design_claims.py::test_every_check_a_design_claims_names_an_existing_test_and_its_mutant` |
