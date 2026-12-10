## Why

Steering re-reviewed `runner-containment` at `c2d1bbc` (PR #3 comment, 2026-12-09 10:32 UTC). The `claude` path is contained, but the other CLIs and the verifier's inputs still have holes:
- opencode and codex `edit` run a shell nobody has probed.
- Implementer-written instruction files (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`) reach the verifier.
- The strip is case-sensitive.
- `gate` isn't reserved, and a missing gate passes silently.
- The scope check runs only in a test, on one fixed command.
- The job pidfile sits where an agent may write.
- `change_id` is optional.

Section 7 of `runner-containment` (`9f814f6`) already closed three of the review's items:
- Defect 1, the strip before the gate (7.1: the gate gets its own checkout).
- Risk 4, verdicts from rejected calls (7.3).
- Risk 12, the `console_token` redaction (7.2).

## What changes

- **Unprobed CLIs are refused above `read-only`.** A runner says whether its CLI's flags have probe evidence. `edit` and `full` on an unprobed CLI are refused unless the graph is started with `--allow-unprobed`. Today only `claude` has evidence, so codex, gemini and opencode are `read-only` by default. This covers defect 2 (opencode `edit`), risk 3 (codex `edit`) and risk 9 (gemini `--skip-trust` at `edit`) with one check, not three special cases.
- **The scope check runs where the rule is built.** `cli_specs` refuses a test command that is an interpreter or shell with inline code (`python -c`, `node -e`, `sh -c`, `cmd /c`, `pwsh -Command`). Before matching, it normalises the program name: basename, `.exe` dropped, case folded. The test calls the same function. The every-spec check also covers resume invocations.
- **Writes under `.git` are refused.** Whether `--restricted` allows them was steering's open question. The probe answers it, and the handoff commits with hooks disabled.
- **Verifier checkouts lose instruction files too.** `AGENTS.md`, `CLAUDE.md` and `GEMINI.md` go at any depth, and matching ignores case. The gate's checkout is not stripped, because the gate runs the project's own tests, and those may read `AGENTS.md`.
- **`gate` is reserved.** Only the verifier handoff produces it. A verdict with no test gate is recorded as `none`, not `None`, and the run's log says that `final` was accepted without a test gate.
- **The job pidfile moves** out of the job's working directory into agentgraph's own state directory.
- **`change_id` is required** on `VerifierHandoff`.

## Not in this change

- Image-name checks on Windows and the check-then-kill race on PID reuse (risks 5 and 11) move to backlog 3, `runner-hardening`. They need Windows process tests (reserve 12).
- Gate isolation beyond a throwaway home (defect 3's remainder: absolute paths, network, same OS user). The `--allow-full` opt-in stays the control.
- Probing codex, gemini and opencode. None are installed here, so they stay refused above `read-only`.
