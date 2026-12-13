## ADDED Requirements

### Requirement: A non-isolated gate says why
A passing gate that is not isolated SHALL read "inconclusive (gate not isolated: <reason>)" in its verdict's `gate` artifact, where the reason is one of the fixed list in the design (D3). The run SHALL still wait for the human gate, and an accept SHALL still end it `accepted`, never `done`.

#### Scenario: A different podman version
- **GIVEN** an entry for podman 5.7.0 and a gate on podman 5.8.0
- **WHEN** the gate passes
- **THEN** the verdict reads "inconclusive (gate not isolated: no entry for this identity: version)" and the run waits for the human gate

#### Scenario: A vendoring project without podman
- **GIVEN** a project that vendors `graph/` and builds its gate from a `podman` choice, on a machine with no podman
- **WHEN** a gate passes
- **THEN** it reads "inconclusive (gate not isolated: podman missing)", never a pass
