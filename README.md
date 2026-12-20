# hermes-claude-code-sessions

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that lets Hermes work with
Claude Code sessions: start them, talk to them, see how they stand, stop and remove them, on
the machine Hermes runs on or on any other machine it reaches over ssh.

It adds three tools and a skill that tells Hermes how to use them:

- `claude_hosts`: the machines and the project folders on them ("entries"), found by a scan
  for folders with a `CLAUDE.md` and kept in `<HERMES_HOME>/claude-code-sessions.yaml`. A scan
  suggests at most 25 folders, alphabetically; `project` (part of a folder name) narrows them.
- `claude_sessions`: list, start (`claude --bg`; a `model` you name applies to that start only),
  send a message to, read the result of, stop and remove sessions; follow a running session Hermes
  did not start, when you ask for it, and let it go again (`follow`, `unfollow`). The list says per
  session whether Hermes started it, follows it or neither (`tracking`).
- `claude_inbox`: what came back while nobody asked: late replies, finished sessions (a failed
  one with its last reply, say an unknown model), stuck sessions and permission requests.

A background watcher follows the sessions Hermes started. A small hook on each host passes
their permission requests to Hermes, which allows or denies them against the session's task;
only requests it is in doubt about go to you, and you answer them through `claude_inbox`. A plan a
session asks to have approved (`ExitPlanMode`) always goes to you, whole: approving it is yours.
A request belongs to the Hermes that started its session: a second Hermes on the same host
(another profile or machine, say Hermes Desktop beside a Linux Hermes) leaves it alone, and its
`claude_inbox` `answer` rejects it. If the starting Hermes is closed or has lost its state, nobody
answers: the hook gives up after 600 s at most, and the session waits at its own permission prompt
(`claude attach` on that host).

A followed session (one Hermes did not start) is watched the same way for its finish, a question it
asks in plain text and a hang, reported to the conversation you asked in. Its permission requests stay
with whoever started it: Hermes never judges or answers them, and a session that waits at a prompt
is reported once with `claude attach <id>`. Stopping it needs your yes, as for any session Hermes
did not start; `unfollow` only ends the reports.

## Confirmation

Taking up a host, saving entries, removing a session, stopping one Hermes did not start, and
starting one in `bypassPermissions`, in a folder Claude Code does not trust yet or with project MCP
servers waiting need your yes, and the yes is Hermes' own approval dialog, not the model's word.
Hermes first calls the tool without `confirm` and shows you what would happen; when it calls again
with `confirm: true` and the same arguments, Hermes puts that same description to you in its
approval dialog (CLI prompt, Desktop card, or `/approve` on a messaging channel), and the action
runs only if you approve it there. Deny, or no answer within `approvals.timeout`, and nothing
happens. A `confirm: true` without that preview first is blocked; each preview serves one approval,
and "always" in the dialog applies to that one call only (it leaves an unused entry in
`command_allowlist`).

The dialog does not appear when you have switched approvals off for Hermes as a whole: approvals
off (`approvals.mode: off`, also the Desktop switch), YOLO (`--yolo`, `HERMES_YOLO_MODE`), `/yolo`
in a session, `hermes -z`, or `approvals.single_query_mode`, `approvals.cron_mode` or
`approvals.unattended_mode` set to `approve`. Then these actions run on the model's
`confirm: true` after the preview: that is your global choice, and the plugin follows it.

## Requirements

- Hermes Agent 0.23.6 or later (`requires_hermes` in `plugin.yaml`), with the Python it ships;
  the plugin needs nothing Hermes does not bring (the standard library and `ruamel.yaml`).
