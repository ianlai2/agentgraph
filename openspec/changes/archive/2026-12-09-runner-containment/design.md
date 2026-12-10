## Context

The review's defects are about what a child agent may do, not about injection. That side held: prompts go by stdin or file, ids are validated, and there is no `shell=True`. Phase 1 handed the `claude` child a settings file with unscoped allow rules (`Read`, `Edit`, `Write`, `Bash(git:*)`) and loaded project settings from the agent's own checkout.

## Decisions

**D1. Probe the real permission engine, not the docs.** `graph/scripts/containment_probe.py` runs a `claude` binary against a local stand-in for the Messages API. The stand-in answers each request with one scripted tool call, so the binary's own engine decides it.
- Every case uses the argv and settings `cli_specs.build` generates.
- Each permission level has a positive control: an allowed call inside the workdir that must succeed.
- A probe counts as a pass only when every model request reached the stand-in, nothing was written outside the workdir, and the planted hook never ran.
- It runs against 2.1.340 (the pin) and 2.1.303 (a Windows 11 machine). Evidence goes to `evidence/`, both before and after the fix.

**D2. `--restricted` plus scoped rules.** Both versions have `--restricted`, which confines the file tools to the working directories and ignores user, project and local settings files. It replaces `--setting-sources project`.
- Inside it, `dontAsk` is used for both `read-only` and `edit`, so anything not allowed is refused.
- Allow rules are cwd-relative (`Read(./**)`, `Edit(./**)`). That form needs no drive letters on Windows.
- `edit` gets no git. `ImplementerHandoff` commits for the agent.

**D3. Running agent-written code is `full`-class.** An `edit` agent that may run a test command can edit a test and then run it, which is code execution as the user. Path scopes can't contain that, and a throwaway `HOME` doesn't either, because absolute paths still open.
- So a runner reports `runs_agent_code`, and loading refuses such a node without `--allow-full`. This is the conservative option; it is logged as D-away and is the user's call.
- The verifier's gate also runs with throwaway `HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_*` and CLI config directories, as defence in depth.

**D4. Strip agent-tool configuration from verifier checkouts.** Other CLIs can't be probed here. Removing `.claude`, `.gemini`, `.codex`, `opencode.json` and `.mcp.json` from a verifier's checkout stops a committed file from steering any of them.
- HEAD still equals the SHA, and the removed paths go into the run record.

**D5. Fail closed on orphan identity.** The pid file records the process start time:
- `/proc/<pid>/stat` field 22 on Linux;
- `GetProcessTimes` on Windows;
- `ps -o lstart` elsewhere.

A kill needs a matching start time, plus the command line where it is readable. Anything that can't be verified is not killed.

**D6. Reserved artifacts by declaration.** Core can't import runners, so a runner declares `produces = {...}`, just as it declares `requires`. A key that any node produces may be written only by nodes that produce it. The verifier resolves `refs/heads/<branch>`; the branch must be the one `Worktrees` names, and its head must equal the SHA. A mismatch is a `PreconditionMissing`, which is not retried, because retrying a stale handoff only spends calls.

## Risks / Trade-offs

- `--restricted` is not in the claude docs I could read, only in `--help`. The probe is the evidence, for each version.
- Requiring `--allow-full` for test-running implementers is stricter than Phase 1. The graph still runs; the opt-in now states what it means.
- Windows path handling of `./**` is not probed here.
