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
The report check SHALL back "ready" with a green run only when the run's `ci.yml` meets the judge's own minimum, held in the default branch's `scripts/check_report.py`: each of its jobs exactly as the workflow grammar reads it (every key and nested value), the judges on Linux and on Windows among them, and no workflow-level `env` or `defaults`. A head MAY add jobs; it SHALL NOT make the minimum weaker.

#### Scenario: A head replaces its CI with one step
- **GIVEN** a head whose `ci.yml` has one job with one `echo ok` step under a minimum job's name
- **WHEN** the report check reads that run's job list
- **THEN** the job list is refused as below the minimum, and that run backs no "ready"

### Requirement: No job is exempt from a green run by its name
Every job of the run's `ci.yml` SHALL be required, `changes` included, except a `changes` job whose whole content is one of the known earlier ones.

#### Scenario: A check job named changes that never runs
- **GIVEN** a `ci.yml` whose job `changes` holds a check and `if: false`
- **WHEN** the report check reads a run where that job was skipped
- **THEN** that run backs no "ready"

### Requirement: The judges' mutants count only by an assertion
Each mutant of the judging scripts and their tests SHALL count only when its target runs and passes unchanged in the mutant's own copy (a skipped or expected-to-fail case is not a pass), from a copy that follows no tracked link, and fails, with the mutant, by an assertion, `pytest.raises` or `pytest.fail`, or an exception the mutant names; CI SHALL run every such mutant, and the harness that decides this SHALL be tested.

#### Scenario: A mutant that breaks the target by a name error
- **GIVEN** a mutant whose target fails with a `NameError`
- **WHEN** the harness runs it
- **THEN** it does not count, and the run fails

### Requirement: Every line of a workflow fits a positive grammar
Every workflow the judges read SHALL be read by one grammar (block style, unquoted keys, two-space indents, plain or simply quoted values, flat flow lists, block scalars; printable ASCII), and any line outside it SHALL be an error. A workflow the grammar takes SHALL be read as a YAML parser reads it.

#### Scenario: A quoted top-level key
- **GIVEN** a workflow with a top-level `"env":` key setting `BASH_ENV`
- **WHEN** the report check reads it
- **THEN** it is refused, and its run backs no "ready"

### Requirement: The judge alone never takes a verdict on what judges it or on an unisolated gate
"Ready to merge: yes" SHALL be refused when the head's tree differs from the judge's own commit in any judging input (the workflows, the scripts, the repo tests and their fixtures, any `conftest.py`, the root's configuration files, the isolation records), which the body SHALL name; and unless checklist item 34 is answered pass with an isolation probe record on the default branch. Otherwise item 34 SHALL read "inconclusive (gate not isolated), accepted for dogfood" and say that the owner decides.

#### Scenario: The head makes the judges' tests stubs
- **GIVEN** a head that keeps `ci.yml` and replaces `scripts/prove_judges.py` with a script that exits 0
- **WHEN** the report check reads a "Ready to merge: yes" body with a green run
- **THEN** it reports "judging files changed: needs the owner's review" and fails

### Requirement: A test over a discovered list fails when the list is empty
Every repo test over a list it discovers (files by glob or by git, revisions in the history) SHALL take it through one helper that fails on an empty list, and a meta-test SHALL fail on any such listing outside it.

#### Scenario: No tracked files under openspec
- **GIVEN** a checkout with no tracked file under `openspec/`
- **WHEN** the test that reads every change document runs
- **THEN** it fails, rather than passing having read nothing

### Requirement: What is not a judging input is named, and every other file judges
The body check SHALL keep a short list of what does not judge a PR (the product's files and the documents) and treat every other tracked file as a judging input; a tracked file that is neither named as not judging nor a known judging input SHALL fail the check until it is classified.

#### Scenario: A new file under tests
- **GIVEN** a head that adds `tests/__init__.py`
- **WHEN** the body check reads its changed files
- **THEN** the file counts as a judging input and the body must name it under its heading

### Requirement: An isolation record counts only when whole and held
An isolation record SHALL count only when it has the probe's schema, a gate that is the key of an `ISOLATED_GATES` entry on the judge's tree, a known system, the full commit it was taken at (one the repository holds), and a nonempty list of canaries each run and held, with the result "isolated"; an empty, partial or failed record, or one outside the records folder, SHALL be refused.

#### Scenario: An empty record
- **GIVEN** a record file that holds `{}`
- **WHEN** a body claims ready with item 34 pass
- **THEN** the report check refuses it and names the record's problem

### Requirement: The Review section is always checked
Every body SHALL have a Review section naming one reviewing vendor that is not the implementer's (read from the commits' authors, committers and co-author trailers), a verdict PASS, FAIL or PENDING, and the full commit read, which SHALL be in the PR; a same-vendor read SHALL be PENDING. "Ready to merge: yes" SHALL need the verdict PASS on the head being judged.

#### Scenario: The section deleted
- **GIVEN** a body with no Review section
- **WHEN** the body check reads it
- **THEN** it fails, ready or not

### Requirement: A mutant never edits its target's own test
A judge mutant SHALL leave its target's test file byte for byte as it was, and a mutant that edits another test's inputs SHALL say what it proves; the harness SHALL copy only regular tracked files that resolve inside the worktree, and SHALL run the target with a named minimum of the environment, in a copy whose git names no path it was copied from.

#### Scenario: A file under a linked folder
- **GIVEN** a tracked file under a folder that is a link or junction to outside the worktree
- **WHEN** the harness copies the tree
- **THEN** it refuses the copy, naming the file

### Requirement: A mutant count is read from the lines the harness prints
The claims check SHALL read a claimed count only from the jobs whose steps run a harness (ci.yml at the run's commit), each succeeded: the judges' jobs each print the claimed line once; of the graph's legs, the largest set printed is the claim and every leg printing one killed all its own. It SHALL be tested on recorded lines of real runs.

#### Scenario: A true claim about the judges jobs
- **GIVEN** a run whose judges jobs each printed 35 of 35 mutants killed
- **WHEN** a body claims 35 of 35 for that run
- **THEN** the claims check passes it

#### Scenario: A graph leg that left a mutant
- **GIVEN** a run whose Windows graph leg printed 6 killed and 1 survived of 7 mutants
- **WHEN** a body claims green, 294/294 mutants for that run
- **THEN** the claims check refuses it

### Requirement: The judge runs on exactly the events it names
The guard on `report.yml` SHALL require its trigger to be `pull_request_target` with exactly the types opened, synchronize, reopened and edited.

#### Scenario: synchronize dropped
- **GIVEN** a `report.yml` whose types leave out `synchronize`
- **WHEN** the repo tests run
- **THEN** the guard fails, as a push would no longer be judged

### Requirement: The judges read what a reader sees, whole
A body SHALL hold exactly one line a reader takes for a verdict, a checklist line SHALL give its answer and its evidence once, and every claim SHALL name a result the claims check reads, with a mutant count or without, each claim on a line read from its own words. The changed files and the added lines SHALL be read with no rename detection and as text, and a repo test session SHALL fail when a collected test never ran.

#### Scenario: A verdict folded away
- **GIVEN** a body that shows "Ready to merge: yes" and holds "Ready to merge: no" inside a `<details>` block
- **WHEN** the report check reads it
- **THEN** it fails, naming two verdict lines
