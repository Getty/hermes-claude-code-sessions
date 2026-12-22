"""The slash command `/claude-sessions [host]`: the overview as chat text (docs/architecture.md 6.9, card k111).

The text comes from the one data source the page and `claude_sessions list` use
(`overview.for_deps(deps).snapshot`): no ssh of its own, the answer reuse is shared. One block per
host in registry order, blocks separated by a blank line; a block's header is the host alias at
column 0, every line under it is indented. Session text is printed as it is, except that each
character that could end a line (control characters, Unicode line and paragraph separators)
becomes one space, so a name or folder cannot start a block or line of its own.

How the answer reaches the user depends on the surface, named by Hermes' `platform` keyword
(docs/hermes-interfaces.md 8f.5a, card k114). Names, folders, entries, states and error texts come
from sessions and hosts the user does not control:

- "cli" (cli.py:1327-1331 at the pin), "desktop" and "tui" (the session's source,
  tui_gateway/methods_tools_plugin_commands.py:29 with session_workdir.py:493-495 and
  agent_factory.py:32-36), and "local" (a local session on the gateway's session authority,
  gateway/session_commands.py:248-263, Platform.LOCAL; card k120) show a command reply as plain
  text: the lines above, as they are, backticks included, so a name or folder copied from the line
  is the real one.
- Every other value (messaging: "telegram", "slack", "discord", ... from
  gateway/run_inbound_hooks.py:403-407), an unknown one, "" and a missing keyword: ONE fenced code
  block, "```" on the first and the last line. Outside a fence the messaging adapters render the text
  as Markdown, so `[docs](http://…)` became a link on Telegram; inside it Telegram, Slack and Discord
  keep it as code. So that foreign text cannot open or close the fence, each backtick becomes U+02CB
  MODIFIER LETTER GRAVE ACCENT: it looks like the backtick, and no Markdown, MarkdownV2 or mrkdwn
  parser treats it as markup. The plugin's own text holds no backtick, so this runs on the whole text.

On every surface the answer holds no image tag: the gateway's `extract_images` sends
`![alt](http://…)` and `<img src=http://…>` as an attachment, fence or not
(gateway/platforms/base.py:1151-1152, :2833-2852 at the pin), and a tag can span two fields of a
line or two lines. So over the whole answer "![" becomes "! [" and "<img" (any case) "< img": a
tag needs both characters adjacent, in Hermes' patterns as in every Markdown and HTML parser, and
the inserted space leaves the text readable.

The command never raises: Hermes shows a handler's exception as an error, or drops the message on
messaging surfaces (docs/hermes-interfaces.md 8f.5); every failure here is one line of text.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone

log = logging.getLogger(__name__)

NAME = "claude-sessions"
# Not starting with "<": Hermes keeps a command with a required argument out of Telegram's menu (8f.5).
ARGS_HINT = "[host]"
DESCRIPTION = "Show the Claude Code sessions on every host, or on one host"

FENCE = "```"
BACKTICK_STAND_IN = "\u02cb"  # MODIFIER LETTER GRAVE ACCENT: no parser's markup, so no fence from foreign text
PLAIN_TEXT_SURFACES = ("cli", "tui", "desktop", "local")  # Hermes' `platform` values that show a reply as plain text


def claude_sessions(raw_args, deps, platform=None) -> str:
    """The answer to `/claude-sessions <raw_args>`: every host, or the host `raw_args` names; plain lines on the
    plain-text surfaces, one code block everywhere else, no image tag anywhere."""
    try:
        text = _answer((raw_args or "").strip(), deps)
    except Exception as exc:  # the command answers text, whatever broke
        log.warning("claude_code_sessions: /%s failed", NAME, exc_info=True)
        text = "%s: %s" % (NAME, _flat(str(exc) or type(exc).__name__))
    text = _no_image_tags(text)
    if platform in PLAIN_TEXT_SURFACES:
        return text
    return "%s\n%s\n%s" % (FENCE, text.replace("`", BACKTICK_STAND_IN), FENCE)


def _no_image_tags(text: str) -> str:
    """`text` without a Markdown or HTML image tag: a space after "!" before "[", and after "<" before "img"."""
    return re.sub(r"<(?=img)", "< ", text.replace("![", "! ["), flags=re.IGNORECASE)


def _answer(alias: str, deps) -> str:
    from . import overview, registry

    known = list(registry.load(deps.registry_path).hosts)
    if not known:
        return "no hosts in the registry yet; add one with the claude_hosts tool"
    if alias and alias not in known:
        return "unknown host %s; known hosts: %s" % (_flat(alias), ", ".join(_flat(k) for k in known))
    snapshot = overview.for_deps(deps).snapshot(host=alias or None)
    return "\n\n".join(_block(row) for row in snapshot["hosts"])


def _block(row: dict) -> str:
    lines = [_flat(row["host"])]
    if not row["reachable"]:
        lines.append("  unreachable: %s (last good answer: %s)" % (_flat(row["error"]), _when(row["lastGoodAt"])))
    elif not row["sessions"]:
        lines.append("  no sessions")
    else:
        lines.extend("  " + _session(s) for s in row["sessions"])
    return "\n".join(lines)


def _session(s: dict) -> str:
    state = _flat(s["state"]) or "?"
    if s["waitingFor"]:
        state += " (%s)" % _flat(s["waitingFor"])
    words = [_flat(s["id"]), _flat(s["name"]) or "-", state, _age(s["ageS"]), _flat(s["tracking"]),
             _flat(s["folder"]) or "-"]
    if s["entry"]:
        words.append("entry " + _flat(s["entry"]))
    return "  ".join(words)


def _age(seconds) -> str:
    if seconds is None:
        return "?"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size:
            return "%d%s" % (seconds // size, unit)
    return "%ds" % seconds


def _when(ms) -> str:
    if ms is None:
        return "never"
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _flat(value) -> str:
    """`value` as text on one line: every control character and line/paragraph separator is one space."""
    if value is None:
        return ""
    return "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(value))
