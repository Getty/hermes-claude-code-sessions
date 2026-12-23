"""Reading a session's result and its conversation from its Claude Code transcript, and choosing the
target session.

The transcript lives on the host the session runs on, at
`~/.claude/projects/<project dir>/<sessionId>.jsonl` (the project dir of the session's cwd, or
another one: `_FIND`); it is read with `tail` (and, for the
conversation, `wc`, `head` and `awk`) through the ssh layer (`remote.run`, argv list, no shell
interpolation of our own). `claude logs` is terminal output with control characters and not used.

The conversation (`read_entries`, card k131) is the message model of the survey of Claude Code 2.1.337 to
2.1.353 transcripts: user and assistant text, slash commands, bash-mode lines, peer messages, tool calls with
their results, notices; thinking, meta lines, system reminders, attachments and every other line type stay on
the host side of HTTP. A first read returns the last `messages` units (card k142; without it FIRST_MESSAGES):
a text, a command, a bash line and a peer message are one each, an uninterrupted run of tool calls is one
together; results and notices neither count nor interrupt a run. Above that stays the limit of the last
LAST_MESSAGES single messages, looking back over at most MAX_WINDOW lines; a read from the mark that finds
more than that (more than MAX_WINDOW lines, told by the line count before they travel, or more than
LAST_MESSAGES messages) is a reset, which answers like a first read. Tool input and result text, command and
bash text and notices are cut to TEXT_CAP, user, assistant and peer text to TALK_CAP (card k132), command and
tool names, tool ids, peer senders and the interrupt notice to SUMMARY_CAP; a line over LINE_CAP bytes is cut
on the host before ssh; and every answer stays within ANSWER_BUDGET bytes of JSON, its oldest messages dropped
(a read from the mark that would exceed it is a reset).

`search` (card k136) answers a question about the whole conversation instead: the same messages, a call and its
results as one, filtered here and not on the host, so that a model's pattern never reaches a remote shell.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone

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


class _NoTranscript(TranscriptError):
    """The session has no transcript on the host, and every folder it could lie in was searched."""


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


# Put before a script that reads "$1", the path from the session's cwd: without a file there, $1 becomes the
# newest file of that name (the checked UUID) in any project folder. A session can be listed with the folder
# it was started in while its transcript lies under its worktree's, or the other way round (k59). With none,
# $1 stays and the read names it.
_FIND = r'''if [ ! -f "$1" ]; then
  f=
  for c in .claude/projects/*/"${1##*/}"; do
    if [ -f "$c" ] && [ ! -L "$c" ] && { [ -z "$f" ] || [ "$c" -nt "$f" ]; }; then f=$c; fi
  done
  [ -z "$f" ] || set -- "$f" "${@:2}"
fi
'''


def read_result(remote: Remote, session: SessionInfo, n: int = 3) -> list[str]:
    """The last `n` replies of the session, read from its transcript on the host.

    A transcript that cannot be read (never written, removed) raises TranscriptError rather
    than returning an empty list: "no reply yet" and "no transcript" must stay apart.
    """
    path = _transcript_path(session)
    done = _remote.run(remote, ["bash", "-c", _FIND + 'exec tail -n "$2" "$1"', "hccs", path, str(TAIL_LINES)],
                       cwd="~")
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "tail failed"))
    return last_replies(done.out, n)


# The conversation of a session, growing (card k108, docs/architecture.md 6.9 "Mitlesen"), in the message
# model of card k131: the last messages, the noise hidden and long texts cut, all of it here, before HTTP,
# and an overlong line cut on the host, before ssh.
FIRST_MESSAGES = 10     # units a first read returns when it is not told how many (k142)
LAST_MESSAGES = 100     # the most single messages (each tool call one) a first read or a reset returns, and
                        # the most units it can be asked for
FIRST_WINDOW = 1000     # trailing lines of a first read; widened fourfold, only the earlier lines travel
MAX_WINDOW = 16000      # trailing lines a first read widens to at most; then it answers with what it found
TEXT_CAP = 4000         # characters of a tool's input and result, a command's args and output, bash, a notice
TALK_CAP = 20000        # characters of a user, assistant or peer text
SUMMARY_CAP = 200       # characters of a tool call's one-line summary, a name, a tool id, a peer's sender
LINE_CAP = 256 * 1024   # bytes of one transcript line; the host sends a longer one as `_CUT_LINE<bytes>`
ANSWER_BUDGET = 2 * 1024 * 1024   # UTF-8 bytes of an answer's JSON (ensure_ascii off); the oldest messages go first
_CUT_LINE = "hccs-line-cut "   # never the start of a JSON line

# Put after _FIND: with no transcript anywhere the only output is `_NO_FILE`. `[ -f ]` and the glob of _FIND say
# "no" of a folder they may not search too, so that is looked at first and ends the read with an error, as do a
# project folder that is a link to no reachable folder and a link of the transcript's name, which _FIND does not
# follow (k153).
_NO_FILE = "hccs-no-transcript"
_MISSING = r'''if [ ! -f "$1" ]; then
  p=.claude/projects
  for d in .claude "$p" "$p"/*; do
    case $d in
      "$p"/*) [ ! -L "$d/${1##*/}" ] && { { [ ! -d "$d" ] && [ ! -L "$d" ]; } || [ -x "$d" ]; } ;;
      *) [ -x "$d" ] || { [ ! -e "$d" ] && [ ! -L "$d" ]; } ;;
    esac || { echo "cannot look for it in $d" >&2; exit 3; }
  done
  [ ! -d "$p" ] || [ -r "$p" ] || { echo "cannot list $p" >&2; exit 3; }
  echo ''' + _NO_FILE + r'''
  exit 0
fi
'''

# One call does it all, so the line count and the lines agree: `wc -l` counts the complete lines (a last
# line without a newline may be half written and is left for the next read), the first output line is
# "<count> <first line sent>", then exactly the lines from there on. $2 is the mark (-1: none): from a mark
# only the lines after it travel, when they are $7 at most; more of them (a reset), a mark past the count
# (the file was replaced or shrank), and no mark, send the last $3 lines. $4 > 0 sends the $3 lines up to
# line $4 instead (a widened first read). awk, in
# the C locale so that length counts bytes, sends a line longer than $5 bytes as "$6<its bytes>": one line
# for one line, the numbering stays. Git-Bash on a Windows host ships wc, tail, head and awk (gawk).
_READ_LINES = _FIND + _MISSING + r'''n=$(wc -l < "$1") || exit 3
n=$((n))
e=$n
if [ "$4" -gt 0 ]; then
  [ "$4" -ge "$n" ] || e=$4
  s=$((e - $3 + 1))
elif [ "$2" -ge 0 ] && [ "$2" -le "$n" ] && [ $((n - $2)) -le "$7" ]; then s=$(($2 + 1))
else s=$((n - $3 + 1)); fi
[ "$s" -ge 1 ] || s=1
printf '%s %s\n' "$n" "$s"
[ "$e" -lt "$s" ] || tail -n +"$s" "$1" | head -n "$((e - s + 1))" |
  LC_ALL=C awk -v c="$5" -v p="$6" 'length($0) > c + 0 { print p length($0); next } { print }'
'''
_HEAD = re.compile(r"([0-9]+) ([0-9]+)")


def _read_lines(remote: Remote, session: SessionInfo, path: str, after: int, window: int, until: int = 0):
    """(complete lines on the host, number of the first line sent, the lines sent)."""
    done = _remote.run(remote, ["bash", "-c", _READ_LINES, "hccs", path, str(after), str(window), str(until),
                                str(LINE_CAP), _CUT_LINE, str(MAX_WINDOW)], cwd="~")
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "read failed"))
    head, _, body = done.out.partition("\n")
    if head.strip() == _NO_FILE:
        raise _NoTranscript("cannot read transcript of session %s on %s: there is no such file"
                            % (session.id, remote.host))
    found = _HEAD.fullmatch(head.strip())
    if found is None:
        raise TranscriptError("cannot read transcript of session %s on %s: unexpected answer %r"
                              % (session.id, remote.host, head[:80]))
    lines = body.split("\n")
    if lines[-1] == "":
        lines.pop()
    return int(found.group(1)), int(found.group(2)), lines


# --- what one line becomes --------------------------------------------------------------------

_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
_INTERRUPT = re.compile(r"\[Request interrupted by user[^\]\n]*\]")
_PEER = re.compile(r"<cross-session-message\b([^>]*)>(.*?)</cross-session-message>", re.S)
_ATTR = re.compile(r'([A-Za-z_][\w-]*)="([^"]*)"')

# The input field a tool call's summary is taken from, the first one that has text.
_SUMMARY_FIELDS = {
    "Bash": ("description", "command"), "Read": ("file_path",), "Edit": ("file_path",), "Write": ("file_path",),
    "Agent": ("description",), "SendMessage": ("to",), "Skill": ("skill",), "Grep": ("pattern",),
    "Glob": ("pattern",), "WebFetch": ("url",), "WebSearch": ("query",),
}


def _tag(name: str, text: str) -> str | None:
    found = re.search(r"<%s>(.*?)</%s>" % (name, name), text, re.S)
    return found.group(1) if found else None


def _shown(text: str) -> str:
    """Text without its system-reminder blocks; where one was taken out, without the space around."""
    clean = _REMINDER.sub("", text)
    return clean.strip() if clean != text else clean


def _cut(text: str, cap: int = TEXT_CAP) -> str:
    """At most `cap` characters and a note of how many more there were."""
    if len(text) <= cap:
        return text
    return text[:cap] + "\n[%d more characters left out]" % (len(text) - cap)


def _output(text: str | None) -> str:
    """A command's or bash's output without the blank lines around it ("" when it has none)."""
    return text.strip("\n").rstrip() if text and text.strip() else ""


def _blocks_text(content) -> str | None:
    """A string as it is; text blocks joined by a newline, an image block as "[image]"; else None."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "image":
            parts.append("[image]")
    return "\n".join(parts)


