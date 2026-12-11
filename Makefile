# babregen-slm - local test, documentation, verification, build, and scp deploy workflow.
#
# Self-contained Makefile modeled on babregen's conventions (no cross-repo includes).

PKG            := babregen-slm
SITE           := _site
QUARTO_VERSION := 1.11.9

# Documentation host (published via scp). Override any of these on the command line, e.g.:
#   make doc-publish DRY_RUN=1
#   make doc-publish DEPLOY_PATH=/home/bartz/public_html/babregen-slm-staging
DEPLOY_USER    ?= bartz
DEPLOY_HOST    ?= advm1.gm.fh-koeln.de
DEPLOY_PATH    ?= /home/bartz/public_html/babregen-slm
DEPLOY_URL     ?= https://advm1.gm.fh-koeln.de/~bartz/babregen-slm/

# Use bash so `set -eo pipefail` works reliably on macOS (GNU Make 3.81 ignores .SHELLFLAGS).
SHELL          := /bin/bash

.DEFAULT_GOAL := help
.PHONY: help test no-runtime-deps syntax-check check-quarto doc doc-check doc-preview doc-publish verify build clean

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

test:  ## Run the full unit, integration, and fault-injection test suite
	PYTHONPATH=src python3 -m unittest discover -s tests -v

no-runtime-deps:  ## Fail if [project].dependencies in pyproject.toml is non-empty (ADR 0001)
	@echo "==> Checking zero runtime dependencies"
	@python3 -c "import sys, tomllib; d = tomllib.load(open('pyproject.toml', 'rb'))['project'].get('dependencies', []); print('  dependencies:', d); sys.exit(1 if d else 0)" || { \
		echo ""; \
		echo "  FAILED: [project].dependencies must stay empty (stdlib only, ADR 0001)."; \
		exit 1; }

syntax-check:  ## Compile all Python source and test files to catch syntax errors
	@echo "==> Bytecode syntax check (src/ and tests/)"
	@python3 -m compileall -q src tests

check-quarto:  ## Verify Quarto CLI is installed and check audited version pin
	@set -eo pipefail; \
	if ! command -v quarto >/dev/null 2>&1; then \
		echo "FAILED: quarto CLI not found in PATH."; \
		exit 1; \
	fi; \
	have=$$(quarto --version); \
	if [ "$$have" != "$(QUARTO_VERSION)" ]; then \
		echo "WARNING: quarto $$have found, $(QUARTO_VERSION) is the audited pin"; \
	else \
		echo "==> quarto $$have (matches audited pin)"; \
	fi

doc: check-quarto  ## Render the Quarto documentation website into _site/
	@set -eo pipefail; \
	quarto render --no-cache
	@echo ""
	@echo "==> Rendered: $(SITE)/index.html"
	@echo "    Preview locally : make doc-preview"
	@echo "    Publish via scp : make doc-publish   (DRY_RUN=1 to preview commands)"

doc-check:  ## Verify rendered _site/ HTML has zero unrendered shortcodes and zero broken internal links
	@echo "==> Checking rendered Quarto site ($(SITE)/)"
	@python3 docs/check_site.py "$(SITE)"

doc-preview: check-quarto  ## Serve the Quarto website locally with live reload
	quarto preview

doc-publish: doc doc-check  ## Render, verify, and upload _site/ to advm1 via scp (DRY_RUN=1 to preview)
	@set -eo pipefail; \
	if [ -n "$(DRY_RUN)" ]; then \
		echo "[DRY_RUN] Would run:"; \
		echo "  ssh $(DEPLOY_USER)@$(DEPLOY_HOST) \"mkdir -p $(DEPLOY_PATH)\""; \
		echo "  scp -r $(SITE)/. $(DEPLOY_USER)@$(DEPLOY_HOST):$(DEPLOY_PATH)/"; \
		echo "[DRY_RUN] Target URL: $(DEPLOY_URL)"; \
	else \
		ssh $(DEPLOY_USER)@$(DEPLOY_HOST) "mkdir -p $(DEPLOY_PATH)" && \
		scp -r $(SITE)/. $(DEPLOY_USER)@$(DEPLOY_HOST):$(DEPLOY_PATH)/ && \
		echo "Published: $(DEPLOY_URL)"; \
	fi

verify: no-runtime-deps syntax-check test doc doc-check  ## Run full local verification (deps, syntax, tests, Quarto docs & links)
	@echo "==> verify: all checks passed"

build: no-runtime-deps  ## Build sdist and wheel into dist/ via uv build
	rm -rf dist
	uv build

clean:  ## Remove local Quarto, build, and cache outputs
	rm -rf $(SITE) .quarto _variables.yml _inv dist build
