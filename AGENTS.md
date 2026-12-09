# AGENTS.md

Instructions for every coding agent that works in this repo: Claude Code, Codex,
OpenCode, Gemini CLI, Gemini Code Assist, Antigravity, Jules, Copilot, and any
other agent. `CLAUDE.md` and `.gemini/settings.json` point here, so this file is
the single source of truth. Instructions in this file take precedence over skill
defaults (Superpowers says so itself).

## Project

<!-- Fill this in per project. Keep it short; agents can read the code. -->

- **What it is:** TODO, one or two sentences
- **Stack:** TODO
- **Install:** `TODO`
- **Test (all):** `TODO`
- **Test (one file):** `TODO`
- **Lint / typecheck:** `TODO`
- **Build / run:** `TODO`
- **Never do:** TODO (e.g. edit generated files, touch `prod` config)

## How work happens here

This repo is worked on by several different models and agents, often one after
another on the same change. **The repo is the memory, not the chat.**

- `openspec/specs/` is how the system behaves right now.
- `openspec/changes/<change-id>/` is work in progress: `proposal.md`,
  `design.md`, `specs/` (spec deltas), `tasks.md` (the progress tracker), and
  optionally `plan.md` and `notes.md` (see below).

Two tools, two jobs:

- **OpenSpec** owns *what* we build and the plan: proposals, specs, tasks,
  archive.
- **Superpowers** owns *how* we build it: TDD, debugging, review, verification.

### Lifecycle

| Phase | OpenSpec | Superpowers (if installed in your harness) | Output |
|---|---|---|---|
| 1. Explore (optional) | `openspec-explore` | `brainstorming` | Decisions go into the change, not a separate doc |
| 2. Propose | `openspec-propose` | — | `openspec/changes/<id>/` with proposal, design, spec deltas, tasks. **Stop for human review.** |
| 3. Detailed plan (big changes only) | — | `writing-plans` | `openspec/changes/<id>/plan.md` |
| 4. Implement | `openspec-apply-change` | `test-driven-development`, plus `subagent-driven-development` (or `executing-plans` if your harness has no subagents), `systematic-debugging` when stuck | Code, with `tasks.md` ticked as you go |
| 5. Verify | `openspec-verify-change` | `verification-before-completion`, `requesting-code-review` | Green tests, review findings fixed |
| 6. Finish | `openspec-archive-change` | `finishing-a-development-branch` | Specs updated, change archived, branch merged or PR opened |

How to invoke these differs by agent. See the table in `README.md`.

### Superpowers overrides for this repo

These override the Superpowers skill defaults:

1. **Don't write to `docs/superpowers/`.** Brainstorming results go into the
   change's `proposal.md` / `design.md` (via `openspec-propose`, or by editing
   them). `writing-plans` saves to `openspec/changes/<id>/plan.md`.
2. **One plan.** `tasks.md` is the progress tracker. If `plan.md` exists, each
   of its tasks says which `tasks.md` item it implements, and you tick
   `tasks.md`, not `plan.md`.
3. **Read before you ask.** If a change folder already exists, read it before
   brainstorming, and don't re-ask questions it already answers.
4. **Small stuff skips ceremony.** Typos, one-line fixes, dependency bumps and
   config tweaks don't need an OpenSpec change or brainstorming. They still need
   a test where one makes sense, and verification.
5. **Worktrees go in `.worktrees/`**, which is gitignored.

### No Superpowers in your harness?

Follow the same discipline by hand: write a failing test first and watch it
fail, write the smallest code that passes, run the full suite before claiming
anything is done, and show the command output as evidence.

## Handoff protocol (switching models or agents)

**Starting a session:**

1. Run `openspec list` to see the changes in progress.
2. Read the change's `proposal.md`, `design.md`, `tasks.md` and `notes.md`
   (and `plan.md` if present) before touching code.
3. Run the test suite so you know the baseline.

**Ending a session, or when you are about to run out of context:**

1. Tick every finished task in `tasks.md`. Only tick a task once its test
   passes.
2. Add an entry to the end of `openspec/changes/<id>/notes.md`:

   ```markdown
   ## YYYY-MM-DD — <agent / model>
   - Done: …
   - Next: … (the exact next task)
   - Watch out: … (failing tests, surprises, decisions made and why)
   ```

3. Commit, with the change id in the message (e.g. `add-auth: task 3.2 token refresh`).

## Review

Review with a **different provider** from the one that wrote the code when you
can. That catches more than a model reviewing its own work. Review against the
change's spec deltas, not just the diff.

## Conventions

- Commit messages: `<change-id>: <what>`, or `chore: …` / `fix: …` for work
  outside a change.
- Don't commit secrets, `.env` files, or anything under `.worktrees/`.
- Generated agent files (`.agents/skills/openspec-*`, `.claude/skills/openspec-*`)
  are managed by `openspec update`. Don't hand-edit them.
