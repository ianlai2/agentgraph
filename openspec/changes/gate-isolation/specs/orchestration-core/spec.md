## ADDED Requirements

### Requirement: An isolated pass needs a proven backend entry
A passing gate SHALL be recorded as "pass (isolated)" only when the backend's identity reported at gate time (backend name, version, toolchain image digest, OS) equals an `ISOLATED_GATES` entry. Each entry SHALL record that identity, the probe version, and the CI run and commit where the probe was clean with all its mutants killed. Any other passing gate SHALL be recorded as today: "inconclusive (gate not isolated)", or "inconclusive (gate not isolated), accepted for dogfood" under `--dogfood`.

#### Scenario: A backend that is not the one proven
- **GIVEN** an entry for one backend version, and a gate whose backend reports another version
- **WHEN** the gate passes
- **THEN** the result is "inconclusive (gate not isolated)" and the human gate decides

#### Scenario: No entry, no isolated pass
- **GIVEN** `ISOLATED_GATES` with no entries
- **WHEN** a gate passes through any backend
- **THEN** the result is never "pass (isolated)"
