---
name: hccs-core
description: Use when working in hermes-claude-code-sessions — the Hermes Agent plugin that brings Claude Code's cross-session work (start, list, address, stop sessions) into Hermes; its purpose, commands, traps and release path.
---

# hermes-claude-code-sessions: what the code does not tell you

## Purpose

A Hermes Agent plugin: what the Claude Code skill `claude-cross-session` does for a Claude
session, made available inside Hermes. Which parts, through which Hermes extension points,
is open until the design card (k1) is decided; the design lands in `docs/`. Source of the
behaviour to carry over: skill `claude-cross-session`; Hermes side: skill
`hermes-plugin-engineering`.

## State

- New project, no code and no tests yet. The language is Hermes' own (Python); no runtime of
  our own beside it.
- Planned: the plugin package (`plugin.yaml`, Python entry point, a Hermes skill shipped to
  users), pytest tests, a pinned Hermes revision in `.dev/` for contract tests.

## Commands

- `.venv/bin/python -m pytest` is the check until a `Makefile` exists; then `make test`.
  Exit 5 means "no tests collected", not a failure of the code.

## Traps

- Development runs on Linux; the target is Hermes Desktop on Windows. Testing on Windows is
  organised outside this repository; a green run here says "not exercised on Windows".
- Hermes interfaces move: check every SDK, hook and gateway call against the pinned Hermes
  revision before building on it, and name that revision in the report.
- Never install into, or test against, the maintainer's own Hermes home; use a throwaway
  home under `.dev/` with `plugins.enabled` in its `config.yaml` (`hermes plugins enable`
  pulls ~500 MB into the home's cache).
- The repository is public on GitHub: no host names, keys or personal paths in code, tests
  or cards.

## Commits and release

`hccs-release-manager` writes every commit and `Changes`; workers leave a commit-ready
tree. Push, tag and release only on the maintainer's word.
