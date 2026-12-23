"""What the sessions of a host are doing, read from the end of their transcripts (card k137, architecture 6.13).

`claude agents --json` says `working` from the start of a background session to its end, also while nothing happens
in it. The transcript says more: when its last line was written, whose turn it is and which tool calls are open. One
script (`_SCRIPT`) reads that for all sessions of a host in one call, and the host reduces the lines, so only a few
short ones travel. The watcher puts `argv` into the call it makes for the listing anyway (`remote.Together`);
`claude_sessions status` asks with `read`.

`phase` says what the session waits for:
- `model`: Claude owes the next step (after a prompt or a tool's result);
- `tool`: a tool call has no result yet;
- `ended`: the turn is over (Claude's last word, an interrupt, a local command).
A line of a subagent counts as a sign of life too: a call of `Agent` or `Workflow` writes only there for hours.

Ages are told by the host's own clock, the one that wrote the lines.
"""
from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass

from . import remote as _remote
from . import transcript
from .remote import Completed, Remote
from .sessions import SessionInfo

LIMIT_S = {"model": 10 * 60, "tool": 30 * 60, "ended": 30 * 60}   # quiet for longer: reported as stalled
READ_S = 30        # seconds a read of its own may take

# $@ = per session its transcript below the home and 1 when its errors are to be counted. Out: the host's clock, then
# per session one record, each closed by a NUL: nothing without a transcript, else the number of errors (empty if not
# asked for), the time of the newest subagent's last line, and the lines of `facts`. Sessions whose turn comes after
# 10 s get an empty record, so that a slow disk does not cost the listing in the same call.
#
# `facts` looks at the last megabyte, and further back only when no whole user or assistant line is in it (one line
# can be longer). Keys come in more than one order and tool inputs and results can hold the same ones, so awk takes
# `type` and `timestamp` from the line's own level (`top`), and `depth` tells a line cut off at either end. Its lines:
# time, phase, open calls, the first open call, 1 if the last call is open, the last call; calls as their JSON line with
# every string over 400 bytes cut (`small`).
_SCRIPT = r'''cd || exit 3
facts() {
  p=$1; shift
  for b; do
    r=$(tail -c "$b" "$p" | LC_ALL=C awk '
      function depth(s) {
        gsub(/\\./, "", s); gsub(/"[^"]*"/, "", s)
        return gsub(/[{]/, "", s) - gsub(/[}]/, "", s)
      }
      function top(l, key,  d) {
        while (match(l, "\"" key "\": ?\"")) {
          d += depth(substr(l, 1, RSTART - 1)); l = substr(l, RSTART + RLENGTH)
          if (d == 1) return substr(l, 1, index(l, "\"") - 1)
          l = "\"" l
        }
        return ""
      }
      function small(l,  o, s) {
        while (match(l, /"([^"\\]|\\.)*"/)) {
          s = substr(l, RSTART, RLENGTH); o = o substr(l, 1, RSTART - 1); l = substr(l, RSTART + RLENGTH)
          if (length(s) > 402) {
            s = substr(s, 2, 400); match(s, /^([^\\]|\\[^u]|\\u....)*/); s = "\"" substr(s, 1, RLENGTH) "\""
          }
          o = o s
        }
        o = o l
        return length(o) > 32768 ? "" : o
      }
      /"type": ?"(user|assistant)"/ {
        t = top($0, "type"); if (t != "user" && t != "assistant") next
        s = top($0, "timestamp"); if (s == "" || depth($0) != 0) next
        at = s
        if (t == "assistant") {
          ph = /"stop_reason": ?"(end_turn|stop_sequence)"/ || /"isApiErrorMessage": ?true/ ? "ended" : "model"
          l = $0; c = gsub(/"type": ?"tool_use"/, "", l)
          if (c) { call[++n] = $0; left[n] = c }
          next
        }
        ph = "model"
        if (/"type": ?"tool_result"/) {
          l = $0
          while (match(l, /"tool_use_id": ?"/)) {
            l = substr(l, RSTART + RLENGTH); k = "\"" substr(l, 1, index(l, "\""))
            for (j = n; j > 0; j--) if (left[j] > 0 && index(call[j], k)) { left[j]--; break }
          }
        } else if (/"(content|text)": ?"(<(local-command-stdout|command-name|command-message)>|\[Request interrupted by)/) {
          ph = "ended"; for (j in left) left[j] = 0
        }
      }
      END {
        if (at == "") exit
        for (j = 1; j <= n; j++) if (left[j] > 0) { if (!o) o = j; w += left[j] }
        print at; print (w ? "tool" : ph); print w + 0
        print (o ? small(call[o]) : ""); print (n && left[n] > 0 ? 1 : 0); print (n ? small(call[n]) : "")
      }')
    [ -z "$r" ] || break
  done
  printf '%s\n' "$r"
}
one() {
''' + transcript._FIND + r'''
  if [ ! -f "$1" ] || [ "$SECONDS" -ge 10 ]; then return; fi
  e= s=
  if [ "$2" = 1 ]; then
    e=$(LC_ALL=C grep -E '"is_error": ?true|"isApiErrorMessage": ?true' "$1" |
      LC_ALL=C grep -E '"type": ?"(user|assistant)"' | LC_ALL=C grep -vc '"type": \{0,1\}"api-request')
  fi
  for c in "${1%.jsonl}"/subagents/agent-*.jsonl "${1%.jsonl}"/subagents/workflows/*/agent-*.jsonl; do
    if [ -f "$c" ] && { [ -z "$s" ] || [ "$c" -nt "$s" ]; }; then s=$c; fi
  done
  echo "$e"
  if [ -n "$s" ]; then facts "$s" 65536 1048576 16777216 | head -n 1; else echo; fi
  facts "$1" 1048576 16777216
}
date -u +%s; printf '\0'
while [ $# -gt 1 ]; do one "$1" "$2"; printf '\0'; shift 2; done
exit 0
'''


