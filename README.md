# hermes-claude-code-sessions

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that lets Hermes work with
Claude Code sessions: start them, talk to them, see how they stand, stop and remove them, on
the machine Hermes runs on or on any other machine it reaches over ssh.

It adds three tools and a skill that tells Hermes how to use them:

- `claude_hosts`: the machines and the project folders on them ("entries"), found by a scan
  for folders with a `CLAUDE.md` and kept in `<HERMES_HOME>/claude-code-sessions.yaml`.
- `claude_sessions`: list, start (`claude --bg`), send a message to, read the result of, stop
  and remove sessions.
- `claude_inbox`: what came back while nobody asked: late replies, finished or stuck sessions,
  and permission requests.

A background watcher follows the sessions Hermes started. A small hook on each host passes
their permission requests to Hermes, which allows or denies them against the session's task;
only requests it is in doubt about go to you, and you answer them through `claude_inbox`.

## Requirements

- Hermes Agent 0.23.6 or later (`requires_hermes` in `plugin.yaml`), with the Python it ships;
  the plugin needs nothing Hermes does not bring (the standard library and `ruamel.yaml`).
- On each host: Claude Code with `claude --bg` and `claude agents` (tried with 2.1.339 on
  Linux) and bash. The plugin puts a small permission hook script there; nothing else is installed.
- ssh from the Hermes machine to each host without a password prompt (keys or agent from your
  normal ssh configuration; the plugin runs ssh with `BatchMode=yes` and stores no credentials).

## Install

The plugin lives in the subfolder `claude_code_sessions` of this repository, so name it in
the install command:

```
hermes plugins install Getty/hermes-claude-code-sessions/claude_code_sessions
```

Hermes scans every plugin before installing it. Hermes 0.23.6 rates this plugin safe; it
notes the ssh calls through `subprocess` at medium. Should another Hermes version rate it
CAUTION, Hermes shows the findings and asks `Install anyway? Only continue if you trust the
source. [y/N]`: answer `y` after reading them, or pass `--force` where no terminal can ask.
A DANGEROUS verdict is always blocked.

Hermes then asks `Enable 'claude_code_sessions' now? [y/N]` (or pass `--enable`). Enabling
later: `hermes plugins enable claude_code_sessions`, which adds the plugin to `plugins.enabled`
in the profile's `config.yaml`.

## Settings

`ssh_command`: the ssh program and its fixed arguments as a list, default `["ssh"]` (for
example Windows' own OpenSSH); edit it with `hermes plugins config claude_code_sessions`.

## Status

Developed and tested on Linux against Hermes v0.23.6. The target is Hermes Desktop on
Windows, where the plugin has **not yet been exercised**.

## More

The documents in `docs/` are in German:

- `docs/architecture.md`: the design.
- `docs/hermes-interfaces.md`: the Hermes interfaces the plugin uses, checked against the pinned
  revision.
- `docs/acceptance.md`: the acceptance run on Linux.

`Changes` holds the revision history.
