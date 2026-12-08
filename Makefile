# hermes-claude-code-sessions: a pinned Hermes to test against, and the test suite.
#
#   make dev-env    Hermes at the pinned commit in .dev/ with its own venv, plus dev-link
#   make test       unit and contract tests (pytest; tests/unit, tests/contract)
#   make test-live  tests that start real Claude Code sessions (HCCS_LIVE=1; tests/live)
#   make dev-link   symlink the package into the throwaway home .dev/home
#   make doctor     hermes plugins doctor on the package
#
# Every target that runs Hermes sets HERMES_HOME to .dev/home: a Hermes call without HERMES_HOME
# creates ~/.hermes. The package is enabled through that home's config.yaml, never with
# `hermes plugins enable` (it re-resolves Hermes' whole environment into the home's cache).

# Hermes Agent v0.23.6, the version of the maintainer's Windows Desktop.
HERMES_REF  := a6d60eda2aa6d0bf59189a79647ca8e35600a141
HERMES_REPO ?= https://github.com/NousResearch/hermes-agent.git
# Hermes at the pin supports only 3.14 (its pyproject.toml, .python-version): requires-python
# >=3.11 only lets old installs update, its core deps are marked python_version >= '3.14'.
PY_VERSION  := 3.14

PKG      := claude_code_sessions
DEV      := $(CURDIR)/.dev
VENV     := $(DEV)/venv
PYTHON   := $(VENV)/bin/python
HERMES   := $(DEV)/hermes-agent
DEV_HOME := $(DEV)/home
TARGET   := $(DEV_HOME)/plugins/$(PKG)

# A config.yaml that enables the package and carries the pinned Hermes' config version (no
# migration notice).
WRITE_CONFIG = printf 'plugins:\n  enabled: ["$(PKG)"]\n_config_version: %s\n' \
  "$$(cd "$(HERMES)" && "$(PYTHON)" -c 'from hermes_cli.config_defaults import DEFAULT_CONFIG; print(DEFAULT_CONFIG["_config_version"])')"

.PHONY: dev-env test test-live dev-link doctor

# The lock pins browser-harness 0.1.13, which pins pillow==12.3.0 against Hermes' own Pillow 13
# override in [tool.uv]; a plain requirements install cannot honour the override, so
# browser-harness is left out. Hermes itself goes in editable, without re-resolving.
dev-env:
	mkdir -p "$(DEV)"
	test -d "$(HERMES)" || git clone --quiet "$(HERMES_REPO)" "$(HERMES)"
	git -C "$(HERMES)" checkout --quiet "$(HERMES_REF)"
# A commit graph keeps Hermes' version lookup (git, 3 s timeout) fast.
	git -C "$(HERMES)" commit-graph write --reachable --no-progress
	test -d "$(VENV)" || uv venv "$(VENV)" --python $(PY_VERSION) --quiet
	cd "$(HERMES)" && uv export --frozen --extra mcp --no-hashes --no-emit-project --quiet -o "$(DEV)/hermes-req.txt"
	grep -v '^browser-harness==' "$(DEV)/hermes-req.txt" > "$(DEV)/hermes-req-nobh.txt"
	VIRTUAL_ENV="$(VENV)" uv pip install --quiet -r "$(DEV)/hermes-req-nobh.txt"
	VIRTUAL_ENV="$(VENV)" uv pip install --quiet --no-deps -e "$(HERMES)"
	VIRTUAL_ENV="$(VENV)" uv pip install --quiet pytest
	$(MAKE) dev-link
	@echo "hermes: HERMES_HOME=$(DEV_HOME) $(VENV)/bin/hermes"

# Paths come from testpaths in pytest.ini (explicit missing paths would give exit 4). Exit 5
# (no tests collected) is passed through unchanged: hiding it would make an
# empty suite look green.
test:
	HERMES_HOME="$(DEV_HOME)" "$(PYTHON)" -m pytest -q

test-live:
	HERMES_HOME="$(DEV_HOME)" HCCS_LIVE=1 "$(PYTHON)" -m pytest -q tests/live

$(DEV_HOME)/config.yaml:
	mkdir -p "$(DEV_HOME)"
	$(WRITE_CONFIG) > "$@"

dev-link: $(DEV_HOME)/config.yaml
	rm -rf "$(TARGET)"
	mkdir -p "$(dir $(TARGET))"
	ln -s "$(CURDIR)/$(PKG)" "$(TARGET)"
	@echo "linked: $(TARGET) -> $(CURDIR)/$(PKG)"

doctor: $(DEV_HOME)/config.yaml
	HERMES_HOME="$(DEV_HOME)" "$(VENV)/bin/hermes" plugins doctor "$(CURDIR)/$(PKG)" --ci
