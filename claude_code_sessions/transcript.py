"""Reading a session's result from its Claude Code transcript, and choosing the target session.

The transcript lives on the host the session runs on, at
`~/.claude/projects/<project dir>/<sessionId>.jsonl`; it is read with `tail` through the ssh
layer (`remote.run`, argv list, no shell interpolation of our own). `claude logs` is terminal
output with control characters and not used.
"""
from __future__ import annotations

import json
import re
import uuid

from . import remote as _remote
from .registry import Entry
from .remote import Remote
from .sessions import SessionInfo

# Claude Code writes one JSONL line per content block, and many other line types between the
# replies; this many trailing lines must reach back over the noise to the last few replies.
TAIL_LINES = 400

_NOT_DIR_CHAR = re.compile(r"[^A-Za-z0-9-]")


class TranscriptError(Exception):
    """The transcript could not be read on the host (missing file, tail failed)."""


def project_dir_name(cwd: str) -> str:
    """The folder name Claude Code uses for a working directory: every character outside
    [A-Za-z0-9-] (`/`, `.`, `_`, space, non-ASCII ...) becomes `-`."""
    return _NOT_DIR_CHAR.sub("-", cwd)


def last_replies(jsonl: str, n: int = 3) -> list[str]:
    """Text of the last `n` assistant messages that have text, oldest first."""
    replies: list[str] = []
    for line in jsonl.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if not isinstance(item, dict) or item.get("type") != "assistant":
            continue
        message = item.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        parts = [b["text"] for b in content
                 if isinstance(b, dict) and b.get("type") == "text"
                 and isinstance(b.get("text"), str)]
        if parts:
            replies.append("\n".join(parts))
    return replies[-n:] if n > 0 else []


def _checked_uuid(value) -> str:
    if not isinstance(value, str):
        raise ValueError("invalid session id: %r" % (value,))
    try:
        if str(uuid.UUID(value)) == value.lower():
            return value.lower()
    except ValueError:
        pass
    raise ValueError("invalid session id: %r" % (value,))


def _transcript_path(session: SessionInfo) -> str:
    """The transcript's path below the host's home, from the session's cwd and checked UUID."""
    sid = _checked_uuid(session.session_id)
    if not session.cwd:
        raise ValueError("session %s has no cwd" % session.id)
    return ".claude/projects/%s/%s.jsonl" % (project_dir_name(session.cwd), sid)


def read_result(remote: Remote, session: SessionInfo, n: int = 3) -> list[str]:
    """The last `n` replies of the session, read from its transcript on the host.

    A transcript that cannot be read (never written, removed) raises TranscriptError rather
    than returning an empty list: "no reply yet" and "no transcript" must stay apart.
    """
    path = _transcript_path(session)
    done = _remote.run(remote, ["tail", "-n", str(TAIL_LINES), path], cwd="~")
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "tail failed"))
    return last_replies(done.out, n)


# The conversation of a session, growing (card k108, docs/architecture.md 6.9 "Mitlesen").
LAST_ENTRIES = 200    # a first read (or one after a reset) returns this many entries at most
FIRST_WINDOW = 1000   # trailing lines of a first read; widened fourfold until LAST_ENTRIES or the file start

# One call does it all, so the line count and the lines agree: `wc -l` counts the complete lines (a last
# line without a newline may be half written and is left for the next read), the first output line is
# "<count> <first line sent>", then exactly the lines from there to the count. $2 is the mark (-1: none):
# from a mark only the lines after it travel; a mark past the count (the file was replaced or shrank),
# and no mark, send the last $3 lines.
_READ_LINES = r'''n=$(wc -l < "$1") || exit 3
n=$((n))
if [ "$2" -ge 0 ] && [ "$2" -le "$n" ]; then s=$(($2 + 1)); else s=$((n - $3 + 1)); fi
[ "$s" -ge 1 ] || s=1
printf '%s %s\n' "$n" "$s"
[ "$n" -lt "$s" ] || tail -n +"$s" "$1" | head -n "$((n - s + 1))"
'''
_HEAD = re.compile(r"([0-9]+) ([0-9]+)")


