# Spec Delta

## ADDED Requirements

### Requirement: The console token stays private
The token file SHALL be created readable only by its owner, from the moment it exists. A `MONITOR_TOKEN` shorter than 24 characters SHALL be refused without echoing it. The token SHALL never be printed; `serve` SHALL say where it is. Every orchestrator SHALL register the token beside its mailbox for redaction. `serve` SHALL refuse a non-loopback address unless `MONITOR_TOKEN` is set.

#### Scenario: An outside bind without a token is refused
- **GIVEN** `graph serve --host 0.0.0.0` with no `MONITOR_TOKEN`
- **WHEN** it starts
- **THEN** it exits non-zero naming `MONITOR_TOKEN`, before listening

#### Scenario: The token is never printed
- **GIVEN** `graph serve` with a generated token
- **WHEN** it prints its console line
- **THEN** the line names the token file, and the token appears nowhere in its output

### Requirement: Notifications are redacted, sent over https and never skipped
Notification titles and messages SHALL be redacted. The notification server SHALL be https, or plain http only to this machine; otherwise notifications are off with a one-line reason. The cursor SHALL advance past an item only once it was sent. A run that ended without a test gate SHALL NOT be announced with a pass mark.

#### Scenario: A failed send is retried
- **GIVEN** a notification server that fails one POST
- **WHEN** the next poll runs
- **THEN** that item is sent again, and none after it was skipped
