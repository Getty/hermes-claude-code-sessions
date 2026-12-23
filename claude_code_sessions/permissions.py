"""Permission requests of the sessions Hermes starts: hook install, pending requests, answers.

The hook (remote_files/permission-hook.sh) runs on the machine, files each request as
`spool/<id>.req` under HOOK_DIR and waits for `spool/<id>.ans`, which it prints as its decision
(docs/architecture.md 6.4). Everything here goes through `remote.run`, each as a constant
`bash -c '<script>' _ arg...`: values reach the script as arguments, file contents over stdin,
never as interpolated text.
"""
from __future__ import annotations

import json
import logging
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from .paths import norm_windows
from .remote import Remote, run

log = logging.getLogger(__name__)

HOOK_DIR = "~/.local/state/hermes-claude-code-sessions"

_FILES = Path(__file__).resolve().parent / "remote_files"
_SCRIPT_PLACEHOLDER = "__HOOK_SCRIPT__"
_ID = re.compile(r"[A-Za-z0-9._-]+")
_NOT_PENDING_RC = 3

# Each script runs under umask 077 (requests can hold secrets: directories 0700, files 0600)
# and starts by expanding a leading ~/ of $1 on the machine.
_HOOK_DIR = 'umask 077; d=$1; case $d in "~/"*) d=$HOME/${d#"~/"} ;; esac\n'

# $1 = HOOK_DIR, $2 = file name, stdin = content. Writes atomically, makes spool/, prints the
# absolute HOOK_DIR as the last line.
_WRITE = _HOOK_DIR + r"""
case $d in /*) ;; *) echo "HOME is not an absolute path: $d" >&2; exit 1 ;; esac
mkdir -p "$d/spool" || exit 1
t=$d/.$2.tmp.$$
if cat >"$t" && mv -f "$t" "$d/$2"; then printf '%s\n' "$d"; else rm -f "$t"; exit 1; fi
"""

# Spool files older than 11 minutes (mtime) have no hook waiting for them any more: Claude Code
# ends a hook after 630 s at the latest. A failed removal aborts nothing. `-mmin` is in GNU find,
# busybox find and BSD find.
_CLEAN = (r"""find "$d/spool" -type f \( -name '*.req' -o -name '*.ans' -o -name '*.req.tmp' \) """
          r"""-mmin +11 -exec rm -f {} + 2>/dev/null || :""" + "\n")

# $1 = HOOK_DIR. Per request, each field closed by a NUL: id, content of <id>.req. A NUL inside a file
# would shift the fields; it becomes \001, which JSON allows nowhere, so `pending` skips that file (k95).
_PENDING = _HOOK_DIR + r"""
[ -d "$d/spool" ] || exit 0
""" + _CLEAN + r"""
for f in "$d"/spool/*.req; do
  [ -f "$f" ] || continue
  n=${f##*/}
  # one open for all: a file that vanished meanwhile prints nothing
  { printf '%s\0' "${n%.req}"; LC_ALL=C tr '\000' '\001'; printf '\0'; } 2>/dev/null <"$f"
done
exit 0
"""

PENDING_ARGV = ["bash", "-c", _PENDING, "_", HOOK_DIR]

# $1 = HOOK_DIR, $2 = id, stdin = the answer. Exit 3 when no <id>.req waits; nothing is written.
_ANSWER = _HOOK_DIR + r"""
s=$d/spool
""" + _CLEAN + r"""
[ -f "$s/$2.req" ] || exit 3
t=$s/.$2.ans.tmp.$$
cat >"$t" && mv -f "$t" "$s/$2.ans" || { rm -f "$t"; exit 1; }
"""

# $1 = HOOK_DIR, then request ids. Removes <id>.req and <id>.ans; a name that is no plain file name in
# spool/ is passed over, whatever the caller checked.
_DROP = _HOOK_DIR + r"""
shift
for i; do
  case $i in ''|.|..|*[!A-Za-z0-9._-]*) continue ;; esac
  rm -f -- "$d/spool/$i.req" "$d/spool/$i.ans" || exit 1
done
exit 0
"""

# $1 = HOOK_DIR. Used by install after the writes; always exits 0.
_INSTALL_CLEAN = _HOOK_DIR + _CLEAN + "exit 0\n"


class HookError(Exception):
    """A hook script on the machine exited non-zero; the text carries its stderr."""


class NotPending(Exception):
    """`answer` found no open request with this id (answered, timed out or never there)."""

    def __init__(self, host: str, id: str):
        self.host = host
        self.id = id
        super().__init__("no open request %s" % id)


@dataclass
class PermissionRequest:
    id: str
    session_id: str
    cwd: str
    tool_name: str
    tool_input: dict
    suggestions: list


def _bash(remote: Remote, script: str, *args: str, stdin: str | None = None):
    return run(remote, ["bash", "-c", script, "_", *args], stdin=stdin)


def _failed(remote: Remote, what: str, done) -> HookError:
    return HookError("%s on %s failed (exit %d): %s" % (what, remote.host, done.rc,
                                                        (done.err or done.out).strip()))


def _package_version() -> str:
    text = (Path(__file__).resolve().parent / "plugin.yaml").read_text(encoding="utf-8")
    return re.search(r"^version:\s*['\"]?([^'\"\s]+)", text, re.M).group(1)


