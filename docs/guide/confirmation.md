# Confirmation: what needs your yes

Some actions run only after you approved them in Hermes' own approval dialog. The model's word that you
agreed is not enough, and neither is a yes in the chat.

These actions ask:

- taking up a host
- saving entries
- removing a session (this also deletes its worktree when that is safe)
- stopping a session Hermes did not start
- starting a session in `bypassPermissions`, in a folder Claude Code does not trust yet, or with project
  MCP servers waiting for approval (a `.mcp.json` in a parent folder counts too)

Everything else runs without the dialog: listing, starting in a trusted folder, sending, reading results,
following, and stopping a session Hermes started.

## How it works

1. Hermes calls the tool without `confirm` and shows you what would happen; for a start that
   includes the command and, if one is set, the model, and for a link also the real folder the session
   runs in. Nothing runs yet.
2. Hermes calls it again with `confirm: true` and the same arguments. Now Hermes puts that same description
   to you in its approval dialog: a prompt in the CLI, a card in Desktop, `/approve` in a messaging channel.
3. The action runs only if you approve it there. If you deny it, or do not answer within
   `approvals.timeout`, nothing happens. If the folder of a start is a link that points to another folder by
   then, nothing starts and Hermes asks again.

A `confirm: true` without that preview first is blocked, and each preview serves one approval. "Always" in
the dialog applies to that one call only; it leaves an unused entry in `command_allowlist`.

## When the dialog does not appear

The dialog does not appear when you have switched approvals off for Hermes as a whole:

- approvals off (`approvals.mode: off`, also the Desktop switch)
- YOLO (`--yolo`, `HERMES_YOLO_MODE`), or `/yolo` in a session
- `hermes -z`
- `approvals.single_query_mode`, `approvals.cron_mode` or `approvals.unattended_mode` set to `approve`

Then these actions run on the model's `confirm: true` after the preview. That is your global choice, and the
plugin follows it.

The [Sessions page](sessions-page.md) does not use this dialog: there you act yourself, and it asks in a
dialog of its own before it stops a session or allows a request.
