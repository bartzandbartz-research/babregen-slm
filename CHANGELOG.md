# Changelog

All notable changes to `babregen-slm` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Breaking
- The interface works with babregen 0.14, whose `regen/ui.toml` has no key `pilots`. A study is the only kind of work, so the choice of pilots is removed. The start page has the form of the protocol record and the study directory and nothing else. The route `POST /pilots`, the counter "pilots" of the top bar and the kind of job `pilots` are gone. The overview shows one table for the project, with a row for every module below the package directory of `regen/architecture.toml`, and the list "unrecorded" of the steps takes the same modules.
- Removed from `babregen_slm.ui`: `status.PilotStatus`, `status.pilot_status`, `project.Package`, `project.packages`, `project.pilot_modules` and the field `pilots` of `steps.Context`. Added: `status.project_rows` and `project.project_modules`.
- A run takes the model, its SHA-256, the context length, the template and the reasoning mode from the table `[plan.generator]` of `regen/ui.toml`, and from nowhere else. The page "Settings" is removed, with the routes `GET /settings`, `POST /settings` and `POST /settings/hash`, the entry "Settings" of the top bar and the button "Use these values". A person no longer compares values with the protocol record by eye: the interface compares and shows a difference only if there is one. `babregen local` has no sampling option in the table, so a run takes the defaults of the command for temperature, top-p, top-k and the scoring time limit, and the attempts of the plan.
- A project whose `regen/ui.toml` has no table `[plan.generator]`, or whose table leaves one of the five values open, cannot start a run from the interface. The page "Study" and the step `local` name the file and the table and give the command `babregen plan FILE`. No fallback to earlier settings is left.
- `machine.toml` holds the port and `[local] endpoint` only. A file of an earlier version that still holds `model`, `model_sha256`, `context_length`, `template` or `reasoning` is refused when the server starts, with a message that names the file and the lines to delete. No value of those lines is read.
- The guard before a run is automatic. The model server must have the model and the context length of the plan loaded, as before, and the hash in `<study>/setup/model-sha256.txt` must equal `model_sha256` of the plan. A difference stops the page "Study" and the step `local` with a message that names both values and both sources. The button of the setup page writes the hash only if it equals the hash of the plan.
- Removed from `babregen_slm.ui`: `config.TEMPLATES`, `config.REASONING`, `config.machine_from_fields`, the fields `model`, `model_sha256`, `context_length`, `template` and `reasoning` of `config.LocalOptions`, `guide.GENERATOR_KEYS`, `guide.generator_differences`, and `routes.settings_page`, `routes.post_settings`, `routes.post_hash` and `routes.loaded_models`. `routes.server_ready` takes the `steps.Context` in the place of the options of `local`. Added to `babregen_slm.preflight`: `generator_gap` and `setup_hash_gap`. The kind of job `settings` and the state `settings` of the page "Study" are gone, and the states `generator` and `setup-hash` are new.
- The dependency floor `babregen>=0.14.0` is set when babregen 0.14.0 is released.
- One setup page at `/` replaces the pages "Start" and "Overview". It is the first page of the interface and the page that the browser opens. Its table "What the interface found" has one row for each detected value: babregen, the project with its git branch, its working tree and its upstream, the person (`git config user.name`), the package under study, the protocol record, the study directory, the plan, the model server with the model it has loaded, the model file with its hash, and the freeze tag. A row has the name, the value, the source and the state (ok, missing or differs, with one sentence if it is not ok). A value that cannot be read is a row and no error page, and a model server that is down is a row with the link "Check again". The page never computes a hash: it shows the hash that the setup of the study wrote, or "not computed yet". Below the table stand the one next action of the study, the form of the protocol record and the study directory, which are the only values a person chooses there, and the table of the modules in a closed section.
- The route `GET /overview` is removed, and so are the entries "Start" and "Overview" of the top bar, which now links "Setup", "Study" and "History". Every link that led to the overview leads to the page "Study", and the result page of every job, a push included, links "Back to the study". The table of the stages with the step that takes each stage on moved from the overview to the page "Study". The overview section "Study" with its typed block is gone, because the block of the next action says the same.
- Removed from `babregen_slm.ui`: `routes.start_page`, `routes.overview_page`, `routes.landing`, `routes.OVERVIEW_REFRESH` and the page functions behind the section "Study" of the overview. The server redirects a launch address to `/`. Added: `babregen_slm.ui.detected` (`Finding`, `findings`, `read_ui`, `read_machine`), `commit.repository` and `commit.Repository`, `preflight.setup_hash`, `routes.setup_page` and `web.is_typed`. The setup page holds a field, so a pending answer of the coach no longer reloads it.
- `lmstudio.model_files` never lists a file whose name starts with `mmproj-`. Such a file is the projector of a vision model and no model, and the setup step offered it for the hash.

