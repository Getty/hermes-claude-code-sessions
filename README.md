# hermes-claude-code-sessions

A plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent) that lets you run your
[Claude Code](https://code.claude.com/docs) sessions through Hermes.

You tell Hermes "start a session in the web shop project and fix the login test". Hermes starts Claude
Code in the background, on any machine it reaches over ssh, passes your messages on, answers routine
permission requests, and keeps track of which session is finished or needs you.

**Contents:** [Requirements](#requirements) · [Install](#install) · [First steps](#first-steps) ·
[What you get](#what-you-get) · [Status](#status) · [Guides](#guides)

## Requirements

- **Hermes Agent 0.23.6 or later.** The plugin needs no further Python packages.
- **ssh without a password prompt** (key or agent) from the Hermes machine to every machine Claude Code
  runs on. That includes the machine Hermes itself runs on: it is taken up as the host `localhost`.
- **On each of these hosts, Claude Code**, installed and logged in, with `claude --bg` and
  `claude agents` (tried with 2.1.339 on Linux and 2.1.340 on Windows).
  - Linux: bash, and bash, zsh or sh as the login shell.
  - Windows: see [Windows host](#windows-host) below.

Try the login first; it must work without asking anything:

```
ssh myserver exit
```

`myserver` is a name from your ssh configuration. A different user name or port belongs there too, since
the plugin takes a plain name, not `user@host`.

### Windows host

A Windows machine can be a host too. It needs the OpenSSH Server with a key login, Git for Windows, and
Claude Code from the native installer. You set these up once yourself:
[step-by-step guide](docs/guide/windows-host.md).

## Install

1. Install the plugin. It lives in a subfolder of this repository, so the command names it:

   ```
   hermes plugins install Getty/hermes-claude-code-sessions/claude_code_sessions
   ```

   Hermes warns of a `custom (unreviewed) source`, because the plugin is not in its catalog, and scans
   the code before installing it.

2. Answer `y` to `Enable 'claude-code-sessions' now? [y/N]`. Hermes then offers to edit the plugin's one
   setting; `n` keeps the default. To enable it later: `hermes plugins enable claude-code-sessions`.

3. Restart Hermes if it is running. `hermes plugins list --user --plain` shows the plugin as `enabled`.

Details (what the scan finds, enabling by hand, settings): [Installation and settings](docs/guide/install.md).

**Installed under the old name `claude_code_sessions`?** Move that install by hand; the steps are in
section 6.5 of [docs/windows-acceptance.md](docs/windows-acceptance.md) (German, PowerShell).

## First steps

Talk to Hermes in your own words; these sentences are examples.

1. **Take up a host.**

   > Take up the host myserver for Claude Code sessions.

   Hermes says what it is going to do and then asks for your yes in **its own approval dialog**: a prompt
   in the terminal, a card in Desktop, `/approve` in a messaging channel. A yes in the chat is not enough.
   The plugin then checks the host, puts a small permission hook script there and suggests projects:
   folders below `~/dev` that contain a `CLAUDE.md`. Projects elsewhere: name the folder, or
   [change the search folders](docs/guide/install.md#hosts-and-entries).

2. **Save a project** (optional), so you can call it by name. This asks in the dialog too.

   > Save ~/dev/webshop on myserver as webshop.

3. **Start a session.**

   > Start a Claude Code session in webshop: find out why the login test fails and fix it.

   For a folder you have not saved, name it: "in ~/projects/blog on myserver". The dialog appears here
   only when there is something to decide, such as a folder Claude Code does not trust yet.

4. **Ask how it stands.**

   > How is the session in webshop doing?

   Hermes says how long ago the session last wrote something, what it is doing and how many errors it has had.
   You can also ask for reports: "tell me every 30 minutes how it stands" (they end after 12 hours).

5. **Look something up in its conversation.**

   > Which test was red in the webshop session, and did it push?

   Hermes searches the conversation instead of reading all of it: the last 8 MB, without the steps of
   subagents, and it says when something was not searched. Tool input and output are shown as they are,
   including any secret in them; Claude's thinking is never shown.

6. **Send it a message.**

   > Tell the session in webshop to leave the database schema alone.

7. **See what came in, and finish.**

   > Is there anything new from my Claude Code sessions?

   > Stop the session in webshop.

Finished sessions, late replies, open questions and sessions that have gone quiet and may hang wait in an inbox
until you ask. Hermes can also
[bring them up by itself](docs/guide/install.md#let-sessions-wake-the-conversation).

## What you get

| | |
|---|---|
| `claude_hosts` | Tool: the machines and the projects on them |
| `claude_sessions` | Tool: list, start, message, read, stop, remove and follow sessions, and say how they stand |
| `claude_inbox` | Tool: what came back meanwhile, and permission requests waiting for you |
| **Claude Code Sessions** | Page in Hermes Desktop and the Webapp: all sessions on all hosts; open one, read along, write to it, stop it. Switch it on once under **Hermes Market → Plugins → Installed**, in the classic view **Capabilities → Plugins** ([more](docs/guide/sessions-page.md)) |
| **Claude Code** column | Beside the chat in Hermes Desktop and the Webapp: the sessions that wait for you, with **Allow…** and **Deny** for those Hermes started, and the working ones. The number of waiting sessions is in the status bar; a click there brings the column back after you hid it |
| `/claude-sessions` | Slash command: the same overview as text in a chat |

You do not call the tools yourself; a skill that comes with the plugin tells Hermes how to use them.

Who decides what:

- **You**, in Hermes' approval dialog: taking up a host, saving projects, removing a session, stopping
  one Hermes did not start, and risky starts. If you have switched approvals off in Hermes, these run
  without the dialog. More: [Confirmation](docs/guide/confirmation.md).
- **Hermes**, for permission requests of sessions it started: it allows or denies them against the task
  you gave and passes doubtful ones on to you. More: [Permission requests](docs/guide/permissions.md).

## Status

Early: 0.1.0 is the first release. The install command takes the current `main`, which can be ahead of it.

- **Linux:** developed and tested here, against Hermes v1.0.7.
- **Hermes Desktop on Windows:** the Sessions page has run on the maintainer's Hermes Desktop there, in an
  earlier layout. The current layout ran in Hermes Desktop v1.0.7 on a Windows 11 test machine (2026-12-23), with
  made-up sessions. The full acceptance run, with a real model and real hosts, is still to be done. The automated tests pass on Windows 11 with Hermes v1.0.7, without the Desktop (2026-12-23); tests that
  only hold on Linux and macOS are skipped there, each with a reason. Known problem: console windows can flash
  up when the plugin starts ssh, most often while a session is working. The
  plugin now starts ssh less often: it asks for the list of sessions and for permission requests in one call
  where both are due, and it reads this machine (host `localhost`) without ssh once it has checked that ssh leads
  to the same place. Starting, messaging and stopping sessions, answering their requests, that check and every
  other host still use ssh. Measured on Windows 11 with one working session and the page open: reading
  `localhost` started no ssh in 60 seconds. A stand-in took the place of the ssh login there, so the check over
  a real ssh server has not been measured. In the Desktop on that machine no console window was seen while the
  page was open, but every ssh login failed there: successful logins, starting and messaging were not watched.
- **Windows as a host:** run on one test machine, from Linux and from itself, with cmd.exe and Git-Bash as
  the ssh shell. Windows PowerShell 5.1 is partly tested, from Linux only. PowerShell 7 (pwsh) is untested.
- **macOS:** no test is recorded.

## Guides

In English, in [docs/guide/](docs/guide/):

- [Installation and settings](docs/guide/install.md)
- [Windows host](docs/guide/windows-host.md)
- [Sessions page and `/claude-sessions`](docs/guide/sessions-page.md)
- [Confirmation](docs/guide/confirmation.md)
- [Permission requests and followed sessions](docs/guide/permissions.md)

In German, for developers, in [docs/](docs/):

- [architecture.md](docs/architecture.md): the design
- [hermes-interfaces.md](docs/hermes-interfaces.md): the Hermes interfaces the plugin uses, checked
  against the pinned revision
- [acceptance.md](docs/acceptance.md): acceptance runs on Linux and with Windows as a host
- [windows-acceptance.md](docs/windows-acceptance.md): handbook for the acceptance on Hermes Desktop on
  Windows

[Changes](Changes) holds the revision history.

## License

[Artistic License 2.0](LICENSE)
