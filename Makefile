# babregen-slm - local test, documentation, verification, build, PyPI upload, and scp deploy workflow.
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

# The section of ~/.pypirc that holds the upload token of this project (twine reads the
# variable). Override it for a rehearsal: make publish TWINE_REPOSITORY=testpypi
TWINE_REPOSITORY ?= babregen-slm
export TWINE_REPOSITORY

# Use bash so `set -eo pipefail` works reliably on macOS (GNU Make 3.81 ignores .SHELLFLAGS).
SHELL          := /bin/bash

.DEFAULT_GOAL := help
.PHONY: help test test-fast lint format guard records corpus syntax-check check-quarto doc doc-check doc-preview doc-publish verify verify-log build publish clean

# How Python is run. The default is the environment of this project (uv sync). To work
# against a checkout of babregen that is not released yet, name its source directory:
#   make verify BABREGEN_SRC=../babregen/src PY=../babregen/.venv/bin/python
PY           ?= uv run python
BABREGEN_SRC ?=
PYPATH       := $(CURDIR)/src:$(CURDIR)/tests$(if $(BABREGEN_SRC),:$(abspath $(BABREGEN_SRC)))

help:  ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

test:  ## Run the whole test suite (no model is loaded: a fake server and a mock client)
	PYTHONPATH=$(PYPATH) $(PY) -m pytest -q

test-fast:  ## Run the tests without the slow end-to-end ones
	PYTHONPATH=$(PYPATH) $(PY) -m pytest -q -m "not slow"

lint:  ## ruff, isort and black, checking only; reports the ty count (STRICT=1 blocks)
	$(PY) -m ruff check src tests
	$(PY) -m isort --check-only -q src tests
	$(PY) -m black --check -q src tests
	@ty_out=$$($(PY) -m ty check src/ $(if $(BABREGEN_SRC),--extra-search-path $(abspath $(BABREGEN_SRC))) 2>&1 || true); \
	ty_n=$$(printf '%s\n' "$$ty_out" | sed -n 's/^Found \([0-9][0-9]*\) diagnostic.*/\1/p' | tail -1); \
	ty_n=$${ty_n:-0}; \
	echo "  ty   : $$ty_n findings  (detail: $(PY) -m ty check src/)"; \
	if [ -n "$(STRICT)" ] && [ "$$ty_n" -gt 0 ]; then echo "  FAILED: STRICT=1 and ty reports findings."; exit 1; fi; true

format:  ## Apply isort and black
	$(PY) -m isort -q src tests
	$(PY) -m black -q src tests

guard:  ## Fail if [project].dependencies names anything but babregen
	@echo "==> Checking the runtime dependencies"
	@python3 -c "import re, sys, tomllib; d = tomllib.load(open('pyproject.toml', 'rb'))['project'].get('dependencies', []); print('  dependencies:', d); sys.exit(0 if len(d) == 1 and re.match(r'babregen[<>=!~ ]', d[0]) else 1)" || { \
		echo ""; \
		echo "  FAILED: the one runtime dependency is babregen; everything else is the standard library."; \
		exit 1; }

records:  ## Let babregen check the records of this package (regen/)
	PYTHONPATH=$(PYPATH) $(PY) -m babregen --root . check --strict

corpus:  ## Rebuild src/babregen_slm/data/corpus.json from the docs of both packages (BABREGEN_SRC is required)
	@test -n "$(BABREGEN_SRC)" || { echo "FAILED: name the checkout of babregen: make corpus BABREGEN_SRC=../babregen/src"; exit 1; }
	PYTHONPATH=$(PYPATH) $(PY) -m babregen_slm.corpus_build --babregen-src $(abspath $(BABREGEN_SRC))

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

verify: guard syntax-check lint records test doc doc-check  ## Run full local verification (dependency, syntax, lint, tests, Quarto docs & links)
	@echo "==> verify: all checks passed"

verify-log:  ## verify with its output in verify.log; exits with the exit code of verify
	@$(MAKE) --no-print-directory verify > verify.log 2>&1; rc=$$?; \
	echo "VERIFY_EXIT=$$rc" >> verify.log; \
	grep -E '^(FAILED|ERROR)|AssertionError|Error [0-9]+$$' verify.log | tail -n 20; \
	tail -n 1 verify.log; exit $$rc

