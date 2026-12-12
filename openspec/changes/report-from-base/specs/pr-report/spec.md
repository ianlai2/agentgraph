## ADDED Requirements

### Requirement: A PR is judged by its base's scripts
The report workflow SHALL run on `pull_request_target` alone, so the workflow file and the scripts it runs are the base branch's. It SHALL check out the base, keep no credentials, and fetch the PR's head as git data only; it SHALL never check out, merge or run the head's tree. Its permissions SHALL each be read or none, and it SHALL name no secret. Each command SHALL be one of a fixed list, with no expression inside it.

#### Scenario: A head that replaces a judging script
- **GIVEN** a base holding the judging scripts and a PR head that replaces each with code that writes a canary
- **WHEN** every command of the report workflow runs in a clone of the base
- **THEN** no canary is written, HEAD is still the base, and the head is present as a commit

#### Scenario: A workflow that would check out or run the head
- **GIVEN** the report workflow with any one of: another trigger, a write permission, a secret, a checkout `ref` or `repository`, credentials kept, a second action, a command that checks out, switches to, merges, pulls or runs the head, or an expression inside a command
- **WHEN** the guard reads it
- **THEN** the guard names the problem

### Requirement: The judging scripts are proven where they judge
The scripts the report workflow runs, and their tests, SHALL be on the branch the workflow runs from, and a `ci.yml` job SHALL run those tests on every push.

#### Scenario: A change to a judging script
- **GIVEN** a PR that changes `scripts/check_report.py`
- **WHEN** CI runs on it
- **THEN** the judging scripts' tests run, and the report on that PR is still judged by the base's copy
