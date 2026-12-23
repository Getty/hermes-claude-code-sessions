"""Sessions on a remote host: list, address by folder, start, stop, remove.

Everything goes through the ssh layer (`remote.run`; a start on a Windows host `remote.run_native`);
nothing here starts a process itself.
`command` and `permission_mode` are not checked against the allow list here (the tool layer
does that), but `permission_mode` must be a known mode.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from . import remote as _remote
from .paths import is_drive_path, norm_windows
from .registry import PERMISSION_MODES, Entry
from .remote import Remote

log = logging.getLogger(__name__)

WORKTREES = "/.claude/worktrees/"  # below a project's folder: where Claude Code makes its worktrees (k59)

_ID = re.compile(r"[0-9a-f]{8}")  # the short id `claude agents --json` reports and `--bg` prints
_BACKGROUNDED = re.compile(r"backgrounded\s*\S?\s*([0-9a-f]{8})")
# Terminal escape sequences in `claude logs`: CSI (colours, cursor moves), OSC, two-byte escapes.
_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_78=>])")
# The new-MCP-servers dialog as `claude logs` shows it, RECORDED with Claude Code 2.1.339 (k26,
# docs/acceptance.md, Befund k26). Two forms:
#   one server:  "New MCP server found in this project: <name>" ... footer
#                "Enter to confirm · Esc to reject"
#   several:     "<N> new MCP servers found in this project" ... footer
#                "Space to select · Esc to reject all"
# Between header and footer: a notice and the choices or a checkbox list, which the rule does not
# read. The words are placed with cursor moves (ESC[<n>G), not spaces, and the screen ends with
# cursor moves; a rendering seen in k16 had the escapes and spaces removed. So the text is
# compared with every escape, whitespace and frame character removed.
_MCP_HEADER = re.compile(r"newMCPservers?foundinthisproject", re.IGNORECASE)
_MCP_FOOTER = re.compile(r"(?:Entertoconfirm|Spacetoselect)·?Esctoreject(?:all)?", re.IGNORECASE)
_DECORATION = re.compile(r"[\s─-╿]+")
# "Not logged in · Please run /login" in `claude logs`, compared like the MCP dialog (k68).
_NOT_LOGGED_IN = re.compile(r"Notloggedin·?Pleaserun/login", re.IGNORECASE)
# Claude Code's line for a missing `--settings` file (k82), its words set apart by blanks or cursor moves.
_SETTINGS_MISSING = re.compile(r"Settings\s+file\s+not\s+found[^\r\n]{0,300}")


LIST_ARGV = ["claude", "agents", "--json"]


class SessionError(Exception):
    """`claude` ran on the host and exited non-zero; the text carries its stderr."""


class StartError(SessionError):
    """Starting failed: kind is "untrusted" (folder never trusted), "bypass_disclaimer" (the
    bypassPermissions disclaimer was never accepted on the host) or "failed"."""

    def __init__(self, kind: str, text: str):
        self.kind = kind
        super().__init__(text)


@dataclass
class SessionInfo:
    id: str
    session_id: str | None = None
    cwd: str | None = None
    kind: str | None = None
    name: str | None = None
    state: str | None = None
    status: str | None = None
    waiting_for: str | None = None
    pid: int | None = None
    started_at: int | None = None  # `startedAt`: epoch ms on the host's clock


def parse_agents(text: str) -> list[SessionInfo]:
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("claude agents --json: expected a list")
    out = []
    for item in data:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        pid = item.get("pid")
        started = item.get("startedAt")
        out.append(SessionInfo(
            id=item["id"], session_id=item.get("sessionId"), cwd=item.get("cwd"),
            kind=item.get("kind"), name=item.get("name"), state=item.get("state"),
            status=item.get("status"), waiting_for=item.get("waitingFor"),
            pid=pid if isinstance(pid, int) else None,
            started_at=started if isinstance(started, int) and not isinstance(started, bool) else None))
    return out


def _check_id(id: str) -> None:
    if not isinstance(id, str) or not _ID.fullmatch(id):
        raise ValueError("invalid session id: %r" % (id,))


def _output(done: _remote.Completed) -> str:
    return (done.err or done.out).strip()


def list_sessions(remote: Remote) -> list[SessionInfo]:
    done = _remote.run(remote, LIST_ARGV)
    if done.rc != 0:
        raise SessionError("claude agents --json failed on %s: %s" % (remote.host, _output(done)))
    return parse_agents(done.out)


def remote_home(remote: Remote) -> str:
    """The home directory of the ssh user on the host, to resolve `~/` entry paths; on a Windows
    host the profile (Git-Bash's $HOME, set by remote.BASH_READER) as `C:/Users/...`."""
    # $HOME through bash: Hermes' install scan rates the env-printing command as an environment dump
    done = _remote.run(remote, ["bash", "-c", 'printf "%s\\n" "$HOME"'])
    home = done.out.strip()
    if done.rc == 0 and remote.os == "windows":
        try:
            home = norm_windows(home)
        except ValueError:
            home = ""
        if not is_drive_path(home):
            raise SessionError("cannot read the home directory on %s: %s"
                               % (remote.host, _output(done) or "no absolute path"))
        return home
    if done.rc != 0 or not home.startswith("/"):
        raise SessionError("cannot read the home directory on %s: %s"
                           % (remote.host, _output(done) or "no absolute path"))
    return home


# $@ = folders (`~` and `~/...` below the home). For each its real path and a newline, nothing when it cannot
# be entered, then a NUL.
_REAL_FOLDERS = r"""
for p; do
  case $p in "~") p=$HOME ;; "~/"*) p=$HOME/${p#"~/"} ;; esac
  (cd -P -- "$p" 2>/dev/null && pwd -P)
  printf '\0'
done
"""


def real_folders(remote: Remote, entries: Iterable[Entry], *, timeout: float = 15) -> dict[str, str] | None:
    """entry path -> its real folder on the host, links resolved (k156), in one call for all `entries`. A path
    that leads to no folder is left out. A failure is a log line and None. {} for a Windows host: what resolving
    gives there is not measured."""
    paths = list(dict.fromkeys(e.path for e in entries))
    if remote.os == "windows" or not paths:
        return {}
    try:
        done = _remote.run(remote, ["bash", "-c", _REAL_FOLDERS, "_", *paths], timeout=timeout)
        found = done.out.split("\0")
        if done.rc != 0 or len(found) != len(paths) + 1:
            raise SessionError("exit %d: %s" % (done.rc, _output(done)[:300]))
    except Exception as exc:
        log.warning("claude_code_sessions: resolving the entries' folders on %s failed: %s", remote.host, exc)
        return None
    return {path: real.removesuffix("\n") for path, real in zip(paths, found) if real.startswith("/")}


def _norm(path: str) -> str:
    return path.rstrip("/") or "/"


def _windows_folder(path: str | None) -> str | None:
    """A drive path (`C:\\...`, `c:/...`) in the one form, case-folded for comparing (NTFS ignores
    case); None for anything else."""
    if not is_drive_path(path):
        return None
    try:
        return norm_windows(path).casefold()
    except ValueError:
        return None


def _claim(entry: Entry, cwd: str | None, home: str | None, real: Mapping[str, str] = {}) -> int:
    """How specific `entry` claims a session with this cwd: the length of its folder's path when the cwd is
    that folder, or a worktree Claude Code made for it (`<folder>/.claude/worktrees/<name>`) or a folder
    below one (k59); 0 when it does not. A Windows entry (`C:/...`, or `~/...` with a home of that form) takes
    the cwd in any drive spelling and ignores case; a posix one compares exactly.

    The folder is the entry's path as text and, when `real` (`real_folders`) names one for it, its real folder:
    Claude Code reports the real folder as cwd, also for a session started through a link (k156). Nothing is
    asked here. The caller asks the host only when an entry claims no session as text (`needs_real`); whoever
    acts on the session found (send, stop, remove, result, follow) asks anew each time, since a link can move;
    only the overview keeps an answer, for a limited time."""
    path = entry.path
    if path == "~" or path.startswith("~/"):
        path = (home.rstrip("/\\") if is_drive_path(home) else _norm(home)) + path[1:] if home else None
    return max(_covers(path, cwd), _covers(real.get(entry.path), cwd))


def _covers(folder: str | None, cwd: str | None) -> int:
    """The length of `folder`'s path when `cwd` is it or in a worktree of it, else 0."""
    if folder is None:
        return 0
    if is_drive_path(folder):
        want, have = _windows_folder(folder), _windows_folder(cwd)
    else:
        want, have = _norm(folder), _norm(cwd) if cwd is not None else None
    if want is None or have is None:
        return 0
    return len(want) if have == want or have.startswith(want.rstrip("/") + WORKTREES) else 0


def needs_real(entries: Iterable[Entry], sessions: list[SessionInfo], home: str | None = None) -> bool:
    """Whether one of `entries` (all of the sessions' host) claims none of `sessions` as text: its path may be
    a link."""
    return bool(sessions) and any(not any(_claim(e, s.cwd, home) for s in sessions) for e in entries)


def sessions_for(entry: Entry, sessions: list[SessionInfo], home: str | None = None,
                 others: Iterable[Entry] = (), real: Mapping[str, str] = {}) -> list[SessionInfo]:
    """The sessions of the entry: those in its folder or in a worktree of it (`_claim`), without the ones
    that a more specific entry of the same host among `others` has (its folder is that worktree)."""
    rivals = [e for e in others if e.host == entry.host]
    out = []
    for s in sessions:
        own = _claim(entry, s.cwd, home, real)
        if own and all(_claim(e, s.cwd, home, real) <= own for e in rivals):
            out.append(s)
    return out


def owner(entries: Iterable[Entry], session: SessionInfo, home: str | None = None,
          real: Mapping[str, str] = {}) -> Entry | None:
    """The one entry of `entries` (all of the session's host) it is shown under: the most specific, the first
    of equals; None when it belongs to none."""
    best = max(entries, key=lambda e: _claim(e, session.cwd, home, real), default=None)
    return best if best is not None and _claim(best, session.cwd, home, real) else None


def new_session_name(entry_name: str) -> str:
    return "hermes-%s-%s" % (entry_name, secrets.token_hex(2))


def start_argv(command: str, *, name: str, permission_mode: str, hook_settings: str,
               prompt: str, model: str | None, append_system_prompt: str | None = None) -> list[str]:
    return [command, "--bg", "-n", name, "--permission-mode", permission_mode,
            "--settings", hook_settings, *(["--model", model] if model else []),
            *(["--append-system-prompt", append_system_prompt] if append_system_prompt else []), "--", prompt]


def start(remote: Remote, entry: Entry, prompt: str, *, command: str, permission_mode: str,
          name: str, hook_settings: str, append_system_prompt: str | None = None) -> str:
    if permission_mode not in PERMISSION_MODES:
        raise ValueError("invalid permission_mode: %r" % (permission_mode,))
    windows = remote.os == "windows"
    if windows:
        if command != "claude":
            raise ValueError("%s on the Windows host %s: a wrapper is a bash script there and cannot be "
                             "started natively; only claude" % (command, remote.host))
        hook_settings = norm_windows(hook_settings)  # an argument of claude.exe as Windows reads it
    argv = start_argv(command, name=name, permission_mode=permission_mode, hook_settings=hook_settings,
                      prompt=prompt, model=entry.model, append_system_prompt=append_system_prompt)
    # On Windows claude starts natively, without Git-Bash (k77): Git-Bash would rewrite a prompt or
    # path that looks like a posix path, and anything it set would reach the daemon of `--bg`.
    done = (_remote.run_native(remote, argv, cwd=entry.path) if windows
            else _remote.run(remote, argv, cwd=entry.path))
    text = (done.err + "\n" + done.out).strip()
    if "Workspace not trusted" in text:
        raise StartError("untrusted", _output(done))
    if done.rc != 0 and re.search(r"bypassPermissions.*disclaimer", text, re.IGNORECASE | re.DOTALL):
        raise StartError("bypass_disclaimer", _output(done))
    if done.rc != 0:
        raise StartError("failed", "%s exited %d: %s" % (command, done.rc, _output(done)))
    found = _BACKGROUNDED.search(done.out)
    if not found:
        raise StartError("failed", "no session id in the output of %s: %s" % (command, done.out.strip()))
    return found.group(1)


def _manage(remote: Remote, verb: str, id: str) -> None:
    _check_id(id)
    done = _remote.run(remote, ["claude", verb, id])
    if done.rc != 0:
        raise SessionError("claude %s %s failed on %s: %s" % (verb, id, remote.host, _output(done)))


def stop(remote: Remote, id: str) -> None:
    _manage(remote, "stop", id)


def remove(remote: Remote, id: str) -> None:
    _manage(remote, "rm", id)


def read_logs(remote: Remote, id: str) -> str:
    """What `claude logs <id>` prints: the session's recent terminal output, escapes included."""
    _check_id(id)
    done = _remote.run(remote, ["claude", "logs", id])
    if done.rc != 0:
        raise SessionError("claude logs %s failed on %s: %s" % (id, remote.host, _output(done)))
    return done.out


def looks_stuck_on_mcp_dialog(logs_text: str) -> bool:
    """True when the last screen of the logs is Claude Code's new-MCP-servers dialog, in its
    one-server or several-server form.

    The rule: the last header in the logs is followed by the dialog's footer, and nothing comes
    after the footer but blanks and cursor moves. The phrase in a prompt, in prose or in a dialog
    already answered is followed by other output (or has no footer), so it does not count.
    """
    text = _DECORATION.sub("", _ESCAPE.sub("", logs_text))
    headers = list(_MCP_HEADER.finditer(text))
    if not headers:
        return False
    rest = text[headers[-1].end():]
    footers = list(_MCP_FOOTER.finditer(rest))
    return bool(footers) and footers[-1].end() == len(rest)


def not_logged_in(logs_text: str) -> bool:
    """True when the logs show Claude Code's "Not logged in · Please run /login"."""
    return bool(_NOT_LOGGED_IN.search(_DECORATION.sub("", _ESCAPE.sub("", logs_text))))


def settings_missing(logs_text: str) -> str | None:
    """Claude Code's "Settings file not found: ..." from the logs, on one line; None without it. A prompt
    can quote it too, so it alone does not say that the session died (k82)."""
    found = _SETTINGS_MISSING.search(_ESCAPE.sub(" ", logs_text))
    return " ".join(found.group(0).split()) if found else None