def _write(remote: Remote, name: str, content: str) -> str:
    done = _bash(remote, _WRITE, HOOK_DIR, name, stdin=content)
    lines = done.out.strip().splitlines()
    if done.rc != 0 or not lines or not lines[-1].startswith("/"):
        raise _failed(remote, "writing %s/%s" % (HOOK_DIR, name), done)
    return lines[-1]


def install(remote: Remote) -> str:
    """Put hook script, settings and VERSION under HOOK_DIR; return the settings' absolute path.

    Idempotent; spool/ and its contents stay. VERSION goes last, so it marks a complete install.
    On a Windows host the path returned is `C:/...`: it goes to claude.exe as `--settings`, and
    Git-Bash does not convert arguments there (k77). The hook command inside the settings keeps
    Git-Bash's `/c/...`: Claude Code runs it with Git-Bash's `sh`, which reads that form natively.
    """
    hook_dir = _write(remote, "permission-hook.sh",
                      (_FILES / "permission-hook.sh").read_text(encoding="utf-8"))
    settings = json.loads((_FILES / "hook-settings.json").read_text(encoding="utf-8"))
    for group in settings["hooks"]["PermissionRequest"]:
        for hook in group["hooks"]:
            hook["command"] = hook["command"].replace(
                _SCRIPT_PLACEHOLDER, shlex.quote(hook_dir + "/permission-hook.sh"))
    _write(remote, "hook-settings.json", json.dumps(settings, indent=2) + "\n")
    _write(remote, "VERSION", _package_version() + "\n")
    _bash(remote, _INSTALL_CLEAN, HOOK_DIR)  # best effort: its result is not looked at
    settings_path = hook_dir + "/hook-settings.json"
    return norm_windows(settings_path) if remote.os == "windows" else settings_path


def _request(id: str, body) -> PermissionRequest | None:
    if not _ID.fullmatch(id) or not isinstance(body, dict):
        return None
    tool_input = body.get("tool_input")
    suggestions = body.get("permission_suggestions")
    return PermissionRequest(
        id=id, session_id=str(body.get("session_id") or ""), cwd=str(body.get("cwd") or ""),
        tool_name=str(body.get("tool_name") or ""),
        tool_input=tool_input if isinstance(tool_input, dict) else {},
        suggestions=suggestions if isinstance(suggestions, list) else [])


_skipped: dict[str, set[str]] = {}  # host -> the bad spool files its last read skipped, each logged once


def pending(remote: Remote) -> list[PermissionRequest]:
    """The requests waiting on the machine, oldest first. A file that cannot be read as a request, for
    any reason, is skipped and never hides the others (k95); it is logged once while it lies there."""
    done = run(remote, PENDING_ARGV)
    if done.rc != 0:
        raise _failed(remote, "listing %s/spool" % HOOK_DIR, done)
    fields = done.out.split("\0")
    found, skipped, known = [], set(), _skipped.get(remote.host, set())
    for id, text in zip(fields[0::2], fields[1::2]):
        try:
            body = json.loads(text)
            request, why = _request(id, body), "not a request"
            at = str(body.get("received_at") or "") if request is not None else ""
        except Exception as exc:  # not JSON, nested too deeply (RecursionError), ...
            request, why = None, type(exc).__name__
        if request is not None:
            found.append((at, id, request))
            continue
        skipped.add(id)
        if id not in known:
            log.warning("claude_code_sessions: skipping the spool file %.100r on %s: %s", id + ".req",
                        remote.host, why)
    _skipped[remote.host] = skipped
    return [request for _at, _id, request in sorted(found, key=lambda t: t[:2])]


def drop(remote: Remote, session_id: str | None, short_id: str) -> None:
    """Remove the waiting requests of one session that was stopped or removed: its hook is gone and never
    takes them back (k81). Matched by the session UUID; without one by its first segment, which is the
    short id."""
    ids = [r.id for r in pending(remote)
           if (r.session_id == session_id if session_id else r.session_id.split("-")[0] == short_id)]
    if not ids:
        return
    done = _bash(remote, _DROP, HOOK_DIR, *ids)
    if done.rc != 0:
        raise _failed(remote, "removing the requests of %s" % short_id, done)


def answer(remote: Remote, id: str, behavior: Literal["allow", "deny"], message: str = "",
           updated_input: dict | None = None) -> None:
    """Write the decision for request `id`; the waiting hook prints it to Claude Code.

    A deny carries `message` when it is not empty; an allow ignores it. An allow carries
    `updated_input` as `updatedInput` when it is given; a deny ignores it. Claude Code ignores an
    allow for ExitPlanMode without `updatedInput` (k55: the whole tool input, unchanged). Raises
    NotPending when no request `id` waits; the check and the write are one remote call.
    """
    if not isinstance(id, str) or not _ID.fullmatch(id) or id in (".", ".."):
        raise ValueError("invalid request id: %r" % (id,))
    if behavior not in ("allow", "deny"):
        raise ValueError("invalid behavior: %r" % (behavior,))
    decision = {"behavior": behavior}
    if behavior == "deny" and message:
        decision["message"] = message
    if behavior == "allow" and updated_input is not None:
        decision["updatedInput"] = updated_input
    body = {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}
    done = _bash(remote, _ANSWER, HOOK_DIR, id, stdin=json.dumps(body) + "\n")
    if done.rc == _NOT_PENDING_RC:
        raise NotPending(remote.host, id)
    if done.rc != 0:
        raise _failed(remote, "answering %s" % id, done)