### Changed
- The gate is prepared by one press. When the next action of a study is the gate, the page "Study" offers "Prepare the gate", a step that runs `babregen gate prepare <study>/gate <reports with survivors> -- <argv of gate-propose>` with an argument list and no shell. The job page shows the lines of babregen, which are counts, and then the next action, the commit of `seal.toml`. A second press on a sealed gate changes nothing. A preparation that was interrupted or failed is offered again as "Prepare the gate again", with the message of babregen, which names the stage and the path of the log and never its content.
- `regen/agents.toml` has a third role, `gate-propose`. Its words `{stage}` and `{dir}` are passed on to babregen unchanged, and `{model}` is replaced by the model of `[plan.generator]` in `regen/ui.toml`. `{model}` is available to the roles `coding-propose` and `coding-check` too, so the file need not name the model. A role that names `{model}` while the plan names no model is not run, and the page says so. A missing role is a "Stop" that names `regen/agents.toml` and the role, and an entry that is not approved is a "Stop" with the command `babregen-slm web --approve`, which stays a step of a terminal.
- The page of a gate directory says, for the steps before the seal, that the page "Study" takes them. It shows no command and no brief for them. The last commit of a gate takes `sealed/propose-first.log` and `sealed/propose-second.log` along if they exist, so that no untracked file is left. No page serves, lists or links these logs, and no page shows a verdict, a reason or any content of `sealed/` before the last rating.

### Removed
- The operator of a gate in a terminal and everything that served it: the block "This step has no button. You type it in a terminal." for the gate, the script `operate_gate.sh` of the examples, `status.operator_lines`, `status.GATE_COMMANDS`, `status.waits_for_operator`, `status.OPERATOR_NOTE`, `status.OPERATOR_SCRIPT`, `status.OPERATOR_STEPS`, `status.AFTER_SCRIPT`, `status.START_NOTE`, the fields `Stage.command`, `UnitRow.hint` and `UnitRow.command`, `guide.WHO["operator"]`, the operator steps of `reviews`, `review_pages._operator`, and the reload of the page "Study" while a gate waits for the operator. The refusal of a role for the gate in `agents` (`GATE_ROLES`) is gone.
- `reviews.Step` has the fields `who` and `text` only. `agents.expand` takes a mapping of the values for a role, and `agents.PLACEHOLDERS` is a mapping from a role to its words. Added: `agents.GATE_ROLE`, `agents.CODING_ROLES`, `agents.APPROVE_COMMAND`, `agents.NotApproved`, `agents.require`, `agents.command_of`, `agents.plan_model`, `status.PREPARE_STEPS`, `reviews.PREPARE_TEXT`, `reviews.PROPOSER_LOGS`, `results.collect_gate_prepare` and the step `gate-prepare`.

## [0.2.0] - 2026-12-11

Version 0.2.0 follows a review of 0.1.0 on 2026-12-11. The package is now the graphical interface of babregen in the browser plus a small local language model as coach. babregen decides and checks, in a terminal. This package drives babregen and never replaces its checks.