- On each host: Claude Code with `claude --bg` and `claude agents` (tried with 2.1.339 on
  Linux and 2.1.340 on a Windows test machine). A Linux host also needs bash, and the ssh
  user's login shell must be bash, zsh or sh: `claude_hosts add` refuses a host where it is
  fish, tcsh or another shell that changes the command line; a Windows host
  needs the OpenSSH Server, Git for Windows (the plugin's scripts run in Git-Bash) and
  `claude.exe` from the native installer, see "Windows host" below. The plugin puts a small
  permission hook script there; nothing else is installed.
- ssh from the Hermes machine to each host without a password prompt (keys or agent from your
  normal ssh configuration; the plugin runs ssh with `BatchMode=yes` and stores no credentials).

## Install

The plugin lives in the subfolder `claude_code_sessions` of this repository, so name it in
the install command:

```
hermes plugins install Getty/hermes-claude-code-sessions/claude_code_sessions
```

Hermes installs it under the name from its manifest, `claude-code-sessions`: into
`plugins/claude-code-sessions` in the profile's Hermes home, the folder name above notwithstanding.

Hermes scans every plugin before installing it. Hermes 1.0.7 rates this plugin safe. At
medium, which leaves the verdict as it is, it notes the ssh calls through `subprocess`, an
escape-sequence pattern (`hex_encoded_string`) and, in the Windows-host guide, the key files
it names (`ssh_backdoor`), the `ssh-keygen` step (`ssh_keygen`) and the mention of an npm
install (`unpinned_npm_install`). Should another Hermes version rate it CAUTION, Hermes
shows the findings and asks `Install anyway? Only continue if you trust the source. [y/N]`:
answer `y` after reading them, or pass `--force` where no terminal can ask.
A DANGEROUS verdict is always blocked.

Hermes then asks `Enable 'claude-code-sessions' now? [y/N]` (or pass `--enable`). Enabling
later: `hermes plugins enable claude-code-sessions`, which adds the plugin to `plugins.enabled`
in the profile's `config.yaml`.

### Moving from the old name

Earlier builds of the plugin were called `claude_code_sessions` and installed into
`plugins/claude_code_sessions`. An install under that name is moved by hand: plugin folder,
`plugins.enabled`, `plugins.entries.claude_code_sessions` and the Desktop switch; the steps are
in `docs/windows-acceptance.md` section 6.5. The hosts file
`<HERMES_HOME>/claude-code-sessions.yaml` stays where it is. What the plugin keeps of its
sessions (its state) it copies over by itself on its first load under the new name, as long as
the new name has none yet; the old copy is left alone.

## Settings

`ssh_command`: the ssh program and its fixed arguments as a list, default `["ssh"]` (for
example Windows' own OpenSSH); edit it with `hermes plugins config claude-code-sessions`.

## Sessions page

Hermes Desktop and the Webapp get a page, **Claude Code Sessions** in the sidebar (route
`/claude-sessions`): every Claude Code session on every host of the profile, grouped by host, with
its name, folder, entry, state, what it waits for, its age, and whether Hermes started it, follows
it or neither. A host that does not answer is shown as unreachable with its error; the others are
not held up.

A click on a session opens its conversation: what the user and Claude wrote, and each tool call by
its name (never its input or output), read from the session's transcript on its host. The page
shows the last 200 entries and reads on while the session works: every 5 s, and at once when the
overview shows the session changed; only what was added crosses ssh. Everything is shown as plain
text, no Markdown, links or images. **Back to all sessions** closes it, and the reading stops.

In the open conversation you can work in the session. **Send** sends what you typed as your own
words (as `claude_sessions send` with basis `user_said`) and shows the reply; a reply that takes
longer than the wait shows up in the conversation later. If the message did not demonstrably go
out, the page says so and keeps your text for another try. **Stop session** asks first, in a dialog
that names the session's id, name and folder; only your yes there stops it, whoever started it.
For a session Hermes started, its open permission requests are shown with tool, input and reason:
**Allow…** asks first in a dialog that shows the tool and its input, **Deny** answers at once and
takes along what you typed in the request's field as the reason. A question of the session
(`AskUserQuestion`) has no Allow: type your answer and click **Answer**; it goes out as a deny
with your answer as the message, as Claude Code expects. A
session Hermes follows or did not start gets no such buttons: its requests stay with whoever
started it. Nothing is sent, stopped or answered without your click. Anyone who may use this
Hermes (locally, or through the Webapp with its sign-in) can do this.

When such a followed or foreign session waits (`blocked`), its conversation shows the command that
opens it in a terminal, `<ssh_command> -t <host> -- … claude attach <id>`, quoted for the shell of
the machine Hermes runs on (PowerShell on Windows), with **Copy**; paste it into the terminal that
Ctrl+` opens and answer there. The page itself opens no terminal.

Both halves are opt-in, as Hermes intends: the page appears once you switch the plugin on in
Desktop under **Capabilities → Plugins**, and it gets its data only while the plugin is in
`plugins.enabled` of the profile's `config.yaml` (the same switch as the tools). The hosts are
asked only while the page is open: every 10 s while it is connected, and for a minute after its
last request; nothing runs when nobody looks. An edited `plugin.js` loads with
**⌘K → Reload desktop plugins**.

## Slash command

`/claude-sessions` gives the same overview as text in a chat: one block per host, each session on
one line with its id, name, state, age, whether Hermes started it (`own`), follows it (`followed`)
or neither (`foreign`), its folder and entry. `/claude-sessions <host>` shows only that host. It
works in the CLI, Desktop and the messaging gateway; Telegram lists it as `/claude_sessions`,
Slack reaches it only as `/hermes claude-sessions`. Whether Hermes Mobile offers it is not known.

## Windows host

A Windows machine can be a host too, also the one Hermes runs on (host `localhost`). You set it
up yourself, in an administrator PowerShell; Hermes runs no admin command:

1. OpenSSH Server: add the optional feature "OpenSSH Server", then `Start-Service sshd` and
   `Set-Service -Name sshd -StartupType Automatic`; the firewall rule `OpenSSH-Server-In-TCP`
   must be enabled.
2. Key login: without a key pair, run `ssh-keygen -t ed25519` on the Hermes machine (the
   Windows machine itself for `localhost`). The public key goes, for an account in the
   Administrators group, into `C:\ProgramData\ssh\administrators_authorized_keys` (once the
   key is in, a new file too, restricted to Administrators and SYSTEM with `icacls`), for any
   other account into
   `%USERPROFILE%\.ssh\authorized_keys`. A key with a passphrase needs ssh-agent holding it,
   since ssh runs with `BatchMode=yes`; on Windows that service is disabled by default
   (admin PowerShell: `Get-Service ssh-agent | Set-Service -StartupType Automatic`,
   `Start-Service ssh-agent`, then `ssh-add`). The key file may end without a final newline:
   put the key on a line of its own, never glued onto the last one. Accept the host key once
   with `ssh -o StrictHostKeyChecking=accept-new user@host exit`.
3. sshd's DefaultShell stays as it is. cmd.exe and Git-Bash: every step of the flow ran live,
   from Linux and from `localhost`. Windows PowerShell 5.1 is partly tested, from Linux: `add`,
   `scan`, `start`, `send`, `result`, `stop` and `remove` ran; the `.mcp.json` confirm,
   permission requests, long prompts and `localhost` were not yet run with it. PowerShell 7
   (pwsh) is untested.
4. Git for Windows, and Claude Code from the native installer (`claude.exe`), run once by hand
   to log in. `claude.exe` is required: an npm install (`claude.cmd`) cannot be started
   natively, and `add` refuses a host that has only that.
5. Ask Hermes to take the host up: `claude_hosts` `add` checks all of this and says what is
   missing.

Not supported on a Windows host: UNC folders as entries, `claude_with_*` wrappers, WSL. The
full guide, which Hermes walks you through, is
`claude_code_sessions/skills/claude-code-sessions/references/windows-host.md`.

## Status

Developed and tested on Linux against Hermes v1.0.7. Windows hosts were exercised on one
Windows test machine, over ssh from Linux and from the machine itself (`localhost`): cmd.exe
and Git-Bash as sshd's DefaultShell through `add`, `scan`, `start`, the `.mcp.json` confirm,
`send`, permission requests, `result`, `stop` and `remove`. Windows PowerShell 5.1 as
DefaultShell is partly tested, from Linux only; PowerShell 7 (pwsh) is untested. Hermes
Desktop on Windows itself, the target, has not been exercised yet.

## More

The documents in `docs/` are in German:

- `docs/architecture.md`: the design.
- `docs/hermes-interfaces.md`: the Hermes interfaces the plugin uses, checked against the pinned
  revision.
- `docs/acceptance.md`: the acceptance run on Linux.

`Changes` holds the revision history.
