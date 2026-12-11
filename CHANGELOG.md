# Changelog

All notable changes to `babregen-slm` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
