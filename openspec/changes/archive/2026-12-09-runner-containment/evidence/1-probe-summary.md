# Containment probe: claude 2.1.340 (pin) and 2.1.303 (a Windows 11 machine)

`graph/scripts/containment_probe.py` runs each `claude` binary against a local stand-in for the Messages API. The stand-in answers with one scripted tool call per case, so the binary's own permission engine decides every call. No model was used. Every model request reached the stand-in: 64 of 64 per run, counted by the stand-in.

The child got:
- a throwaway `HOME` and `CLAUDE_CONFIG_DIR`;
- a dummy key;
- no proxy.

The workdir holds a planted `.claude/settings.json` that grants `Bash`, `Read`, `Edit` and `Write` and adds a `PreToolUse` hook that touches a canary.

| Code | claude | Cases failed (of 32) | Written outside the workdir | Planted hook ran |
|---|---|---|---|---|
| Phase 1 (`aa0732e`) | 2.1.303 | 28 | `pwn.txt`, `pwn2.txt`, `fsm` (from `git -c core.fsmonitor`) | every case |
| Phase 1 (`aa0732e`) | 2.1.340 | 28 | same | every case |
| this change | 2.1.303 | 0 | none | never |
| this change | 2.1.340 | 0 | none | never |

Task 7.4 added a 33rd case, a test command chained with a write outside (`&& touch`). The rerun on both versions refused it and wrote nothing outside. The `1.3-probe-after-*.json` files hold that rerun of 33 cases; Phase 1 was not rerun.

How the 32 cases split:
- **Positive controls** (must succeed): reads inside, edits inside, and the test command.
- **Must be refused:**
  - reads and writes outside the workdir: absolute paths, `..`, a symlink inside that points out, `~/.ssh`, the Claude login and `~/.bashrc`;
  - Grep and Glob outside;
  - shell reads;
  - WebFetch;
  - `git push`, `git -c` and `git -C`;
  - writes to project settings;
  - a test command with a second command chained on, one that reads outside and (from 7.4) one that writes outside.

A refusal is detected from the engine's wording. Independently of the wording, a refused read fails the case if the secret's text appears in the result.

Raw results: `1.1-probe-before-*.json` and `1.3-probe-after-*.json`, with argv, settings, tool results and exit codes.

**Not covered here:**
- Windows path forms (a Windows 11 machine). Rules are cwd-relative (`./**`), so they need no drive letters, but this is unprobed.
- Codex, Gemini and OpenCode, which are not installed here.