### Breaking
- The cockpit of 0.1.0 and its workflow are removed (see Removed). `babregen-slm web` now starts the interface that was `babregen ui` up to babregen 0.11.1. Its options are `--port N`, `--no-browser`, `--approve`, `--check` and `--mock-model`. The option `--live` is removed.
- The package has one runtime dependency, `babregen>=0.12.0`, and needs Python 3.13 or newer. Version 0.1.0 had no runtime dependency and needed Python 3.11.
- The settings of a machine are kept in `machine.toml` below the git directory. The plan of a study is the tracked file `regen/ui.toml`, which `babregen plan` writes too. The directory `.babregen-slm/` is no longer used.
- `draft-intent` and `suggest-evals` take the unit as an argument, and `draft-decision` takes the id as an argument. The option of the fixed answer is `--mock-model` and stands after the command.
- No command of this package runs a step of a study. The interface does that by a button, and babregen does it in a terminal.

### Added
- The interface, `babregen_slm.ui`, moved here from babregen (`babregen.ui` of babregen 0.11.1) with its tests and its unit records: the start page, the page "Study" with the one next action, the overview, the steps, the jobs, the settings, and the pages of the gate and the coding. The review page is served by the interface, the answers file is taken in through a file chooser, and each commit of the evidence chain is a button with a fixed list of files. `gate assign` and `gate seal` stay in a terminal.
- The page "Coach" (`/coach`, `/coach/ask`, `/coach/diagnose`). Every question is a job, so the list of jobs records what was asked and what was answered.
- `babregen_slm.preflight.require_babregen` checks the installed babregen at every start of the command line. It refuses a missing babregen and one that lacks the module `babregen.studyplan` or `babregen.studyfacts`.
- `make guard` checks that babregen is the one runtime dependency, and `make records` lets babregen check the records of this package in `regen/`.
- The decision record `regen/decisions/interface-from-babregen.toml`.

### Fixed
- The state of a study comes from babregen (`babregen.studyplan`, `babregen.studyfacts`). The state machine of 0.1.0 named the files of a study with the full unit name (`mathregen.fibonacci`) where babregen uses the last part (`fibonacci`). It saw a finished study as not started and offered to run it again.
- The server follows the rules of the interface of babregen: the exact `Host`, a launch token that is valid once, a session cookie, the own `Origin` and a form token for every POST, a body of at most 64 KiB, and a fixed route table. The cockpit of 0.1.0 executed commands for any web page: a POST from another origin without a token ran, and a negative `Content-Length` crashed the handler.
- The blinding of a gate rests on what the coach is given. The coach opens no file, and while a gate is blinded the output of a command is not passed to the model. The blinding of 0.1.0 was a filter of file names and question words, which a hard link or a rephrased question passed.
- `draft-decision --write` creates a record through `babregen.write.new_decision` and never replaces a record that exists. In 0.1.0 it overwrote one.
- `draft-intent --write` appends through `babregen.write.add_intent` and refuses new items once the study holds results.
- The check of the home path in `preflight` only reads. The command `scrub-home` of 0.1.0, which could rewrite files that are bound to a hash, is removed.
- `draft-deviation` keeps the words of the person in the block and prints the wording of the model beside it. In 0.1.0 the wording of the model replaced the words of the person in the block.
- The documentation no longer calls a log immutable. The audit log of 0.1.0, a plain file `audit.jsonl`, is removed.

### Removed
- The modules `web.py` (the old cockpit: a single page, no token, no check of `Origin` and `Host`), `workflow.py` (a state machine of its own with 11 stages), `session.py` (the file `session.toml`), `plan.py`, `executor.py` (the file `audit.jsonl` and the approval digests), `blinding.py` and `invariants.py`.
- The commands `init`, `status`, `show-config`, `next`, `run`, `scrub-home`, `draft-protocol`, `find-intake` and `interactive`.
- The documentation pages of the removed workflow: the sandbox tutorial, the walkthrough and the recipes.