def _read_lines(remote: Remote, session: SessionInfo, path: str, after: int, window: int):
    """(complete lines on the host, number of the first line sent, the lines sent)."""
    done = _remote.run(remote, ["bash", "-c", _READ_LINES, "hccs", path, str(after), str(window)], cwd="~")
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "read failed"))
    head, _, body = done.out.partition("\n")
    found = _HEAD.fullmatch(head.strip())
    if found is None:
        raise TranscriptError("cannot read transcript of session %s on %s: unexpected answer %r"
                              % (session.id, remote.host, head[:80]))
    lines = body.split("\n")
    if lines[-1] == "":
        lines.pop()
    return int(found.group(1)), int(found.group(2)), lines


def _line_entries(raw: str, number: int) -> list[dict]:
    """The conversation in one transcript line: user text, assistant text, tool calls by name."""
    try:
        item = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(item, dict) or item.get("isMeta"):
        return []
    kind = item.get("type")
    message = item.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if kind == "user":
        if isinstance(content, list):
            content = "\n".join(b["text"] for b in content
                                if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
        if isinstance(content, str) and content.strip():
            return [{"line": number, "kind": "user", "text": content}]
        return []
    if kind != "assistant" or not isinstance(content, list):
        return []
    out = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"].strip():
            out.append({"line": number, "kind": "assistant", "text": block["text"]})
        elif block.get("type") == "tool_use" and isinstance(block.get("name"), str):
            out.append({"line": number, "kind": "tool", "name": block["name"]})
    return out


def _entries(lines: list[str], start: int) -> list[dict]:
    return [e for i, raw in enumerate(lines) for e in _line_entries(raw, start + i)]


def read_entries(remote: Remote, session: SessionInfo, after: int | None = None) -> dict:
    """The session's conversation from its transcript on the host: `{"entries", "mark", "reset"}`.

    Entries are `{"line", "kind": "user"|"assistant", "text"}` and `{"line", "kind": "tool", "name"}`
    (never a tool's input or result), `line` the 1-based line of the file. `mark` is the number of
    complete lines read through; `after=mark` returns only what came after it, and only those lines
    cross ssh. Without `after`, or with one past the end of the file (`reset` True), the last
    LAST_ENTRIES entries. A transcript that cannot be read raises TranscriptError.
    """
    path = _transcript_path(session)
    if after is not None and (isinstance(after, bool) or not isinstance(after, int) or after < 0):
        raise ValueError("invalid mark: %r" % (after,))
    window = FIRST_WINDOW
    count, start, lines = _read_lines(remote, session, path, -1 if after is None else after, window)
    reset = after is not None and after > count
    if after is not None and not reset:
        return {"entries": _entries(lines, start), "mark": start - 1 + len(lines), "reset": False}
    while True:
        entries = _entries(lines, start)
        if len(entries) >= LAST_ENTRIES or start <= 1:
            return {"entries": entries[-LAST_ENTRIES:], "mark": start - 1 + len(lines), "reset": reset}
        window *= 4
        count, start, lines = _read_lines(remote, session, path, -1, window)


def pick_target(entry: Entry, sessions: list[SessionInfo],
                wanted: str | None) -> SessionInfo | None | list[SessionInfo]:
    """One session -> it; none -> None; several without `wanted` -> the list (the caller asks
    back). `wanted` matches `id`, `name` or `session_id` exactly; no match -> None.
    `sessions` are the entry's own (already filtered)."""
    if wanted is not None:
        for s in sessions:
            if wanted in (s.id, s.name, s.session_id):
                return s
        return None
    if not sessions:
        return None
    if len(sessions) == 1:
        return sessions[0]
    return list(sessions)
