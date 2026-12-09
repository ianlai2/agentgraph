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

## Decisions made while user away

The steering session relayed (about 06:30 UTC) that the user is away for
about 8 hours and asked for its review to stand in for user approval. The
user did not confirm that delegation in this session. So:

- **D-away-1:** I continue on branch `terminal-runners` behind a draft PR
  only: no merge, no deploy, no paid services, no force-push other than
  `--force-with-lease` on this branch. Everything stays reviewable and
  revertible.
- **D-away-2 (superseded at 06:20 UTC):** The user authorized implementation
  directly in this session. They set the session goal "Finish Phase 1 (change
  terminal-runners) per the steering session's plan … Never merge or deploy."
  TDD starts now. **Merge approval is still the user's, and separate.**
  Steering review findings are still applied as they arrive.
- **D-away-3:** Layout changed to a self-contained `graph/` directory (design
  D1) at steering's request, so Phase 2 can vendor it by copying.
- **D-away-4:** The real `claude`-CLI run is attempted once in the cloud.
  Whatever the result, steering will rerun it on the user's PC (`claude`
  2.1.303; no codex, gemini, opencode or openspec there).

## 2026-12-09 — Claude (agentgraph cloud session)

- Done:
  - Ran agentic-starter `scripts/adopt.sh` (commit 7b1abac).
  - Wrote this change's proposal, design, spec deltas and tasks.
  - Pinned the CLI versions from `--help`.
- Next: steering review plus user approval of this change, then task 1.1.
- Watch out:
  - Only `claude` is authenticated in the cloud container. Codex, gemini and
    opencode are installed for `--help` only.
  - Gemini can't resume by id (design D3).
  - Nested `claude -p` inside this session runs on the user's OAuth login.