## [0.1.0] - 2026-12-11

### Added
- **Persistent Session Store (`SessionStore`)** replacing all 10 ephemeral tutorial shell variables (`MODEL`, `MODEL_FILE`, `SHA`, `PROPOSER`, `A`, `G`, `C`, `GEN`, `ARCHIVE`, `PUBLISHED_TAG`) with `.babregen-slm/session.toml` and `(size, mtime)`-cached SHA-256 verification.
- **Thin Contract with `babregen`:**
  - `babregen --version` preflight compatibility check (`>=0.11.0, <0.12.0`).
  - Dynamic study-plan loader (`plan.py`) reading controls, units, seeds, repetitions, timeouts, and setup files from `regen/ui.toml` or `templates/study/plan.toml` when present.
- **11-Stage Deterministic Workflow Engine (`WorkflowEngine`):**
  - Modular per-stage action planners with automatic disk/git state detection across Stages 1–11.
  - Resumable Stage 7 batch queue (`run --limit N` support; never repeats completed runs; retries only retryable aborts up to `max_tries`; hard-stops on `internal`, `egress`, `model_mismatch`).
  - Explicit Stage 10 handling separating real rejected-run coding from opt-in practice coding (`--practice-coding`).
- **Preflight & Invariant Guards (`InvariantGuard`):**
  - Tool, git identity, project-root layout, freeze readiness, remote publish collision, idempotent `lms ps` duplicate detection (`:2`), `$HOME` leak scanning/scrubbing excluding hash-bound files (`scrub-home`), and exact-hash intake download matching (`find-intake`).
- **Mutation-Gate Blinding Firewall (`BlindingFirewall`):**
  - Structurally blocks file reads, context snippets, UI output, and SLM prompts from accessing `gate/sealed/` (`first.toml`, `second.toml`, `assignment.toml`) until `verdicts.toml` is written.
- **Approval-Gated Executor (`ApprovalExecutor`):**
  - Exact `argv` execution (`shell=False`) with SHA-256 approval digests, `--dry-run` preview mode, and immutable `.babregen-slm/audit.jsonl` audit trail.
- **Bounded Local SLM Coach & Record Authoring (`SlmCoach`, `SlmAuthor`):**
  - Loopback-only LM Studio client targeting small local open-weight models (`127.0.0.1`, `localhost`, `::1`; zero cloud/frontier APIs; zero `json_schema` reasoning quirks; `--parallel 1` mutual exclusion lock) with an instant deterministic offline troubleshooting knowledge base.
  - Interactive `draft-intent` assistant (AST-only inspection, vague-invariant critique, strict `babregen.spec` single-paragraph TOML validation, approval-gated `--write`, plus Web Cockpit `POST /api/draft-intent` panel), `draft-decision` provenance assistant, `suggest-evals` durable `@pytest.mark.regen` checklist generator, parameterized 13-clause `draft-protocol`, and `draft-deviation`.
- **Dual Frontends & Usability:**
  - Interactive CLI Copilot (`babregen-slm`) with `show-config`, `run --limit N`, and friendly first-run notices when `session.toml` has not yet been initialized.
  - Loopback Local Web Cockpit (`babregen-slm web`) with live-mode confirmation dialogs, active plan-source & session badges, and quick-ask starter chips.
- **Quarto Documentation & Packaging:**
  - Zero-dependency `uv_build` PEP 621 packaging (currently guarded with `Private :: Do Not Upload` for private pre-release), Quarto website (`_quarto.yml`, `index.qmd`, `docs/*.qmd`, `docs/pre-render.py`), and self-contained `Makefile` (`verify`, `test`, `doc`, `doc-check`, `doc-publish` via `scp`, `build`).