build: guard  ## Build sdist and wheel into dist/ via uv build
	rm -rf dist
	uv build

# The upload of a release (docs/releasing.qmd, step 4). It comes after the commit, the tag
# and `make build`, and it refuses what would put something else on PyPI than the tag holds:
# files of another version in dist/, a version without its tag, a source tree that differs
# from the tag, and a version that PyPI already has. A version cannot be uploaded twice.
publish:  ## Upload dist/ to PyPI with twine (token from ~/.pypirc; DRY_RUN=1 checks and uploads nothing)
	@test -n "$$TWINE_PASSWORD" || \
	grep -qE '^\[$(TWINE_REPOSITORY)\]' $(HOME)/.pypirc 2>/dev/null || { \
		echo "FAILED: no [$(TWINE_REPOSITORY)] section in ~/.pypirc, and TWINE_PASSWORD is unset."; \
		echo "  Without one, twine stops and asks for a token by hand."; \
		echo "  Fix: make a token for this project at"; \
		echo "       https://pypi.org/manage/project/$(PKG)/settings/"; \
		echo "  then add to ~/.pypirc (chmod 600):"; \
		echo ""; \
		echo "      [$(TWINE_REPOSITORY)]"; \
		echo "      repository = https://upload.pypi.org/legacy/"; \
		echo "      username = __token__"; \
		echo "      password = pypi-<the token>"; \
		echo ""; \
		echo "  and add '$(TWINE_REPOSITORY)' to index-servers under [distutils]."; \
		exit 1; }
	@set -eo pipefail; \
	ver=$$(grep -m1 '^version = ' pyproject.toml | cut -d'"' -f2); \
	ls dist/*.whl >/dev/null 2>&1 && ls dist/*.tar.gz >/dev/null 2>&1 || { \
		echo "FAILED: dist/ does not hold a wheel and a source distribution."; \
		echo "  Fix: make build"; exit 1; }; \
	stale=$$(ls dist/ | grep -vF -- "-$$ver" || true); \
	if [ -n "$$stale" ]; then \
		echo "FAILED: dist/ holds files that are not version $$ver:"; \
		printf '%s\n' "$$stale" | sed 's/^/      /'; \
		echo "  Fix: make build    # removes dist/ and builds again"; \
		exit 1; \
	fi; \
	git rev-parse -q --verify "refs/tags/v$$ver" >/dev/null || { \
		echo "FAILED: there is no tag v$$ver. The upload comes after the commit and the tag."; \
		echo "  Fix: git tag -a v$$ver -m '$(PKG) $$ver', then push the commit and the tag"; \
		exit 1; }; \
	git diff --quiet "v$$ver" -- src pyproject.toml || { \
		echo "FAILED: src/ or pyproject.toml differ from the tag v$$ver:"; \
		git --no-pager diff --stat "v$$ver" -- src pyproject.toml | sed 's/^/      /'; \
		echo "  What is uploaded as $$ver must be what the tag holds."; \
		echo "  Fix: set a new version for the change, or build from a checkout of v$$ver"; \
		exit 1; }; \
	if curl -fsS -o /dev/null "https://pypi.org/pypi/$(PKG)/$$ver/json" 2>/dev/null; then \
		echo "FAILED: $(PKG) $$ver is already on PyPI. A version cannot be uploaded twice."; \
		echo "  Fix: set a new version in pyproject.toml and src/babregen_slm/__init__.py"; \
		exit 1; \
	fi
	uvx twine check dist/*
	@if [ -n "$(DRY_RUN)" ]; then \
		echo "DRY_RUN: uvx twine upload dist/*    # repository $(TWINE_REPOSITORY), nothing is uploaded"; \
	else \
		echo "uvx twine upload dist/*"; \
		uvx twine upload dist/*; \
		echo ""; \
		echo "==> Next: make doc-publish    # the site names the new version"; \
	fi

clean:  ## Remove local Quarto, build, and cache outputs
	rm -rf $(SITE) .quarto _variables.yml _inv dist build
