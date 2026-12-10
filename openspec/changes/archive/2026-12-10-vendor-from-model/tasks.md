## 1. Vendor from the model

- [x] 1.1 `vendor_of_model`: decide from the model-name family, with aliases, effort and context suffixes stripped; provider prefixes must agree; aggregators pass through; anything else is unknown. Table test with adversarial ids, one mutant per rule.
- [x] 1.2 `HeadlessRunner.vendor` from its model, with the reason when unknown. Same CLI, different-vendor models pass the gate; different CLIs, same-vendor models are refused.
- [x] 1.3 At load, an implementer, verifier, judge or auditor with no pinned model or an unknown vendor is refused, with or without the override.

## 2. Same vendor gives at most inconclusive

- [x] 2.1 Judge and auditor are gated like a verifier.
- [x] 2.2 With the override, a same-vendor checker's `pass` is recorded as `inconclusive (same vendor)`, and the `verdict` artifact says so; `fail` stays `fail`.
- [x] 2.3 A run that ends on such a verdict ends with status `inconclusive`, never `done`; notify gives it no pass mark; the console shows it.

## 3. Docs and follow-up

- [x] 3.1 Spec delta, the AGENTS.md row, the features map, the CLI help text.
- [x] 3.2 Follow-up recorded: an `agy` runner spec and its containment probe (not built).
