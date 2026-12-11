# `babregen-slm` — Local SLM-Guided Orchestrator & Coach for `babregen`

> **Status: Private Pre-Release** — This repository is currently **private** and has **not yet been published to PyPI** (protected by the `Private :: Do Not Upload` classifier in `pyproject.toml`). The Python package structure, Quarto documentation, and release runbook are prepared for a future public GitLab + PyPI release.

A **zero-dependency** (Python 3.11+ standard library only, matching `babregen` ADR 0001) standalone companion package that guides you step by step through all 11 stages of a [`babregen`](https://gitlab.git.nrw/thomas.bartz-beielstein/babregen) regenerative-software study using a **deterministic workflow orchestrator** paired with a **bounded local Small Language Model (SLM) Coach**.

- **GitLab Repository (currently private):** <https://maans04.gm.fh-koeln.de/bartzbeielstein/babregen-slm>
- **Quarto Documentation Target:** <https://advm1.gm.fh-koeln.de/~bartz/babregen-slm/>
- **License:** AGPL-3.0-or-later ([LICENSE](LICENSE))
- **Supported `babregen` Contract:** `>=0.11.0, <0.12.0` (verified at preflight)

---

## Core Design

1. **Deterministic core owns all execution:** Replaces all 10 ephemeral shell variables (`MODEL`, `MODEL_FILE`, `SHA`, `PROPOSER`, `A`, `G`, `C`, `GEN`, `ARCHIVE`, `PUBLISHED_TAG`) with `.babregen-slm/session.toml`, dynamically reads controls/units/seeds/repetitions from `regen/ui.toml` or `plan.toml`, and executes exact `argv` arrays (`shell=False`) with SHA-256 approval digests and `.babregen-slm/audit.jsonl` logging.
2. **Bounded Local SLM Coach & Authoring Assistant:** Connects strictly over loopback to small local open-weight models in LM Studio (`http://127.0.0.1:1234/v1` — zero cloud/frontier APIs, zero `json_schema` quirks, automatic `--parallel 1` lock) for stage explanations, Q&A, error diagnosis, interactive `[[intent]]` / `decisions` / `@pytest.mark.regen` evaluation drafting (`draft-intent`, `draft-decision`, `suggest-evals`), and protocol/deviation drafts—with an instant deterministic offline fallback.
3. **Hard mutation-gate blinding firewall:** Structurally blocks any file read, log excerpt, UI response, or Coach query targeting `gate/sealed/` (`first.toml`, `second.toml`, `assignment.toml`) until `verdicts.toml` exists.
4. **Preflight & invariant guards:** Checks `babregen --version`, duplicate `lms load` (`:2`) instances, empty `MODEL`/`SHA` freezes, wrong working directories, dirty git trees, remote publish collisions, completed-run repeat protection, hash-safe `$HOME` scrubbing (`scrub-home`), and exact-hash download matching (`find-intake`).

---

## Installation (Private Pre-Release)

```bash
git clone git@maans04.gm.fh-koeln.de:bartzbeielstein/babregen-slm.git
cd babregen-slm

uv tool install .                                  # Standalone CLI install
# or: uv pip install -e .                          # Editable dev install
# or: PYTHONPATH=src python3 -m babregen_slm --version  # Zero-install stdlib run
```

> **PyPI (`uv tool install babregen-slm`):** Planned once the public release is published (see [docs/releasing.qmd](docs/releasing.qmd)).

---

## Quickstart

```bash
# 1. Initialize persistent session (caches 36 GB GGUF SHA-256 once)
babregen-slm init \
  --project-root ~/regen-study/babregen-examples/mathregen \
  --model qwen4-35b-a3b \
  --compute-sha

# 2. Inspect resolved A/G/C paths, plan source, and preflight invariants
babregen-slm show-config
babregen-slm preflight

# 3. View all 11 stages and run (optionally bounded via --limit N)
babregen-slm status
babregen-slm next
babregen-slm run --dry-run
babregen-slm run --limit 5

# 4. Ask the Local SLM Coach or interactively author validated babregen records
babregen-slm ask "Why did babregen check report COMPACT06?"
babregen-slm draft-intent --unit fibonacci --write
babregen-slm suggest-evals --unit fibonacci
babregen-slm draft-decision --id exact-int-fib --write

# 5. Launch the loopback Local Web Cockpit (dry-run by default; --live for real runs)
babregen-slm web --port 8765
```

---

## Documentation (Quarto Website)

| Page | Source | Contents |
|:--|:--|:--|
| **Home** | [`index.qmd`](index.qmd) | Overview, safety model, quickstart, and site map |
| **Getting Started** | [`docs/getting-started.qmd`](docs/getting-started.qmd) | Prerequisites, private/local installation, session setup, and coaching modes |
| **10-Minute Sandbox Tutorial** | [`docs/tutorial.qmd`](docs/tutorial.qmd) | Hands-on throw-away sandbox tour (CLI, `draft-intent`, blinding, `$HOME` scrub, Web Cockpit) |
| **End-to-End Walkthrough** | [`docs/walkthrough.qmd`](docs/walkthrough.qmd) | Architecture diagram and illustrated Stage 1–11 guide (CLI & Web Cockpit) |
| **Recipes & Troubleshooting** | [`docs/recipes.qmd`](docs/recipes.qmd) | Error diagnosis, Stage 7 `--limit`/resume, Stage 9 blinding & `find-intake`, Stage 10 practice coding, and `$HOME` scrubbing |
| **CLI, Web UI & Config Reference** | [`docs/reference.qmd`](docs/reference.qmd) | All 17 CLI subcommands, `session.toml`, `audit.jsonl`, HTTP API, and invariant check IDs |
| **Architecture & Design** | [`docs/architecture.qmd`](docs/architecture.qmd) | Friction audit, 5 roles, 4-option trade-off matrix, module layout, and validation criteria |
| **Hosting & Publishing** | [`docs/releasing.qmd`](docs/releasing.qmd) | Private safeguards, `make doc-publish` via `scp`, and future public GitLab + PyPI checklist |

---

## Development, Verification & Docs

```bash
make verify                # Full local check: zero deps, syntax, tests, Quarto render & link check
make test                  # Unit, integration, and fault-injection test suite
make doc-preview           # Preview Quarto site locally with live reload
make doc-publish DRY_RUN=1 # Preview exact ssh + scp commands
make doc-publish           # Upload _site/ to advm1 via scp
make build                 # Build sdist and wheel into dist/
```

See [CHANGELOG.md](CHANGELOG.md) for release history.
