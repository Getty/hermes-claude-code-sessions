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


def read_result(remote: Remote, session: SessionInfo, n: int = 3) -> list[str]:
    """The last `n` replies of the session, read from its transcript on the host.

    A transcript that cannot be read (never written, removed) raises TranscriptError rather
    than returning an empty list: "no reply yet" and "no transcript" must stay apart.
    """
    sid = _checked_uuid(session.session_id)
    if not session.cwd:
        raise ValueError("session %s has no cwd" % session.id)
    path = ".claude/projects/%s/%s.jsonl" % (project_dir_name(session.cwd), sid)
    done = _remote.run(remote, ["tail", "-n", str(TAIL_LINES), path], cwd="~")
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "tail failed"))
    return last_replies(done.out, n)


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
