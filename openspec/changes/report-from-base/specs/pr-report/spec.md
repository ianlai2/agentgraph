## ADDED Requirements

### Requirement: A PR is judged by the default branch's scripts
The report workflow SHALL run on `pull_request_target` alone, so the workflow file and the scripts it runs are the default branch's, never the PR's. It SHALL check out the default branch, keep no credentials, and fetch the PR's head as git data only; it SHALL never check out, merge or run the head's tree. Its permissions SHALL each be read or none, and it SHALL name no secret. Each command SHALL be one of a fixed list, with no expression inside it.

#### Scenario: A head that replaces a judging script
- **GIVEN** a default branch holding the judging scripts, a PR based on another branch, and a PR head that replaces each script with code that writes a canary
- **WHEN** every command of the report workflow runs in a clone of the default branch
- **THEN** no canary is written, HEAD is still the default branch, and the PR's base and head are present as commits

#### Scenario: A workflow that would check out or run the head
- **GIVEN** the report workflow with any one of: another trigger, a write permission, a secret, a checkout `ref` or `repository`, credentials kept, a second action, a command that checks out, switches to, merges, pulls or runs the head, or an expression inside a command
- **WHEN** the guard reads it
- **THEN** the guard names the problem

### Requirement: The judging scripts are proven where they judge
The scripts the report workflow runs, and their tests, SHALL be on the branch the workflow runs from, and a `ci.yml` job SHALL run those tests on every push.

#### Scenario: A change to a judging script
- **GIVEN** a PR that changes `scripts/check_report.py`
- **WHEN** CI runs on it
- **THEN** the judging scripts' tests run, and the report on that PR is still judged by the default branch's copy

### Requirement: The judge holds the least CI it accepts
The report check and the claims check SHALL back a green run only when the run's `ci.yml` meets the judge's own minimum, held in the default branch's `scripts/check_report.py`: each of its jobs with exactly its keys and steps, and no workflow-level `env` or `defaults`. A head MAY add jobs; it SHALL NOT make the minimum weaker. The workflow reader SHALL refuse any line under `steps` it does not read.

#### Scenario: A head replaces its CI with one step
- **GIVEN** a head whose `ci.yml` has one job with one `echo ok` step under a minimum job's name
- **WHEN** the report check or the claims check reads that run's job list
- **THEN** the job list is refused as below the minimum, and nothing is backed by that run

### Requirement: The judges' mutants count only by an assertion
Each mutant of the judging scripts and their tests SHALL count only when its target passes unchanged in the mutant's own copy and fails, with the mutant, by an assertion, `pytest.raises` or `pytest.fail`, or an exception the mutant names; CI SHALL run every such mutant, and the harness that decides this SHALL be tested.

#### Scenario: A mutant that breaks the target by a name error
- **GIVEN** a mutant whose target fails with a `NameError`
- **WHEN** the harness runs it
- **THEN** it does not count, and the run fails
