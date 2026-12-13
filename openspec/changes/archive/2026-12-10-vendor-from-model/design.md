## Context

Design D9 (terminal-runners) added the vendor gate with the vendor taken from the runner's CLI spec. The
user's item 9 asks for the vendor of the pinned model. The amendment of 2026-12-09 adds: a verifier, judge
or auditor from the same vendor as the author gives at most "inconclusive (same vendor)", with or without
`--allow-same-vendor`.

## Decisions

### V1. The model's name decides, and anything unclear is unknown
A wrong "different vendor" silently defeats the gate; a wrong "unknown" only refuses a graph, and the
user can pin a known model. So the classifier fails closed:
- it reads the family from the last path segment of the model id (`claude-`, `gpt-`, `gemini-`, the
  Claude aliases `opus`, `sonnet`, `haiku`, `fable`, ...);
- it strips a context suffix such as `[1m]`, an effort suffix such as `@high`, and a dotted region or
  provider prefix as Bedrock writes it;
- a provider segment it knows (`anthropic/`, `openai/`, `google/`) must agree with the family, or the
  vendor is unknown;
- an aggregator segment (`openrouter/`, `amazon-bedrock/`) is passed through;
- no family match is unknown, never a guess.

### V2. Which nodes are gated
The implementer and every checker (roles `verifier`, `judge`, `auditor`) must have a known vendor, with
or without the override. Other nodes, and runners that are not model CLIs (scripted, GPU jobs), are not
gated; they declare their own vendor as before.

### V3. The override caps, it does not pass
Without the override, a same-vendor checker is refused at load, as before. With it, the graph loads,
and that checker's `pass` is rewritten to `inconclusive (same vendor)`:
- in its run record;
- in the verdict the final gate reads;
- in the `verdict` artifact the next agent sees.

`fail` stays `fail`. A `final` that rests on such a verdict is accepted, so the run is not stuck, but the
run ends with status `inconclusive` and its result says why. Nothing that reads `done` sees it: the
notification has no pass mark, and verify-graph's `run_done` check fails.

### V4. `agy`
Antigravity's CLI is a follow-up: a `SPECS` entry needs its pinned version, flags read from `--help`,
and a containment probe run before it may run above read-only. Not built here.

## Risks

- A new model family is unknown until it is added. That refuses a graph; it never passes one.
- Runs with the override end `inconclusive` where they used to end `done`. That is the point of the
  amendment, and it is noted in the PR as a behaviour change.
