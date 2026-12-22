# Permission requests and followed sessions

The plugin tells three kinds of sessions apart. The lists show the kind of each session (`tracking`); the
[Sessions page](sessions-page.md) says "Started by Hermes", "Followed by Hermes" and "Started elsewhere":

| | Started by | Reported to you | Permission requests |
|---|---|---|---|
| `own` | this Hermes | yes | Hermes decides, doubts go to you |
| `followed` | someone else; Hermes follows it at your request | yes | stay with whoever started it |
| `foreign` | someone else | no | stay with whoever started it |

## Sessions Hermes started

A background watcher follows them. It puts into the inbox (`claude_inbox`) what came back while nobody
asked: late replies, finished sessions (a failed one with its last reply, say an unknown model), stuck
sessions and permission requests.

A small hook on each host passes the sessions' permission requests to Hermes, which allows or denies them
against the session's task. Only requests it is in doubt about go to you; you answer them in the
conversation (Hermes passes your answer on through `claude_inbox`) or on the
[Sessions page](sessions-page.md). A plan a session asks to have approved (`ExitPlanMode`) always goes to
you: approving it is yours. A plan over 16 KB is shown cut and says so: Allow approves all of it, and
`claude attach <id>` on the session's host shows the whole plan.

A question a session asks comes to Hermes as plain text. Hermes answers it only where your own instructions
cover it, and otherwise asks you.

A model you name when you start a session applies to that start only.

## Several Hermes on one host

A request belongs to the Hermes that started its session. A second Hermes on the same host (another profile
or machine, say Hermes Desktop beside a Linux Hermes) leaves it alone, and its `claude_inbox` `answer`
rejects it.

If the starting Hermes is closed or has lost its state, nobody answers: the hook gives up after 600 s at
most, and the session waits at its own permission prompt. Open it there with `claude attach <id>` on that
host.

## Following a session you started yourself

Ask Hermes, for example "tell me when the session docs on myserver is done". Hermes then watches it for its
finish, a question it asks in plain text and a hang. The report appears in the conversation you asked in if
that is still open and you [allow it](install.md#let-sessions-wake-the-conversation); otherwise it waits in
the inbox. "Stop reporting on it" ends the reports (`unfollow`) and nothing else.

Its permission requests stay with whoever started it: Hermes never judges or answers them, and a session
that waits at a prompt is reported once with `claude attach <id>`. Stopping it needs
[your yes](confirmation.md), as for any session Hermes did not start.
