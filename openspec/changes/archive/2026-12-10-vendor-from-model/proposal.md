## Why

The vendor gate keeps a verifier from sharing a vendor with the implementer it checks, because a model
is likeliest to miss its own vendor's mistakes. It took the vendor from the CLI that drives the agent
(`claude-cli` meant anthropic, `codex-cli` openai). That is wrong both ways:
- one CLI can drive another vendor's models (opencode drives any provider's);
- two different CLIs can drive the same vendor's models.

So the gate could refuse a sound graph and pass an unsound one (the user's item 9). The override also had
a hole: with `--allow-same-vendor`, a same-vendor verifier's "pass" counted as a full pass.

## What Changes

- The vendor comes from the pinned model, never from the CLI. A known family in the model's own name
  decides it, and provider prefixes must agree with it. Aggregator prefixes (openrouter, bedrock regions)
  are passed through.
- An implementer, verifier, judge or auditor with no pinned model, or a model from no vendor agentgraph
  knows, is refused at load, with or without the override.
- A verifier, judge or auditor from the same vendor as an implementer is refused at load without the
  override. With it, its "pass" is recorded as `inconclusive (same vendor)`: the run may end, but it ends
  with status `inconclusive`, never `done`, and no notification or check reads it as a pass.
- Recorded as a follow-up, not built: an `agy` (Antigravity) runner spec and its containment probe.

## Capabilities

### Modified Capabilities
- `orchestration-core`: "Verifiers use a different vendor from implementers"

## Impact

- `graph/agentgraph/runners/cli_specs.py`: `vendor_of_model`.
- `graph/agentgraph/runners/headless.py`: the runner's vendor, and why it is unknown.
- `graph/agentgraph/core/orchestrator.py`: the gate, the cap and the `inconclusive` end.
- `graph/agentgraph/notify.py` and the console: the new status.
- Behaviour change: a graph run with `--allow-same-vendor` no longer ends `done` on its verifier's pass.
