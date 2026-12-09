## Decisions

**D1. One policy for unprobed CLIs, not one special case per vendor.** `CliSpec` gains `probed: bool`; only `claude-cli` is `True`. `HeadlessRunner.unprobed` is true when the spec is unprobed and the level is `edit` or `full`. `check_graph` refuses such a node unless `allow_unprobed`. That is a separate opt-in from `--allow-full`, which already means "agent-written code may run" (C32: one check per concern). Core reads the attribute with `getattr`, as it does `runs_agent_code`, so it imports nothing from runners.

**D2. The scope check lives in `cli_specs`.** `scope_problems(rule)` moves from the test to `cli_specs`. `build()` raises on a test command whose rule fails it, so a node can't generate `Bash(python -c:*)` at runtime. Program names are normalised (basename, no `.exe`, case folded) before the no-scope list is checked. The list covers shells, interpreters with an inline-code flag, `env`, `sudo` and `git`. `python -m pytest ...` still passes.

**D3. `.git` is not the agent's.** A cwd rule `Edit(./**)` may cover `./.git/hooks/*`. If the probe shows the write is allowed, a deny rule `Edit(./.git/**)` is added. Whatever the probe shows, the implementer handoff commits with `-c core.hooksPath=` pointing at an empty directory, so no repo hook runs as the user.

**D4. Strip instructions from the agent's checkout, not the gate's.** `Worktrees.verifier(sha, strip=True)`. The gate passes `strip=False`. It runs implementer code anyway, and the project's tests may read `AGENTS.md`. Matching uses `name.casefold()`.

**D5. No gate is recorded as `none`.** Steering offered two options: require a gate, or record plainly that there was none. Requiring one would make `--allow-full` mandatory for every graph with a verifier. So `gate_result` is `"none"` when the verifier has no test command. `final` accepts `pass` or `none`, and the run log records "final accepted without a test gate". Any other value, including NULL from an old record, blocks `final`.

**D6. The pidfile lives in agentgraph's state, not the job's workdir.** It goes in a `jobs/` directory beside the mailbox, which the load-time check from 7.2 already keeps outside every workdir. It is keyed by run, agent and attempt.
