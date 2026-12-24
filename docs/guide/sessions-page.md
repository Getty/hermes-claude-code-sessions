# Sessions page and `/claude-sessions`

Hermes Desktop and the Webapp get a page, **Claude Code Sessions** in the sidebar (route
`/claude-sessions`), with every Claude Code session on every host of the profile. The setting
[`page_title`](install.md#the-pages-name) gives it another name.

## Switching it on

The page has two halves, and both are opt-in, as Hermes intends:

- The page appears once you switch the plugin on in Desktop under **Hermes Market → Plugins → Installed**
  (in the classic view: **Capabilities → Plugins**).
- It gets its data only while the plugin is in `plugins.enabled` of the profile's `config.yaml`, the same
  switch as for the tools ([Enabling](install.md#enabling)).

## The overview

Each host has its own section: its name, whether it answers, the number of its sessions, and one tile per
session. A tile shows what the session is doing, its age, name and folder (your home directory as `~`), and
whether Hermes started it, follows it or neither. A click on a tile opens the session.

| State | Meaning |
|---|---|
| Needs your approval | it waits at a permission prompt |
| Has a question | it asked something and waits for the answer |
| Waiting | it waits for something else, or does not say for what |
| Failed | it ended with an error |
| Working, Finished, Stopped | nothing to do for you |

The first four need you: they come first in their section, on a lighter tile, and **Needs you** at the top
shows only them. One exception: a session started elsewhere that is blocked and reports nothing more, mostly one
whose process is long gone, says **Waiting** but does not count and stands with the rest. **Working** shows
only the working ones, **All** everything.

A host that does not answer says so with the time since its last answer; **Details** shows the error. The
others are not held up.

While the page is open, the hosts are asked every 10 s, and for a minute after its last request. With only the
[column](#the-column-beside-the-chat) or its status bar item on screen, each host is asked every 60 s, and every
10 s for two minutes after something changed. With none of them, nothing is asked for display.

Apart from that, Hermes keeps asking a host while a session it started or follows there has not finished: every
60 s for the list of sessions, and every 5 s for permission requests if it started one of them, otherwise only
once after each list. While it waits for a late reply to a message it sent, it asks for the list every 5 s too.
When the list and the requests are due together, one call reads both.

The machine Hermes runs on (host `localhost` or `127.0.0.1`) is read without ssh: the list of sessions, their
requests and conversations. The plugin first checks, once an hour, that ssh to that host ends on this machine,
as your user and with the same Claude Code. If it cannot tell, it uses ssh as for any other host, and tries again
after 5 minutes. Hermes' `agent.log` says which of the two applies ("is read without ssh", "is read over ssh").
Everything that changes something goes over ssh.

## Reading a session

An open session shows its conversation, read from its transcript on its host. It starts at the end, with the
last 10 messages. **Show older messages** brings 20 more at a time, up to the last 100, and leaves you where
you were reading. What lies further back is only in Claude Code itself. Very long tool runs or texts can reach
that limit earlier.

It shows:

- on the right what you wrote, slash commands and shell input with their output, and messages from other
  sessions; on the left what Claude wrote
- tool calls in a row as one line, such as "6 steps", with the number of failed ones. A click lists the
  calls, a click on a call shows its input and its result. Such a run counts as one message.
- short notices, such as an interruption or a compacted conversation

Claude's thinking, system reminders and other internal lines are hidden. Very long texts are cut, with a
note on how much is missing. Everything is shown as plain text: no Markdown, links or images.

The page reads on while the session works: every 5 s, and at once when the overview shows the session
changed. Only what was added crosses ssh, or the last messages again if very much has piled up. The view stays at the
end unless you scrolled up, and keeps the newest 300 entries. **All sessions** closes the conversation, and
the reading stops.

A session that waits before its first message, for example for a folder to be trusted, has nothing to read
yet: the page says **No messages yet** and what it waits for. If the conversation cannot be read, the page says
so, with the error under **Details** and a **Retry** button. Messages already shown stay.

## Working in a session

The page sends, stops and answers nothing without your click.

- **Send** sends what you typed as your own words and shows the reply. A reply that takes longer than the
  wait shows up in the conversation later. If the message did not demonstrably go out, the page says so and
  keeps your text for another try. If it is not clear whether the message arrived, the page says that too: check
  the conversation before you send it again.
- **Stop session** asks first, in a dialog that names the session's id, name and folder. Only your yes there
  stops it, whoever started it. Stopping also drops the session's open permission requests.
- **Allow…** and **Deny** appear above the message box with the open permission requests of a session Hermes
  started, each with the reason and the command, or the tool and its input. **Allow…** asks first in a
  dialog that shows the command or input again. An input over 4096 characters is kept only up to there: box and
  dialog then say that it is cut and that Allow approves all of it. A plan over 16 KB is cut too, and says so. **Deny** answers at once and takes along what you typed beside it as the reason.
- **A question** has no button. A session Hermes started asks in plain text and shows **Has a question**:
  type your answer into the message box and click **Send**. Hermes may answer it first where your own
  instructions already cover it.

If a request no longer waits when your answer arrives, the page says so and reads the list again.

A session Hermes follows or did not start gets no buttons for its requests: they stay with whoever started
it.

When such a session waits, the page shows, above the message box, the command that opens it in a terminal,
`<ssh_command> -t <host> -- … claude attach <id>`, quoted for the shell of the machine Hermes runs on
(PowerShell on Windows), with **Copy**. Paste it into the terminal that Ctrl+` opens and answer there. The
page itself opens no terminal.

## The column beside the chat

The plugin also puts a column, **Claude Code**, to the right of the chat. It shows the sessions that wait for your
approval or an answer, then the working ones. A click on a session opens it on the page. Open permission
requests of a session Hermes started have the same **Allow…** and **Deny** as there.

The X hides the column, and it stays hidden. The status bar item, which also shows how many sessions wait, brings
it back, and so does **Show the Claude Code column** in the command palette (**⌘K**).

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
