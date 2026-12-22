# Sessions page and `/claude-sessions`

Hermes Desktop and the Webapp get a page, **Claude Code Sessions** in the sidebar (route
`/claude-sessions`), with every Claude Code session on every host of the profile.

## Switching it on

The page has two halves, and both are opt-in, as Hermes intends:

- The page appears once you switch the plugin on in Desktop under **Capabilities → Plugins**.
- It gets its data only while the plugin is in `plugins.enabled` of the profile's `config.yaml`, the same
  switch as for the tools ([Enabling](install.md#enabling)).

## The overview

Each host is one block of two columns:

- **Left** the host: a status dot, its name and the number of its sessions. From two sessions on, the name
  stands upright beside them.
- **Right** one row per session: its name, folder, entry, state, what it waits for, its age, and whether
  Hermes started it (`own`), follows it (`followed`) or neither (`foreign`).

A host that does not answer is shown as unreachable with its error and the time since its last answer; the
others are not held up.

The hosts are asked only while the page is open: every 10 s while it is connected, and for a minute after
its last request. Nothing runs when nobody looks.

## Reading a session

A click on a session opens its conversation, read from the session's transcript on its host. It starts at
the end, with the last 100 messages; if there are older ones, the page says that it left them out. They
cannot be loaded there.

It shows:

- what the user and Claude wrote, messages from other sessions, slash commands and shell input
- each tool call as one collapsed row with its name and a short summary; a click shows its input and its
  result, and a failed call is marked `error`
- short notices, such as an interruption or a compacted conversation

Claude's thinking, system reminders and other internal lines are hidden. Very long texts are cut, with a
note on how much is missing. Everything is shown as plain text: no Markdown, links or images.

The page reads on while the session works: every 5 s, and at once when the overview shows the session
changed. Only what was added crosses ssh, or the last 100 messages again if much more has piled up. The view
stays at the end unless you scrolled up. It keeps the newest 300 entries and says when it drops older ones.
**Back to all sessions** closes the conversation, and the reading stops.

## Working in a session

Nothing is sent, stopped or answered without your click.

- **Send** sends what you typed as your own words and shows the reply. A reply that takes longer than the
  wait shows up in the conversation later. If the message did not demonstrably go out, the page says so and
  keeps your text for another try.
- **Stop session** asks first, in a dialog that names the session's id, name and folder. Only your yes there
  stops it, whoever started it.
- **Allow…** and **Deny** appear with the open permission requests of a session Hermes started, each with
  tool, input and reason. **Allow…** asks first in a dialog that shows the tool and its input. **Deny**
  answers at once and takes along what you typed in the request's field as the reason.
- **Answer** appears instead when the session asks a question (`AskUserQuestion`): type your answer and
  click it. It goes out as a deny with your answer as the message, as Claude Code expects.

A session Hermes follows or did not start gets no buttons for its requests: they stay with whoever started
it.

When such a session waits (`blocked`), its conversation shows the command that opens it in a terminal,
`<ssh_command> -t <host> -- … claude attach <id>`, quoted for the shell of the machine Hermes runs on
(PowerShell on Windows), with **Copy**. Paste it into the terminal that Ctrl+` opens and answer there. The
page itself opens no terminal.

## Who can use it

Anyone who may use this Hermes, locally or through the Webapp with its sign-in, can read, message and stop
the sessions of the profile's hosts on this page, and answer the permission requests of those Hermes started.

## `/claude-sessions` in a chat

The slash command gives the same overview as text: one block per host, each session on one line with its id,
name, state, age, `own`, `followed` or `foreign`, its folder and entry. `/claude-sessions <host>` shows only
that host.

It works in the CLI, Desktop and the messaging gateway. Telegram lists it as `/claude_sessions`; Slack
reaches it only as `/hermes claude-sessions`. Whether Hermes Mobile offers it is not known.

## For developers

An edited `plugin.js` loads with **⌘K → Reload desktop plugins**.
