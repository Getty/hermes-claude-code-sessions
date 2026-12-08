# hermes-claude-code-sessions

A Hermes Agent plugin that brings Claude Code's cross-session work — starting, listing,
addressing and stopping Claude Code sessions — into Hermes. Written in Hermes' own language
(Python), with no runtime of its own. The design (card k1) is in `docs/architecture.md`; the
plugin package is `claude_code_sessions/`.

## The agent team

Start Claude in this folder. The session you talk to hands the work to the right agent.

- `hccs-worker`: builds the plugin, its shipped Hermes skill and build files; also checks
  Hermes interfaces read-only against a Hermes revision.
- `hccs-test-writer`: writes tests, contract tests against the pinned Hermes and acceptance
  scenarios.
- `hccs-reviewer`: checks every finished card independently and runs the tests itself.
- `hccs-release-manager`: commits reviewed work, keeps `Changes`, marks cards done, checks a
  release.

`OWNERS` is the authoritative write-path map. Work is tracked with karr (`karr board`); rules
in `.claude/rules/hccs-rules.md`. `hccs-release-manager` commits reviewed work. Nothing is
pushed, released or posted without your word, unless the project rules allow it: the karr
board, which goes to `origin` with every change.