def _short(text: str) -> str:
    """At most SUMMARY_CAP characters, an ellipsis counted."""
    return text if len(text) <= SUMMARY_CAP else text[:SUMMARY_CAP - 1] + "\u2026"


def _summary(name: str, value) -> str:
    """One line of at most SUMMARY_CAP characters naming what the call works on ("" for other tools)."""
    if not isinstance(value, dict):
        return ""
    for field in _SUMMARY_FIELDS.get(name, ()):
        found = value.get(field)
        if isinstance(found, str) and found.strip():
            return _short(" ".join(found.split()))
    return ""


def _input_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _cut_line_notice(number: int, size: str) -> dict:
    try:
        what = "%.1f MB" % (int(size) / (1024 * 1024))
    except ValueError:
        what = "more than %d KB" % (LINE_CAP // 1024)
    return {"line": number, "kind": "notice",
            "text": "A transcript line of %s was left out: lines over %d KB are not read."
                    % (what, LINE_CAP // 1024)}


def _task_notice(number: int, text: str) -> dict:
    summary = " ".join((_tag("summary", text) or "").split()) or "Task notification"
    status = " ".join((_tag("status", text) or "").split())
    return {"line": number, "kind": "notice", "text": "%s (%s)" % (summary, status) if status else summary}


def _peer(number: int, text: str) -> dict | None:
    found = _PEER.search(text)
    if found is None:
        return None
    attrs = dict(_ATTR.findall(found.group(1)))
    return {"line": number, "kind": "peer", "from": _short(attrs.get("from-name") or attrs.get("from") or ""),
            "text": _shown(found.group(2)).strip()}


def _results(number: int, content: list) -> list[dict]:
    out = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_result":
            tid = block.get("tool_use_id")
            out.append({"line": number, "kind": "result", "toolUseId": _short(tid) if isinstance(tid, str) else "",
                        "text": _shown(_blocks_text(block.get("content")) or ""),
                        "isError": block.get("is_error") is True})
    return out


def _user_items(item: dict, number: int) -> list[dict]:
    if item.get("isCompactSummary"):
        return []
    message = item.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return _results(number, content)
    text = _blocks_text(content)
    if text is None:
        return []
    if item.get("isMeta"):
        peer = _peer(number, text)
        if peer is not None:
            return [peer]
        return [_task_notice(number, text)] if "<task-notification>" in text else []
    if "<task-notification>" in text:
        return [_task_notice(number, text)]
    name = _tag("command-name", text)
    if name is not None:
        return [{"line": number, "kind": "command", "name": _short(name.strip()),
                 "args": _tag("command-args", text) or ""}]
    if "<local-command-stdout>" in text:
        return [{"line": number, "kind": "_stdout", "text": _output(_tag("local-command-stdout", text))}]
    command = _tag("bash-input", text)
    if command is not None:
        return [{"line": number, "kind": "bash", "command": command}]
    if "<bash-stdout>" in text or "<bash-stderr>" in text:
        parts = [_output(_tag("bash-stdout", text)), _output(_tag("bash-stderr", text))]
        return [{"line": number, "kind": "_bash_out", "text": "\n".join(p for p in parts if p)}]
    shown = _shown(text)
    if not shown.strip():
        return []
    if _INTERRUPT.fullmatch(shown.strip()):
        return [{"line": number, "kind": "notice", "text": _short(shown.strip())}]
    return [{"line": number, "kind": "user", "text": shown}]


def _assistant_items(item: dict, number: int) -> list[dict]:
    message = item.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if item.get("isMeta") or not isinstance(content, list):
        return []
    out = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            shown = _shown(block["text"])
            if shown.strip():
                out.append({"line": number, "kind": "assistant", "text": shown})
        elif block.get("type") == "tool_use" and isinstance(block.get("name"), str):
            tid, value = block.get("id"), block.get("input")
            out.append({"line": number, "kind": "tool", "id": _short(tid) if isinstance(tid, str) else "",
                        "name": _short(block["name"]), "summary": _summary(block["name"], value),
                        "input": _input_text(value)})
    return out


def _queued_prompt(item: dict, number: int) -> list[dict]:
    """A prompt a human typed while the session was busy (a queued_command attachment)."""
    att = item.get("attachment")
    if not (isinstance(att, dict) and att.get("type") == "queued_command" and att.get("commandMode") == "prompt"
            and isinstance(att.get("origin"), dict) and att["origin"].get("kind") == "human"):
        return []
    text = _blocks_text(att.get("prompt"))
    shown = _shown(text) if text is not None else ""
    return [{"line": number, "kind": "user", "text": shown}] if shown.strip() else []


def _line_items(raw: str, number: int) -> list[dict]:
    """The entries of one transcript line, their texts uncut; `_stdout` and `_bash_out` are the output of the
    command or bash line before them, joined to it by `_whole_entries`."""
    if raw.startswith(_CUT_LINE):
        return [_cut_line_notice(number, raw[len(_CUT_LINE):].strip())]
    try:
        item = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(item, dict):
        return []
    kind = item.get("type")
    if kind == "user":
        return _user_items(item, number)
    if kind == "assistant":
        return _assistant_items(item, number)
    if kind == "attachment":
        return _queued_prompt(item, number)
    if kind == "system" and item.get("subtype") == "compact_boundary":
        content = item.get("content")
        text = content.strip() if isinstance(content, str) and content.strip() else "Conversation compacted"
        return [{"line": number, "kind": "notice", "text": text}]
    return []


def _whole_entries(numbered, items=_line_items) -> list[dict]:
    """The entries of `(line number, line)` pairs in file order, their texts uncut. An output line goes to the
    command (or bash) entry before it when only hidden lines lie between; else it is a notice of its own.
    `items` reads one line."""
    out: list[dict] = []
    waiting = None   # the last entry, when it is a command or bash line without its output yet
    for number, raw in numbered:
        for item in items(raw, number):
            kind = item["kind"]
            if kind in ("_stdout", "_bash_out"):
                if waiting is not None and waiting["kind"] == ("command" if kind == "_stdout" else "bash"):
                    if item["text"]:
                        waiting["output"] = item["text"]
                elif item["text"]:
                    out.append({"line": item["line"], "kind": "notice", "text": item["text"]})
                waiting = None
                continue
            out.append(item)
            waiting = item if kind in ("command", "bash") else None
    return out


# The texts of an entry the page gets cut, by kind; the search (k136) looks through them whole.
_CAPS = {"user": {"text": TALK_CAP}, "assistant": {"text": TALK_CAP}, "peer": {"text": TALK_CAP},
         "notice": {"text": TEXT_CAP}, "result": {"text": TEXT_CAP}, "tool": {"input": TEXT_CAP},
         "command": {"args": TEXT_CAP, "output": TEXT_CAP}, "bash": {"command": TEXT_CAP, "output": TEXT_CAP}}


def _entries(lines: list[str], start: int) -> list[dict]:
    """The entries of consecutive lines, the first of them line `start`, their texts cut."""
    entries = _whole_entries(enumerate(lines, start))
    for entry in entries:
        for field, cap in _CAPS[entry["kind"]].items():
            if field in entry:
                entry[field] = _cut(entry[field], cap)
    return entries


# --- the window -------------------------------------------------------------------------------


def _last_messages(entries: list[dict], at_start: bool, messages: int, final: bool = False):
    """`(answer, omitted, more)` of a first read, or None when the lines read are too few to tell. `final` (the
    lines reach back MAX_WINDOW) takes what they hold instead of None, with `omitted` True.

    The answer holds the last `messages` units, a run of tool calls at the cut whole, but never more than
    LAST_MESSAGES single messages. `more` says that a larger `messages` would bring older ones: it is False
    when the file start, LAST_MESSAGES or the window ended the answer.

    A result paired with a call among the lines read is no message: it goes with its call, and is dropped
    when the call is left out. A result without its call among them is a single message (never a unit) only
    when the lines reach back to the file start (its call was never written); otherwise its call lies further
    back, outside the answer, and it is dropped. Telling whether older messages exist, and whether a run is
    whole, takes one more message than the answer holds, or the file start."""
    calls = {e["id"] for e in entries if e["kind"] == "tool" and e["id"]}

    def counts(e):
        return e["kind"] != "result" or (at_start and e["toolUseId"] not in calls)

    singles = units = 0
    unit_begin = single_begin = len(entries)   # where the oldest unit, the oldest single message starts
    in_run = False
    more = False
    for i in range(len(entries) - 1, -1, -1):
        e = entries[i]
        if not counts(e):
            continue
        if singles == LAST_MESSAGES:
            begin, omitted = single_begin, True
            break
        if e["kind"] not in ("notice", "result") and not (in_run and e["kind"] == "tool"):
            if units == messages:
                begin, omitted, more = unit_begin, True, True
                break
            units += 1
            in_run = e["kind"] == "tool"
        singles += 1
        single_begin = i
        if e["kind"] not in ("notice", "result"):
            unit_begin = i
    else:
        if not at_start and not final:
            return None
        begin, omitted = single_begin, not at_start
    answer = entries[begin:]
    shown_calls = {e["id"] for e in answer if e["kind"] == "tool" and e["id"]}
    return ([e for e in answer if e["kind"] != "result" or e["toolUseId"] in shown_calls or counts(e)],
            omitted, more)


def _message_count(entries: list[dict]) -> int:
    """The messages among `entries`: all but the results whose call is among them."""
    calls = {e["id"] for e in entries if e["kind"] == "tool" and e["id"]}
    return sum(1 for e in entries if e["kind"] != "result" or e["toolUseId"] not in calls)


def _size(value) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _answer(entries: list[dict], mark: int, reset: bool, omitted: bool, more: bool) -> dict:
    """The answer of a first read or a reset, within ANSWER_BUDGET: over it the oldest messages are dropped, a
    call with its results, `omitted` is True and `more` False."""
    sizes = [_size(e) + 2 for e in entries]   # ", " between two entries
    total = _size({"entries": [], "mark": mark, "reset": reset, "omitted": False, "more": False}) + sum(sizes)
    keep = [True] * len(entries)
    results_of: dict[str, list[int]] = {}
    for i, e in enumerate(entries):
        if e["kind"] == "result" and e["toolUseId"]:
            results_of.setdefault(e["toolUseId"], []).append(i)
    i = 0
    while total > ANSWER_BUDGET and i < len(entries):
        if keep[i]:
            dropped = [i] + (results_of.get(entries[i]["id"], []) if entries[i]["kind"] == "tool" and entries[i]["id"]
                             else [])
            for j in dropped:
                if keep[j]:
                    keep[j] = False
                    total -= sizes[j]
            omitted, more = True, False
        i += 1
    return {"entries": [e for e, k in zip(entries, keep) if k], "mark": mark, "reset": reset, "omitted": omitted,
            "more": more}


def _first_read(remote: Remote, session: SessionInfo, path: str, read, messages: int):
    """(mark, entries, omitted, more) of a first read from `read`, the (count, start, lines) of the last FIRST_WINDOW
    lines: while they hold too few messages, the lines before them are added, three times as many as were
    read so far each time, until the file start or MAX_WINDOW lines (then what they hold is the answer)."""
    for _attempt in range(3):
        count, start, lines = read
        mark = start - 1 + len(lines)
        window = FIRST_WINDOW
        while True:
            found = _last_messages(_entries(lines, start), start <= 1, messages, window >= MAX_WINDOW)
            if found is not None:
                return (mark, *found)
            more = min(window * 3, MAX_WINDOW - window)
            window += more
            now, first, earlier = _read_lines(remote, session, path, -1, more, until=start - 1)
            if now < count or first - 1 + len(earlier) != start - 1:
                break   # replaced or shrunk while read: read it anew
            start, lines = first, earlier + lines
        read = _read_lines(remote, session, path, -1, FIRST_WINDOW)
    raise TranscriptError("cannot read transcript of session %s on %s: it changed while it was read"
                          % (session.id, remote.host))


def read_entries(remote: Remote, session: SessionInfo, after: int | None = None,
                 messages: int = FIRST_MESSAGES) -> dict:
    """The session's conversation from its transcript on the host:
    `{"entries", "mark", "reset", "omitted", "more"}`.

    Entries have `line` (the 1-based line of the file) and `kind`: `user`/`assistant`/`notice` {text},
    `command` {name, args, output?}, `bash` {command, output?}, `peer` {from, text}, `tool` {id, name,
    summary, input} and `result` {toolUseId, text, isError}, in file order (tests/unit/
    test_transcript_messages.py). `mark` is the number of complete lines read through; `after=mark` returns
    only what came after it, and only those lines cross ssh, results whose call came earlier included.
    Without `after`, or with one past the end of the file (`reset` True), the last `messages` units (1 to
    LAST_MESSAGES; what a unit is: the module's text) and the results of their calls; `omitted` says older
    messages were left out, `more` that a larger `messages` would bring some of them. `messages` changes
    neither the mark nor what is appended. A read from the mark is
    bounded too: more than MAX_WINDOW lines past it (seen in the line count, before they travel), more than
    LAST_MESSAGES messages or an answer over ANSWER_BUDGET make it a reset. Every answer stays within
    ANSWER_BUDGET, the oldest messages dropped. A transcript that cannot be read raises TranscriptError.

    A session without a transcript (it waits before its first message, k153) is no error: no entries, mark 0
    and the key `missing` (True), which no other answer has. With `after` > 0 the file was there and is gone:
    TranscriptError.
    """
    if after is not None and (isinstance(after, bool) or not isinstance(after, int) or after < 0):
        raise ValueError("invalid mark: %r" % (after,))
    if isinstance(messages, bool) or not isinstance(messages, int) or not 1 <= messages <= LAST_MESSAGES:
        raise ValueError("invalid number of messages: %r" % (messages,))
    missing = {"entries": [], "mark": 0, "reset": False, "omitted": False, "more": False, "missing": True}
    if session.session_id is None and not after:
        return missing
    path = _transcript_path(session)
    try:
        read = _read_lines(remote, session, path, -1 if after is None else after, FIRST_WINDOW)
    except _NoTranscript:
        if after:
            raise
        return missing
    count, start, lines = read
    if after is not None and after <= count and count - after <= MAX_WINDOW:
        entries = _entries(lines, start)
        plain = {"entries": entries, "mark": start - 1 + len(lines), "reset": False, "omitted": False,
                 "more": False}
        if _message_count(entries) <= LAST_MESSAGES and _size(plain) <= ANSWER_BUDGET:
            return plain
        # Too much to append: a reset. The last messages lie in these lines (more than LAST_MESSAGES of them,
        # or more than the budget holds), so they are not read again.
        found, omitted, more = _last_messages(entries, start <= 1, messages, final=True)
        return _answer(found, plain["mark"], True, omitted, more)
    # From here on the script sent the tail.
    mark, entries, omitted, more = _first_read(remote, session, path, read, messages)
    return _answer(entries, mark, after is not None, omitted, more)


# --- the search (card k136) --------------------------------------------------------------------

SEARCH_KINDS = {"tool_call": ("tool_call",), "assistant": ("assistant",),
                "user": ("user", "command", "bash", "peer"),   # all that was sent to the session
                "error": None}                                 # a failed call, an API error of Claude Code
SEARCH_HITS = 20                    # hits of one answer
SEARCH_CONTEXT = 2                  # messages shown before and after a hit of a pattern
SEARCH_BYTES = 8 * 1024 * 1024      # bytes of conversation lines sent and searched, the last ones of the file
SEARCH_READ_S = 90                  # seconds the host may take to send them
HIT_CAP = 800                       # characters shown of a hit
CONTEXT_CAP = 240                   # characters shown of a message around it
SEARCH_BUDGET = 24000               # characters of an answer's passages as JSON; fewer hits rather than more
PATTERN_CAP = 500                   # characters of a pattern
GREP_TIMEOUT_S = 10.0               # seconds for matching, the start of its process included
_PER_LINE = 1000                    # an offset is <line> * _PER_LINE + <number of the message in that line>

# Only the line types `_line_items` makes entries of leave the host, as "<line number> <line>", an overlong one
# cut as in _READ_LINES; of all this the last $4 bytes. The two empty lines before them arrive only when nothing
# was cut off: no line sent is empty, so no cut can look like them. The filter is a constant and may let noise
# through (`_line_items` decides), never hold a message back. The first line of the answer, outside that limit, is
# "subagents" when the folder beside the transcript holds conversations of subagents, else empty: they are not read.
_SEARCH_LINES = _FIND + r'''set -o pipefail
s=
for c in "${1%.jsonl}"/subagents/*.jsonl "${1%.jsonl}"/subagents/workflows/*/*.jsonl; do
  if [ -f "$c" ]; then s=subagents; break; fi
done
echo "$s"
n=$(wc -l < "$1") || exit 3
{ echo; echo; head -n "$((n))" "$1" |
  LC_ALL=C awk -v c="$2" -v p="$3" '/"type": ?"(user|assistant)"/ || /"queued_command"/ || /"compact_boundary"/ {
    if (length($0) > c + 0) print NR " " p length($0); else print NR " " $0 }'
} | tail -c "$4"
'''

# Runs in a process of its own: Python's `re` cannot be interrupted and holds the GIL, so a pattern that
# backtracks without end would stop all of Hermes; a process can be killed. In: [pattern, texts]; out: the
# start of the first match per text (null: none), or {"error"} for a pattern that does not compile.
_GREP = r"""
import json, re, sys
pattern, texts = json.loads(sys.stdin.buffer.read())
try:
    find = re.compile(pattern, re.IGNORECASE | re.MULTILINE).search
except (re.error, OverflowError, RecursionError) as exc:
    out = {"error": str(exc)}
else:
    out = [m.start() if m else None for m in map(find, texts)]
sys.stdout.write(json.dumps(out))
"""


class PatternError(ValueError):
    """The pattern of a search is invalid or takes too long."""


def _grep(pattern: str, texts: list[str]) -> list[int | None]:
    """Where `pattern` first matches in each text, None where it does not."""
    try:
        done = subprocess.run([sys.executable, "-I", "-S", "-c", _GREP],
                              input=json.dumps([pattern, texts]).encode("ascii"), capture_output=True,
                              timeout=GREP_TIMEOUT_S, creationflags=_remote._no_window())
    except subprocess.TimeoutExpired:   # run() has killed it
        raise PatternError("grep took longer than %gs and was stopped; nothing was searched. Use a simpler pattern, "
                           "without nested repeats such as (a+)+" % GREP_TIMEOUT_S) from None
    except OSError as exc:
        raise TranscriptError("cannot start the search: %s" % exc) from None
    if done.returncode != 0:
        raise TranscriptError("the search failed: %s" % (done.stderr.decode("utf-8", "replace").strip()[-300:]
                                                         or "exit %d" % done.returncode))
    found = json.loads(done.stdout)
    if isinstance(found, dict):
        raise PatternError("grep is no valid regex: %s" % found["error"])
    return found


def _time(value) -> datetime | None:
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)   # Claude Code writes UTC


def _plain(value) -> str:
    """A JSON value as it reads, without JSON's escapes: a "key: value" line per field, a line per list item."""
    if isinstance(value, dict):
        return "\n".join(["%s: %s" % (k, _plain(v)) for k, v in value.items()])
    if isinstance(value, list):
        return "\n".join([_plain(v) for v in value])
    return value if isinstance(value, str) else json.dumps(value)


def _call_text(entry: dict) -> str:
    """A tool call as text: its name, then its input."""
    try:
        value = json.loads(entry["input"])
    except ValueError:
        value = None
    return "%s\n%s" % (entry["name"], _plain(value) if isinstance(value, (dict, list)) else entry["input"])


def _searchable(numbered: list[tuple[int, str]]) -> tuple[list[dict], int]:
    """The messages of the lines, texts whole: `line`, `time`, `kind`, `text`, `at` (its offset), `when` (the
    datetime of its last part), and `tool`, `from`, `error` where they apply. A call and its results are one
    message, at the call's line; a result whose call was not read is a tool_call of its own. And how many lines
    are missing because they are nested too deeply to read."""
    facts = {}
    too_deep = 0

    def items(raw: str, number: int) -> list[dict]:
        nonlocal too_deep
        try:
            found = _line_items(raw, number)
            for entry in found:
                if entry["kind"] == "tool":
                    entry["input"] = _call_text(entry)
            if found and not raw.startswith(_CUT_LINE):
                item = json.loads(raw)
                facts[number] = (item.get("timestamp"), item.get("isApiErrorMessage") is True)
        except RecursionError:   # one line must not end the search (as in k95)
            too_deep += 1
            return []
        return found

    out: list[dict] = []
    calls: dict[str, dict] = {}
    line = count = 0
    for entry in _whole_entries(numbered, items):
        kind, number = entry["kind"], entry["line"]
        stamp, api_error = facts.get(number, (None, False))
        when = _time(stamp)
        if kind == "result":
            text = "---\n" + entry["text"]   # no word of ours: a pattern would match it
            call = calls.get(entry["toolUseId"])
            if call is not None:
                call["text"] += "\n" + text
                call["when"] = when or call["when"]
                if entry["isError"]:
                    call["error"] = True
                continue
        elif kind == "tool":
            text = entry["input"]   # name and input, from `items`
        elif kind == "command":
            text = "\n".join(t for t in (("%s %s" % (entry["name"], entry["args"])).rstrip(), entry.get("output")) if t)
        elif kind == "bash":
            text = "\n".join(t for t in ("! " + entry["command"], entry.get("output")) if t)
        else:
            text = entry["text"]
        count = count + 1 if number == line else 0
        line = number
        message = {"line": number, "time": stamp if when else None,
                   "kind": "tool_call" if kind in ("tool", "result") else kind, "text": text,
                   "at": number * _PER_LINE + min(count, _PER_LINE - 1), "when": when}
        if kind == "tool":
            message["tool"] = "%s: %s" % (entry["name"], entry["summary"]) if entry["summary"] else entry["name"]
            if entry["id"]:
                calls[entry["id"]] = message
        elif kind == "peer":
            message["from"] = entry["from"]
        if api_error or entry.get("isError"):
            message["error"] = True
        out.append(message)
    return out, too_deep


def _excerpt(text: str, cap: int, at: int | None = None) -> str:
    """At most `cap` characters of the text and notes of what was left out: those around `at` (a match), or its
    beginning and its end."""
    if len(text) <= cap:
        return text
    if at is None:
        half = cap // 2
        return "%s\n[%d characters left out]\n%s" % (text[:half], len(text) - 2 * half, text[-half:])
    begin = min(max(0, at - cap // 3), len(text) - cap)
    after = len(text) - cap - begin
    return (("[%d characters left out]\n" % begin if begin else "") + text[begin:begin + cap]
            + ("\n[%d characters left out]" % after if after else ""))


def _passages(messages: list[dict], hits: dict[int, int | None], context: int) -> list[list[dict]]:
    """The hits (index -> where the pattern matched) with the messages around them, oldest first, as runs of
    neighbours: contexts that meet are one run."""
    shown = sorted({j for i in hits for j in range(max(0, i - context), min(len(messages), i + context + 1))})
    runs: list[list[dict]] = []
    last = None
    for i in shown:
        message = messages[i]
        view = {k: message[k] for k in ("line", "time", "kind", "tool", "from", "error") if k in message}
        if i in hits:
            view["hit"] = True
        view["text"] = _excerpt(message["text"], HIT_CAP if i in hits else CONTEXT_CAP, hits.get(i))
        if last is None or i != last + 1:
            runs.append([])
        runs[-1].append(view)
        last = i
    return runs


def search(remote: Remote, session: SessionInfo, *, grep: str | None = None, kind: str | None = None,
           limit: int = SEARCH_HITS, since: datetime | None = None, offset: int | None = None) -> dict:
    """The messages of the session's conversation that match all of `grep` (a Python regex, any case, ^ and $ at
    line ends), `kind` (SEARCH_KINDS) and `since` (aware; a message with a part at or after it).

    `{"matched", "passages", "searched": {"messages", "from", "complete"}, "next_offset"?, "note"?}`: the newest
    `limit` hits (at most SEARCH_HITS, fewer when SEARCH_BUDGET is full), oldest first, with SEARCH_CONTEXT
    messages around each when there is a pattern. `next_offset` is there when older hits exist; passed as `offset`
    it gives those. It is a position in the file, so it stays right while the session writes on. `matched` counts
    all hits, whatever `offset` says. `complete` is False, and `note` says why, when something in the range was
    not searched; the steps of subagents never are, so any there are count, whatever `since` says. PatternError for
    the pattern, TranscriptError when the transcript cannot be read."""
    if grep is not None and len(grep) > PATTERN_CAP:
        raise PatternError("grep is longer than %d characters" % PATTERN_CAP)
    path = _transcript_path(session)
    done = _remote.run(remote, ["bash", "-c", _SEARCH_LINES, "hccs", path, str(LINE_CAP), _CUT_LINE,
                                str(SEARCH_BYTES)], cwd="~", timeout=SEARCH_READ_S)
    if done.rc != 0:
        raise TranscriptError("cannot read transcript of session %s on %s: %s"
                              % (session.id, remote.host, done.err.strip() or "read failed"))
    subagents, _, sent = done.out.partition("\n")
    whole = sent.startswith("\n\n")
    body = sent.partition("\n")[2]   # the first line may be the rest of one that was cut in two
    numbered = []
    for row in body.split("\n"):
        number, _, raw = row.partition(" ")
        if number.isdigit():
            numbered.append((int(number), raw))
    messages, too_deep = _searchable(numbered)
    begins = next((m["when"] for m in messages if m["when"]), None)
    kinds = SEARCH_KINDS[kind] if kind else None

    def wanted(message: dict) -> bool:
        if since is not None and message["when"] is not None and message["when"] < since:
            return False
        return message.get("error", False) if kind == "error" else kinds is None or message["kind"] in kinds

    picked = [i for i, m in enumerate(messages) if wanted(m)]
    found: dict[int, int | None] = dict.fromkeys(picked)
    if grep is not None:
        places = _grep(grep, [messages[i]["text"] for i in picked])
        found = {i: at for i, at in zip(picked, places) if at is not None}
    page = [i for i in found if offset is None or messages[i]["at"] < offset]
    older = len(page)
    page = page[-min(limit, SEARCH_HITS):]
    while True:
        passages = _passages(messages, {i: found[i] for i in page}, SEARCH_CONTEXT if grep is not None else 0)
        if len(page) <= 1 or len(json.dumps(passages, ensure_ascii=False)) <= SEARCH_BUDGET:
            break
        page = page[1:]
    notes = []
    if not whole and (since is None or begins is None or begins >= since):
        notes.append("Only the last %d MB of the conversation were searched%s; what is older was not searched and may "
                     "hold matches." % (SEARCH_BYTES // (1024 * 1024),
                                        ", from %s on" % begins.isoformat() if begins else ""))
    unread = sum(1 for _number, raw in numbered if raw.startswith(_CUT_LINE))
    if unread:
        notes.append("%d transcript line%s over %d KB not read, so not searched."
                     % (unread, " was" if unread == 1 else "s were", LINE_CAP // 1024))
    if too_deep:
        notes.append("%d transcript line%s nested too deeply to read, so not searched."
                     % (too_deep, " was" if too_deep == 1 else "s were"))
    if subagents:
        notes.append("The steps of this session's subagents were not searched; only what they reported back is in the "
                     "conversation.")
    complete = not notes
    if offset is not None and not page and found:
        notes.append("No match lies before this offset.")
    result = {"matched": len(found), "passages": passages,
              "searched": {"messages": len(messages), "from": begins.isoformat() if begins else None,
                           "complete": complete}}
    if page and older > len(page):
        result["next_offset"] = messages[page[0]]["at"]
    if notes:
        result["note"] = " ".join(notes)
    return result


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