@dataclass(frozen=True)
class Activity:
    last: str                   # time of the last line, a subagent's counted, as Claude Code wrote it
    age_s: int                  # its age by the host's clock
    phase: str                  # "model", "tool", "ended"
    tools_running: int          # calls without a result
    last_tool: dict | None      # the last call: name, summary (`transcript._summary`)
    last_running: bool          # it has no result yet
    open_tool: dict | None      # the oldest call without a result
    errors: int | None = None   # failed tool calls and API errors in the whole transcript, None when not counted

    @property
    def quiet(self) -> bool:
        """Nothing was written for longer than this phase takes in normal work."""
        return self.age_s >= LIMIT_S[self.phase]


def _asked(infos: list[SessionInfo]) -> list[tuple[SessionInfo, str]]:
    """The sessions whose transcript can be named, with its path."""
    found = []
    for info in infos:
        try:
            found.append((info, transcript._transcript_path(info)))
        except ValueError:   # no UUID or no folder in the listing
            continue
    return found


def argv(infos: list[SessionInfo], errors: Collection[str] = ()) -> list[str] | None:
    """The command that reads these sessions, with the errors of those whose short id is in `errors`; None when
    there is none to read."""
    asked = _asked(infos)
    if not asked:
        return None
    words = [w for info, path in asked for w in (path, "1" if info.id in errors else "0")]
    return ["bash", "-c", _SCRIPT, "hccs", *words]


def _tool(line: str, first: bool) -> dict | None:
    """The first or last tool call of a transcript line; None when the line did not travel."""
    try:
        blocks = [b for b in json.loads(line)["message"]["content"] if b.get("type") == "tool_use"]
        block = blocks[0 if first else -1]
        name, summary = str(block["name"]), transcript._summary(block["name"], block.get("input"))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        return None
    # a cut can leave half a surrogate pair, which no UTF-8 file or answer takes
    return {"name": _whole(transcript._short(name)), "summary": _whole(summary)}


def _whole(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")


def parse(out: str, infos: list[SessionInfo]) -> dict[str, Activity]:
    """Short id -> what `argv(infos)` printed about it; without the sessions that have no transcript (yet).
    ValueError when it is not that script's answer."""
    asked = _asked(infos)
    clock, *records = out.split("\0")
    if len(records) != len(asked) + 1 or not clock.strip().isdigit():
        raise ValueError("unexpected answer about the sessions' transcripts: %r" % out[:80])
    now, found = int(clock), {}
    for (info, _path), record in zip(asked, records):
        fields = record.split("\n")
        if len(fields) < 8:   # no transcript, or no line in it yet
            continue
        errors, below, at, phase, running, open_call, last_open, last_call = fields[:8]
        times = {t: when for t in (at, below) if (when := transcript._time(t)) is not None}
        if not times or phase not in LIMIT_S or not running.isdigit():
            continue
        last = max(times, key=times.__getitem__)
        found[info.id] = Activity(
            last=last, age_s=max(0, int(now - times[last].timestamp())), phase=phase, tools_running=int(running),
            last_tool=_tool(last_call, False), last_running=last_open == "1", open_tool=_tool(open_call, True),
            errors=int(errors) if errors.isdigit() else None)
    return found


def answer(remote: Remote, done: Completed, infos: list[SessionInfo]) -> dict[str, Activity]:
    """`parse` of a finished call; TranscriptError when it failed."""
    try:
        if done.rc != 0:
            raise ValueError(done.err.strip() or "exit %d" % done.rc)
        return parse(done.out, infos)
    except ValueError as exc:
        raise transcript.TranscriptError("cannot read what the sessions on %s do: %s" % (remote.host, exc)) from None


def read(remote: Remote, infos: list[SessionInfo], errors: Collection[str] = ()) -> dict[str, Activity]:
    """Ask the host about these sessions, in a call of its own."""
    command = argv(infos, errors)
    return answer(remote, _remote.run(remote, command, timeout=READ_S), infos) if command else {}
