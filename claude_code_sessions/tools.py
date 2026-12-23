"""The three Hermes tools: claude_hosts, claude_sessions, claude_inbox (docs/architecture.md 5-7, 11).

Each tool takes an `action` and returns JSON text of a dict with `status`: `ok`, `confirm_needed`,
`no_session`, `ambiguous`, `not_found`, `rejected`, `error`, `not_pending`, and for `send` also
`sent`, `replied`, `not_sent`, `unknown` (the message may have arrived, k155). No exception leaves a tool: a
failure is `{"status": "error"}` (or `rejected` for input the tool refuses) with the cause in `error`.

`follow` and `unfollow` (architecture 6.8) change nothing on a session and need no confirmation;
`watcher.tracking` tells own, followed and foreign sessions apart (list, stop, claude_inbox answer).

The logic here does not touch Hermes. It gets its dependencies in `Deps` (the HermesHost, the
registry file, a factory for `Remote`); `__init__.register` binds them and registers the tools.
Every module function is called through its module, so the tests can replace it.

Confirmation (architecture 11): removing a session, stopping one Hermes did not start (k39),
starting in `bypassPermissions` or in a folder whose trust or project MCP servers Claude Code
would ask for (k68), adding a host and accepting entries do nothing without `confirm: true`; they
describe what would happen. `confirm: true` counts only for a call Hermes' approval dialog let through
(k50, `confirm_gate`): the description is the dialog's text, and the handler takes the gate's mark.
A start command must be on the host's allow list (`Host.commands`); on a Windows host only `claude`
starts (natively, k77).

Provenance (k69): `send` and `claude_inbox` `answer` name their `basis` (with `user_words`), and the
session gets the message framed by `provenance.framed`; without a basis to rest on nothing is sent.
A session that asks again after Hermes answered it takes only `user_said` (k64, `_answer_gate`).
"""
from __future__ import annotations

import dataclasses
import json
import logging
import posixpath
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import (activity, claude_config, confirm_gate, discovery, here, judge, messenger, overview, permissions,
               provenance, registry, sessions, transcript, watcher)
from .paths import norm_windows
from .permissions import HookError, NotPending, PermissionRequest
from .registry import PERMISSION_MODES, Entry, Host, RegistryError
from .remote import Remote, RemoteError
from .sessions import SessionError
from .transcript import TranscriptError

log = logging.getLogger(__name__)

TOOLSET = "claude_code_sessions"

# How long `send` waits for a reply at most, whatever `settings.reply_wait_s` says: Hermes ends a
# tool call after 420 s (docs/hermes-interfaces.md 6); listing the sessions and starting the
# messenger need their share of that.
REPLY_WAIT_CAP_S = 300

# The bound over all ssh calls of `claude_hosts` `add` together, over those of `scan` (k44) and over those of
# `claude_sessions` `open` on all hosts (k140), below the same 420 s: the calls' own timeouts add up to more
# on a slow or large host, or on several.
ADD_DEADLINE_S = 300

# Decisions shown by `claude_inbox permissions` unless `limit` says otherwise; the protocol keeps
# up to 500, each with up to 4 KB of tool input.
DECISIONS_SHOWN = 50

# How long the answer of a stop or remove that worked waits for its cleanup on the host (k146); a cleanup
# that takes longer goes on without it.
CLEANUP_WAIT_S = 2.0

# How long `status` waits for all hosts together, the listing and the transcripts (k137).
STATUS_DEADLINE_S = 30

DEFAULT_SEARCH_ROOTS = ["~/dev"]

# Folders `claude_hosts` `add` and `scan` suggest at most, alphabetically by path (k60): a dev host
# had 419, more than a model or a user can go through. `project` narrows them before the cap.
SUGGESTIONS_SHOWN = 25

# `start`'s warning for a session that sits on Claude Code's new-MCP-servers dialog (k26): servers
# added to the folder after start checked it (k68). A new start asks for them; no hand on the host.
MCP_DIALOG_WARNING = ("The session hangs at Claude Code's dialog \"new MCP servers found in this project\" "
                      "in the folder %s and cannot go on. Stop this session and start it again: the plugin "
                      "then asks for the new MCP servers.")

# `start`'s warning for a session whose Claude Code is not logged in on the host (k68).
NOT_LOGGED_IN_WARNING = ("Claude Code on %s is not logged in: the session cannot do anything. The user logs in there "
                         "once themselves (claude, then /login); after that, stop this session and start it again.")

# `start`'s error when the host refuses bypassPermissions until its disclaimer was accepted (k68).
BYPASS_DISCLAIMER_ERROR = ("Claude Code on %s starts in bypassPermissions mode only after its disclaimer was "
                           "accepted once by hand: the user runs claude --dangerously-skip-permissions there once in "
                           "the terminal themselves, accepts the disclaimer and ends it; then start again. The "
                           "plugin writes nothing for this. (%s)")

_MCP_CHOICES = ("enable", "disable")

# Home directory per host alias, for entries with a `~/` path (sessions report absolute cwds).
_homes: dict[str, str] = {}

_SHORT_ID = re.compile(r"[0-9a-f]{8}")
_NOT_NAME_CHAR = re.compile(r"[^A-Za-z0-9._-]+")

# Expected failures of the modules below: reported as `error` with their text.
_ERRORS = (RemoteError, RegistryError, SessionError, HookError, TranscriptError, ValueError,
           discovery.GitForWindowsMissing, discovery.LoginShellError, discovery.NativeClaudeMissing)


@dataclass(frozen=True)
class Deps:
    hermes: Any                         # HermesHost: state, current_session_key(), config(), spawn()
    registry_path: Path                 # HermesHost.registry_path
    remote: Callable[[str], Remote]     # host alias -> Remote


def remote_factory(hermes) -> Callable[[str], Remote]:
    """`Deps.remote` of the plugin: the Remote of a host alias, with the os and Git-Bash its registry
    record names (read anew on every call); a host not in the file is posix. The ssh setting is read
    per Remote too: Hermes saves a changed setting without reloading the plugin."""

    def make(alias: str) -> Remote:
        host = registry.load(hermes.registry_path).hosts.get(alias)
        if host is None:
            return Remote(host=alias, ssh=hermes.ssh_command())
        return Remote(host=alias, ssh=hermes.ssh_command(), os=host.os, bash=host.bash)

    return make


class _Done(Exception):
    """Ends an action early with this result."""

    def __init__(self, status: str, **fields):
        super().__init__(status)
        self.result = {"status": status, **fields}


def _rejected(text: str) -> _Done:
    return _Done("rejected", error=text)


def _not_found(text: str, **fields) -> _Done:
    return _Done("not_found", error=text, **fields)


# --- arguments -------------------------------------------------------------------------------


def _confirmed(args: dict) -> bool:
    return args.get("confirm") is True


def _approves(approved: str | None, description: str) -> bool:
    """Whether the user's yes in Hermes' dialog (`approved`, its text; None without one) covers what
    the action would do now, described as `description` (k50: the state at the dialog may be gone)."""
    return approved is not None and approved == confirm_gate.dialog_text(description)


def _text(args: dict, key: str, *, required: bool = True) -> str | None:
    value = args.get(key)
    if value is None or value == "":
        if required:
            raise _rejected("%s is missing" % key)
        return None
    if not isinstance(value, str):
        raise _rejected("%s must be text, not %r" % (key, value))
    return value


_ASK_THE_USER = "If there are no words of the user that the answer rests on: ask the user and invent nothing."


def _framed(args: dict, message: str, *, bases: tuple[str, ...] = provenance.BASES) -> str:
    """`message` framed with its basis (k69); `rejected`, telling Hermes to ask the user, when the
    basis is missing or not one of `bases`, or `user_said`/`interpreted` come without `user_words`."""
    basis, words = args.get("basis"), args.get("user_words")
    if not isinstance(basis, str) or basis not in bases:
        raise _rejected("basis %s; use one of %s (interpreted is the normal case, with the user's words as "
                        "user_words). %s" % ("is missing" if basis in (None, "") else "%r does not fit" % (basis,),
                                             list(bases), _ASK_THE_USER))
    if basis != "hermes" and (not isinstance(words, str) or not words.strip()):
        raise _rejected("basis %s needs user_words: the user's words verbatim (for interpreted the instruction you "
                        "rely on, usually their whole original task, not just the last turn; for user_said their "
                        "literal answer). %s" % (basis, _ASK_THE_USER))
    return provenance.framed(basis, words if isinstance(words, str) else None, message)


def _session_view(info: sessions.SessionInfo) -> dict:
    return {"id": info.id, "name": info.name, "state": info.state, "status": info.status,
            "cwd": info.cwd, "kind": info.kind, "waiting_for": info.waiting_for}


# --- resolving hosts, entries, sessions ------------------------------------------------------


def _known_host(reg: registry.Registry, alias: str) -> Host:
    host = reg.hosts.get(alias)
    if host is None:
        raise _not_found("Host %s is not known (claude_hosts list)" % alias)
    return host


def _temporary_entry(host: Host, path: str) -> Entry:
    """A folder without an entry (architecture 6.6): no description, never saved. On a Windows host
    the path is taken in any spelling and kept as `C:/...` (k77)."""
    if host.os == "windows":
        try:
            path = norm_windows(path)
        except ValueError as exc:
            raise _rejected("path: %s; use a Windows folder C:/... or ~/..." % exc) from None
        if not (path.startswith("~/") or path[1:3] == ":/"):
            raise _rejected("path %r must be a Windows folder C:/... or start with ~/" % path)
    elif not (path.startswith("/") or path.startswith("~/")):
        raise _rejected("path %r must be absolute or start with ~/" % path)
    name = _NOT_NAME_CHAR.sub("-", path.rstrip("/").rsplit("/", 1)[-1]).strip("-") or "session"
    return Entry(name=name, host=host.alias, path=path, description="")


def _place(args: dict, reg: registry.Registry) -> tuple[Host, Entry]:
    """`entry`, or `host` + `path`."""
    name = _text(args, "entry", required=False)
    if name is not None:
        entry = reg.entries.get(name)
        if entry is None:
            raise _not_found("Entry %s is not known (claude_hosts list)" % name)
        return reg.hosts[entry.host], entry
    alias, path = _text(args, "host", required=False), _text(args, "path", required=False)
    if alias is None or path is None:
        raise _rejected("give entry, or host and path")
    host = _known_host(reg, alias)
    return host, _temporary_entry(host, path)


def _choose(entry: Entry, own: list[sessions.SessionInfo], wanted: str | None) -> sessions.SessionInfo:
    """The session of `entry` to talk to. An exact id wins over a name (k9); an empty choice is
    no choice."""
    if not own:
        raise _Done("no_session", note="No session is running on %s for %s (%s)."
                    % (entry.host, entry.name, entry.path))
    if wanted:
        for info in own:
            if info.id == wanted:
                return info
        found = transcript.pick_target(entry, own, wanted)
        if found is None:
            raise _not_found("no session %r in the folder %s on %s" % (wanted, entry.path, entry.host),
                             sessions=[_session_view(s) for s in own])
        return found
    if len(own) > 1:
        raise _Done("ambiguous", error="Several sessions in the folder; pass session.",
                    sessions=[_session_view(s) for s in own])
    return own[0]


def _host_home(remote: Remote) -> str:
    """The host's home, asked once per host and process; a failure is not kept."""
    home = _homes.get(remote.host)
    if home is None:
        home = _homes[remote.host] = sessions.remote_home(remote)
    return home


def _home(remote: Remote, entries: list[Entry]) -> str | None:
    """The host's home when one of `entries` has a `~` path, else None. Asked once per host and
    process; a failure is not kept, so the next call asks again."""
    if not any(e.path == "~" or e.path.startswith("~/") for e in entries):
        return None
    return _host_home(remote)


def _target(args: dict, deps: Deps, reg: registry.Registry):
    """(host, entry, remote, session) for send, and for the actions of `_managed` given a place."""
    host, entry = _place(args, reg)
    remote = deps.remote(host.alias)
    listing = sessions.list_sessions(remote)
    others = [e for e in reg.entries.values() if e.host == host.alias]
    # an entry that is a worktree folder can take a session from `entry` (k59): its `~` counts too
    trees = [e for e in others if sessions.WORKTREES in e.path.casefold()]
    home = _home(remote, [entry, *trees])
    # Resolved now, never from a cache: a link that moved must not lead to the old folder's session (k156).
    real = sessions.real_folders(remote, [entry, *others]) if sessions.needs_real([entry], listing, home) else {}
    own = sessions.sessions_for(entry, listing, home, others, real or {})  # None (failed): the paths as text only
    return host, entry, remote, _choose(entry, own, _text(args, "session", required=False))


def _managed(args: dict, deps: Deps, *, look_up: bool) -> tuple[Host, Remote, str, sessions.SessionInfo | None]:
    """(host, remote, short id, the host's listing of it) for stop, remove, result, follow, unfollow and
    the page: `host` + `session`, or a place as for send. A bare short id is looked up in the listing
    only with `look_up`; the listing is None when the host does not list it or it was not looked up."""
    reg = registry.load(deps.registry_path)
    if args.get("entry") or args.get("path"):
        host, _entry, remote, info = _target(args, deps, reg)
        return host, remote, info.id, info
    host = _known_host(reg, _text(args, "host"))
    remote = deps.remote(host.alias)
    wanted = _text(args, "session")
    if _SHORT_ID.fullmatch(wanted) and not look_up:
        return host, remote, wanted, None
    for info in sessions.list_sessions(remote):  # the short id, a name or the session UUID
        if wanted in (info.id, info.name, info.session_id):
            return host, remote, info.id, info
    if _SHORT_ID.fullmatch(wanted):
        return host, remote, wanted, None
    raise _not_found("no session %r on %s" % (wanted, host.alias))


def _not_listed(remote: Remote, short_id: str) -> bool:
    """Whether the host's listing, read now, lacks the session; False when it cannot be read: then
    nothing is known (k58, k82)."""
    try:
        return all(info.id != short_id for info in sessions.list_sessions(remote))
    except Exception:
        log.warning("claude_code_sessions: listing the sessions on %s failed", remote.host, exc_info=True)
        return False


def _tracked_record(deps: Deps, host: Host, short_id: str) -> dict | None:
    """The watcher's record of a session on `host`, working or not: one Hermes started or one it
    follows (architecture §6.8). Which of the two it is comes from `watcher.tracking`."""
    return watcher._tracked(deps.hermes.state, host.alias).get(short_id)


def _refuse_other_conversation(args: dict, deps: Deps, host: Host, target: sessions.SessionInfo, nothing: str,
                               what: str) -> None:
    """`ambiguous` when `args` names a place without `session` and the only session there was started by Hermes
    for another conversation: it may be a later one than the one meant (send k75, stop k154)."""
    if _text(args, "session", required=False):
        return
    record = _tracked_record(deps, host, target.id) or {}
    origin = "" if record.get("followed") else record.get("origin")
    if origin and origin != deps.hermes.current_session_key():
        raise _Done("ambiguous", error="%s: the session running there was started by another conversation. Pass "
                    "session only when the user means this one, never for %s meant for an earlier session."
                    % (nothing, what), sessions=[_session_view(target)])


# --- claude_hosts ----------------------------------------------------------------------------


def _hosts_list(args: dict, deps: Deps) -> dict:
    reg = registry.load(deps.registry_path)
    return {"status": "ok",
            "hosts": [dataclasses.asdict(h) for h in reg.hosts.values()],
            "entries": [dataclasses.asdict(e) for e in reg.entries.values()]}


def _suggestions(found: list[discovery.ProjectCandidate], project: str | None) -> dict:
    """`suggestions` (at most SUGGESTIONS_SHOWN, by path in any case), `total` (the hits whose folder
    name holds `project`, any case; all without it) and, when some are left out, a `hint` on how to go on."""
    if project is not None:
        needle = project.casefold()
        found = [c for c in found if needle in c.path.rstrip("/").rsplit("/", 1)[-1].casefold()]
    found = sorted(found, key=lambda c: (c.path.casefold(), c.path))
    out: dict = {"suggestions": [{"path": c.path,
                                  "name": _NOT_NAME_CHAR.sub("-", c.path.rstrip("/").rsplit("/", 1)[-1]).strip("-"),
                                  "claude_md_head": c.claude_md_head} for c in found[:SUGGESTIONS_SHOWN]],
                 "total": len(found)}
    if len(found) > SUGGESTIONS_SHOWN:
        out["hint"] = ("%d more folders not shown; narrow them with claude_hosts scan and project (part of the "
                       "folder name). Folders below the search depth: with host + path in claude_sessions "
                       "start/send, or as an entry with path through accept_entries." % (len(found) - SUGGESTIONS_SHOWN))
    return out


def _skipped_roots(host: Host) -> dict:
    """`skipped_roots` for the search roots of a Windows host that are no Windows folder (a UNC root,
    k84), each with its reason; the scan leaves them out. Nothing when there is none."""
    if host.os != "windows":
        return {}
    skipped = []
    for root in host.search_roots:
        try:
            norm_windows(root)
        except ValueError as exc:
            skipped.append({"root": root, "reason": str(exc)})
    return {"skipped_roots": skipped} if skipped else {}


def _hosts_add(args: dict, deps: Deps, approved: str | None = None) -> dict:
    alias = _text(args, "host")
    registry._check_alias(alias)
    project = _text(args, "project", required=False)
    description = ("Take up host %s: check it over ssh, find the commands (claude, claude_with_*), put the hook "
                   "files under %s, test the messenger command, save the host, and suggest projects below the search "
                   "roots as entries (not saved). Only with confirm: true."
                   % (alias, permissions.HOOK_DIR))
    if not _approves(approved, description):
        return {"status": "confirm_needed", "host": alias, "description": description}
    reg = registry.load(deps.registry_path)  # a broken file stops here, before any ssh
    deadline = time.monotonic() + ADD_DEADLINE_S
    remote = dataclasses.replace(deps.remote(alias), deadline=deadline)
    step = "detecting the operating system"
    try:
        found = discovery.detect_os(remote)  # Windows: every later call goes through its Git-Bash
        remote = dataclasses.replace(remote, os=found.os, bash=found.bash)
        if found.os != "windows":
            step = "checking the login shell"
            discovery.check_login_shell(remote)  # k43: a bent command line stops here, nothing is saved
        step = "finding the commands (claude, claude_with_*)"
        commands = discovery.discover_commands(remote)
        if "claude" not in commands:
            return {"status": "error", "host": alias, "commands": commands,
                    "error": "Claude Code is missing on %s; installing it is not part of this tool." % alias}
        step = "putting the hook files there"
        permissions.install(remote)
    except RemoteError as exc:
        if exc.reason != "timeout" or time.monotonic() < deadline:
            raise
        raise _Done("error", host=alias, error="%s not taken up, nothing saved: the time limit of %s s for all steps "
                                               "ran out at: %s (%s)" % (alias, ADD_DEADLINE_S, step, exc)) from None
    old = reg.hosts.get(alias)
    host = Host(alias=alias,
                search_roots=list(old.search_roots) if old else list(DEFAULT_SEARCH_ROOTS),
                commands=commands,
                default_command=old.default_command if old and old.default_command in commands else "claude",
                messenger_command=old.messenger_command if old and old.messenger_command in commands else "claude",
                os=found.os, bash=found.bash)
    messenger_ok = discovery.probe_messenger(remote, host.messenger_command)
    probe_cut = not messenger_ok and time.monotonic() >= deadline
    registry.save_host(deps.registry_path, host)
    out = {"status": "ok", "host": dataclasses.asdict(host), "messenger_ok": messenger_ok}
    if not messenger_ok:
        out["warning"] = ("The messenger command %s does not answer on %s; messages to sessions there will fail."
                          % (host.messenger_command, alias))
        if probe_cut:
            out["warning"] += (" Uncertain: the time limit of %s s for all steps ran out during this check; calling "
                               "add again checks once more." % ADD_DEADLINE_S)
    try:
        out.update(_suggestions(discovery.scan_projects(remote, host.search_roots), project))
    except _ERRORS as exc:  # the host is saved; only the suggestions are missing
        out["suggestions"], out["scan_error"] = [], str(exc)
        if time.monotonic() >= deadline:
            out["scan_error"] = ("The project search was cut off, the time limit of %s s for all steps is up (%s). "
                                 "claude_hosts scan makes up for it." % (ADD_DEADLINE_S, exc))
    out.update(_skipped_roots(host))
    return out


def _hosts_scan(args: dict, deps: Deps) -> dict:
    host = _known_host(registry.load(deps.registry_path), _text(args, "host"))
    project = _text(args, "project", required=False)
    remote = dataclasses.replace(deps.remote(host.alias), deadline=time.monotonic() + ADD_DEADLINE_S)
    found = discovery.scan_projects(remote, host.search_roots)
    return {"status": "ok", "host": host.alias, **_suggestions(found, project), **_skipped_roots(host)}


_ENTRY_FIELDS = ("name", "host", "path", "description", "command", "permission_mode", "model")


def _entry_from(item: Any) -> Entry:
    if not isinstance(item, dict):
        raise ValueError("entry must be an object, not %r" % (item,))
    unknown = sorted(set(item) - set(_ENTRY_FIELDS))
    if unknown:
        raise ValueError("unknown fields %s" % unknown)
    missing = [k for k in ("name", "host", "path", "description") if not isinstance(item.get(k), str)]
    if missing:
        raise ValueError("fields missing: %s" % missing)
    return Entry(name=item["name"], host=item["host"], path=item["path"], description=item["description"],
                 command=item.get("command"), permission_mode=item.get("permission_mode") or "auto",
                 model=item.get("model"))


def _entry_line(item: Any, reg: registry.Registry) -> str:
    """One entry as the confirmation dialog names it (k50): name, host and path, the start settings
    that are set, and the entry of that name it replaces, with where that one points today."""
    if not isinstance(item, dict):
        return repr(item)
    line = "%s (%s:%s" % tuple(item.get(k) for k in ("name", "host", "path"))
    for field in ("permission_mode", "command", "model"):
        if item.get(field) not in (None, ""):
            line += ", %s %s" % (field, item[field])
    line += ")"
    old = reg.entries.get(item.get("name")) if isinstance(item.get("name"), str) else None
    if old is not None:
        line += " replaces the existing entry %s (%s:%s)" % (old.name, old.host, old.path)
    return line


def _hosts_accept(args: dict, deps: Deps, approved: str | None = None) -> dict:
    items = args.get("entries")
    if not isinstance(items, list) or not items:
        raise _rejected("entries is missing (a list of {name, host, path, description, ...})")
    reg = registry.load(deps.registry_path)
    description = ("Write these entries to the hosts file: %s. Only with confirm: true."
                   % "; ".join(_entry_line(item, reg) for item in items))
    if not _approves(approved, description):
        return {"status": "confirm_needed", "entries": items, "description": description}
    saved, rejected = [], []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else None
        try:
            entry = _entry_from(item)
            host = reg.hosts.get(entry.host)
            if host is not None and entry.command is not None and entry.command not in host.commands:
                raise ValueError("command %r is not on the allowed list of %s: %s"
                                 % (entry.command, host.alias, host.commands))
            registry.save_entry(deps.registry_path, entry)
        except (RegistryError, ValueError) as exc:
            rejected.append({"name": name, "error": str(exc)})
            continue
        saved.append(entry.name)
    out = {"status": "ok" if saved or not rejected else "rejected", "saved": saved, "rejected": rejected}
    if not saved and rejected:
        out["error"] = "No entry written."
    return out


# --- claude_sessions -------------------------------------------------------------------------


def _sessions_list(args: dict, deps: Deps) -> dict:
    """Every host's sessions from the overview (architecture 6.9): all hosts asked together, a host
    past its deadline an `error` row; an answer younger than 5 s is the page's too."""
    watcher.resume(deps.hermes, deps.remote)
    reg = registry.load(deps.registry_path)
    alias = None
    name = _text(args, "entry", required=False)
    if name is not None:
        if name not in reg.entries:
            raise _not_found("Entry %s is not known (claude_hosts list)" % name)
    else:
        alias = _text(args, "host", required=False)
        if alias is not None:
            _known_host(reg, alias)
    rows = []
    for answer in overview.for_deps(deps).hosts(host=alias, entry=name):
        if answer.error is not None:  # one host down must not hide the others
            rows.append({"host": answer.host, "error": "%s: %s" % (answer.host, answer.error)})
            continue
        rows.append({"host": answer.host, "sessions": [
            {**_session_view(info), "session_id": info.session_id, "entry": owner,
             "tracking": watcher.tracking(deps.hermes.state, answer.host, info.id)}
            for info, owner in answer.sessions]})
    return {"status": "ok", "hosts": rows}


def _status_rows(deps: Deps, alias: str, entry: str | None, wanted: str | None, only: set[str] | None,
                 deadline: float) -> list[dict]:
    """The rows of one host for `status`: of its sessions (those of `entry`; `wanted`: short id, name or UUID;
    `only`: these short ids)."""
    [listed] = overview.for_deps(deps).hosts(host=None if entry else alias, entry=entry)
    if listed.error is not None:
        raise SessionError(listed.error)
    found = [(info, owner) for info, owner in listed.sessions
             if (only is None or info.id in only)
             and (wanted is None or wanted in (info.id, info.name, info.session_id))]
    seen, failed = {}, "no transcript was found or read in time"
    if found:
        remote = dataclasses.replace(here.reading(deps.remote(alias)), deadline=deadline)
        infos = [info for info, _owner in found]
        try:
            seen = activity.read(remote, infos, {info.id for info in infos})
        except (RemoteError, TranscriptError) as exc:   # the listing is still an answer
            failed = str(exc)
    records = watcher._tracked(deps.hermes.state, alias)
    rows = []
    for info, owner in found:
        act, record = seen.get(info.id), records.get(info.id) or {}
        rows.append({
            "host": alias, "id": info.id, "name": info.name, "entry": owner or (record.get("entry") or {}).get("name"),
            "tracking": watcher.tracking(deps.hermes.state, alias, info.id), "state": info.state,
            "status": info.status, "waiting_for": info.waiting_for, "phase": act and act.phase,
            "last_line_s": act and act.age_s,
            "last_tool": {**act.last_tool, "running": act.last_running} if act and act.last_tool else None,
            "tools_running": act and act.tools_running, "errors": act and act.errors,
            "check_in": watcher.check_in_view(record), **({} if act else {"error": failed})})
    return rows


def _sessions_status(args: dict, deps: Deps) -> dict:
    """How sessions stand (architecture 6.13): the listing and the end of their transcripts, read only. Without
    arguments the sessions Hermes started or follows, else those of the entry, the host, or the one named. All hosts
    are asked together; one that does not answer in STATUS_DEADLINE_S is in `unreachable`."""
    if args.get("path"):
        raise _rejected("status takes entry, host or session, no path; host alone shows every session there")
    entry, alias, wanted = (_text(args, key, required=False) for key in ("entry", "host", "session"))
    watcher.resume(deps.hermes, deps.remote)
    reg = registry.load(deps.registry_path)
    tracked: dict[str, set[str]] | None = None
    if entry is not None:
        if entry not in reg.entries:
            raise _not_found("Entry %s is not known (claude_hosts list)" % entry)
        aliases = [reg.entries[entry].host]
    elif alias is not None:
        aliases = [_known_host(reg, alias).alias]
    elif wanted is not None:
        aliases = list(reg.hosts)
    else:
        tracked = {a: set(watcher._tracked(deps.hermes.state, a)) for a in reg.hosts}
        aliases = [a for a in reg.hosts if tracked[a]]
    deadline = time.monotonic() + STATUS_DEADLINE_S
    answers: dict[str, list[dict] | str] = {}   # rows, or why there are none
    asking = []
    for name in aliases:
        done = threading.Event()

        def ask(name=name, done=done) -> None:
            try:
                answers[name] = _status_rows(deps, name, entry, wanted, tracked and tracked[name], deadline)
            except Exception as exc:   # one host must not hide the others
                answers[name] = str(exc) or type(exc).__name__
            finally:
                done.set()

        overview._daemon(ask, "claude_code_sessions-status-%s" % name)   # keeps the caller's context
        asking.append(done)
    for done in asking:
        done.wait(max(0.0, deadline - time.monotonic()))
    got = {name: answers.get(name, "no answer within %g s" % STATUS_DEADLINE_S) for name in aliases}
    rows = [row for answer in got.values() if isinstance(answer, list) for row in answer]
    failed = [{"host": name, "error": answer} for name, answer in got.items() if isinstance(answer, str)]
    extra = {"unreachable": failed} if failed else {}
    if wanted is not None and not rows:
        raise _not_found("no session %r on %s" % (wanted, "the hosts that answered" if failed else
                                                  ", ".join(aliases) or "any host"), **extra)
    out = {"status": "ok", "sessions": rows, **extra}
    if not rows and not failed:
        out["note"] = ("No session that Hermes started or follows is listed; claude_sessions list shows all."
                       if tracked is not None else "No session is listed there.")
    return out


def _check_in_args(args: dict, *, cancel: bool = False) -> tuple[int | None, bool]:
    """`check_in` (minutes; 0 only with `cancel`; None: not given) and `check_in_repeat`."""
    minutes, repeat = args.get("check_in"), args.get("check_in_repeat")
    low, high = watcher.CHECK_IN_MINUTES
    if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int)
                                or not (low <= minutes <= high or cancel and minutes == 0)):
        raise _rejected("check_in must be a whole number of minutes from %d to %d%s, not %r"
                        % (low, high, ", or 0 to end it" if cancel else "", minutes))
    if repeat is not None and not isinstance(repeat, bool):
        raise _rejected("check_in_repeat must be true or false, not %r" % (repeat,))
    if repeat and not minutes:
        raise _rejected("check_in_repeat needs check_in, the minutes between two reports")
    return minutes, bool(repeat)


def _check_in(deps: Deps, host: Host, short_id: str, minutes: int, repeat: bool) -> dict:
    """Set the check-in of a tracked session for this conversation: `check_in` and the note about it."""
    view = watcher.set_check_in(deps.hermes.state, host.alias, short_id, minutes=minutes, repeat=repeat,
                                origin=deps.hermes.current_session_key())
    if view is None:
        return {"check_in": None, "note": "No check-in is set: Hermes no longer tracks this session."}
    return {"check_in": view, "note": "How it stands is reported here %s %d min%s, until it finishes."
                                      % ("every" if repeat else "in", minutes, " for 12 h" if repeat else "")}


def _norm(path: str) -> str:
    """One spelling per folder: `.`, `..`, doubled and trailing slashes resolved as text
    (posixpath.normpath), a leading `//` taken as `/` (k68)."""
    path = posixpath.normpath(path)
    return path[1:] if path.startswith("//") else path


def _home_or_above(folder: str, home: str, *, windows: bool) -> bool:
    """Whether `folder` (one spelling) is the home or a folder above it; on Windows without regard
    to case."""
    if windows:
        folder, home = folder.casefold(), home.casefold()
    under = folder if folder.endswith("/") else folder + "/"
    return folder == home or folder == "/" or home.startswith(under)


def _confirmed_servers(args: dict) -> list[str] | None:
    """The MCP servers the confirming call passes back (`mcp_servers`); None when it passes none."""
    value = args.get("mcp_servers")
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(n, str) for n in value):
        raise _rejected("mcp_servers must be a list of names, not %r" % (value,))
    return value


_LINK_TO = ", a link to the real folder "


def _start_description(host: str, folder: str, command: str, model: str | None, mode: str, trust: bool,
                       link_to: str | None, servers: list[str], mcp: str, changed: bool) -> str:
    # The command is always named: a claude_with_* starter sends the task to another provider (k98).
    # A link's real folder too, whatever the yes is for: the session runs there (k150).
    parts = ["Start a session on %s in the folder %s%s (command %s%s, mode %s)."
             % (host, folder, _LINK_TO + link_to if link_to else "", command,
                ", model %s" % model if model else "", mode)]
    if changed:
        parts.append("The waiting MCP servers are not the confirmed ones (mcp_servers); please ask again.")
    if mode == "bypassPermissions":
        parts.append("Start in bypassPermissions mode: the session asks nothing and runs every tool without "
                     "approval.")
    if trust:
        # The real folder is what gets trusted, so the yes has to name it (k149).
        parts.append("Claude Code on %s does not trust the folder %s yet. Trust means: the project's hooks, "
                     "settings and MCP servers may run. The plugin records the trust for exactly this folder."
                     % (host, link_to or folder))
    if servers:
        parts.append("The project brings MCP servers that are not approved yet: %s. %s"
                     % (", ".join(servers),
                        "They stay off (mcp: disable)." if mcp == "disable" else
                        "They start with the session; with mcp: \"disable\" they stay off."))
    parts.append("Only with confirm: true%s." % (" and mcp_servers: exactly this list" if servers else ""))
    return " ".join(parts)


def _sessions_start(args: dict, deps: Deps, approved: str | None = None) -> dict:
    prompt = _text(args, "prompt")
    minutes, repeat = _check_in_args(args)
    # Only for this start, never saved (k72); the entry field's rule, checked before anything runs.
    model = _text(args, "model", required=False)
    if model is not None and (model.startswith("-") or not registry._MODEL.fullmatch(model)):
        raise _rejected("model %r: only A-Z a-z 0-9 . _ : [ ] / -, and no - at the start" % model)
    reg = registry.load(deps.registry_path)
    host, entry = _place(args, reg)
    if claude_config.has_control(entry.path):
        raise _rejected("The path %r contains a control character; no session starts there." % entry.path)
    command = _text(args, "command", required=False) or entry.command or host.default_command
    if command not in host.commands:
        raise _rejected("command %r is not on the allowed list of %s: %s"
                        % (command, host.alias, host.commands))
    if host.os == "windows" and command != "claude":  # claude starts natively there (k77)
        raise _rejected("command %r is a wrapper: on the Windows host %s it is a Bash script and does not start "
                        "natively; only claude starts there." % (command, host.alias))
    mode = _text(args, "permission_mode", required=False) or entry.permission_mode or "auto"
    if mode not in PERMISSION_MODES:
        raise _rejected("permission_mode %r is none of %s" % (mode, list(PERMISSION_MODES)))
    mcp = _text(args, "mcp", required=False) or "enable"
    if mcp not in _MCP_CHOICES:
        raise _rejected("mcp %r is none of %s" % (mcp, list(_MCP_CHOICES)))
    confirmed_servers = _confirmed_servers(args)
    remote = deps.remote(host.alias)
    # The folder in one spelling, a `~` path expanded with the host's home first: the trust key, the
    # folder asked about, shown and started in (k68). On Windows `C:/...` (k77), and the home check
    # ignores case as NTFS does.
    norm = norm_windows if host.os == "windows" else _norm
    home = norm(_host_home(remote))
    folder = norm(home.rstrip("/") + entry.path[1:] if entry.path == "~" or entry.path.startswith("~/")
                  else entry.path)
    home_error = ("%s on %s is the home directory or a folder above it: Claude Code never trusts it permanently, so "
                  "no session starts there. Choose a project folder inside the home directory."
                  % (folder, host.alias))
    if _home_or_above(folder, home, windows=host.os == "windows"):
        raise _rejected(home_error)
    entry = dataclasses.replace(entry, path=folder, model=model or entry.model)
    try:
        trusted, real = claude_config.check_trust(remote, folder)
    except claude_config.HomeFolderError:  # a link to it
        raise _rejected(home_error) from None
    link_to = None if claude_config.same_folder(real, folder, windows=host.os == "windows") else real
    # From here on everything goes to the real folder, so a link that moves meanwhile changes nothing (k152).
    # Claude Code reports that folder as the session's cwd either way (seen with 2.1.356).
    work = link_to or folder
    pending = claude_config.pending_mcp_servers(remote, work)
    # The yes covers what the dialog showed: the same command, model, mode, real folder, trust and waiting
    # servers now (k50); the confirming call names the servers it was shown (any order).
    def describe(changed: bool) -> str:
        return _start_description(host.alias, folder, command, entry.model, mode, not trusted, link_to,
                                  pending, mcp, changed)

    needs_yes = mode == "bypassPermissions" or not trusted or bool(pending)
    covered = _approves(approved, describe(False)) or _approves(approved, describe(True))
    changed = bool(approved) and set(confirmed_servers or []) != set(pending)
    # With a link now or in the dialog, a yes to another text never starts, even where a start needs none
    # now: the user may have been shown another real folder (k150).
    linked = bool(approved) and (link_to is not None or _LINK_TO in approved)
    # A confirmed call without a mark ("", the yes came too late) always asks again (k152).
    if ((needs_yes or linked) and not covered) or changed or approved == "":
        return {"status": "confirm_needed", "host": host.alias, "path": folder, "permission_mode": mode,
                "trust": not trusted, "mcp_servers": pending, "description": describe(changed)}
    hook_settings = permissions.install(remote)
    if not trusted:
        claude_config.trust_folder(remote, work, expect=real)
    if pending:
        claude_config.record_mcp_choice(remote, work, pending if mcp == "enable" else [],
                                        pending if mcp == "disable" else [])
    name = sessions.new_session_name(entry.name)

    def start() -> str:
        # The session learns the provenance frame once, in its system prompt; the prompt only points
        # there, and the watcher keeps the user's prompt (k69).
        return sessions.start(remote, dataclasses.replace(entry, path=work), provenance.with_start_note(prompt),
                              command=command, permission_mode=mode, name=name, hook_settings=hook_settings,
                              append_system_prompt=provenance.SYSTEM_NOTE)

    try:
        try:
            short_id = start()
        except sessions.StartError as exc:
            if exc.kind != "untrusted" or trusted:
                raise
            # A Claude Code process wrote its older copy of ~/.claude.json over ours: once more.
            claude_config.trust_folder(remote, work, expect=real)
            short_id = start()
    except sessions.StartError as exc:
        if exc.kind == "bypass_disclaimer":
            raise _Done("error", error=BYPASS_DISCLAIMER_ERROR % (host.alias, exc)) from None
        if exc.kind == "untrusted":
            raise _Done("error", error="Claude Code on %s still does not trust the folder %s%s: %s"
                                       % (host.alias, folder, "" if trusted else
                                          ", although the trust is recorded", exc)) from None
        raise
    # A session can die before its init although `claude --bg` printed its id (k82, a missing settings file).
    # Dead means: its logs are unreadable or name that file, and the host does not list it.
    try:
        logs = sessions.read_logs(remote, short_id)
        said = sessions.settings_missing(logs)
    except Exception as exc:  # unreadable logs alone do not make a started session an error
        log.warning("claude_code_sessions: reading the logs of %s on %s failed", short_id, host.alias,
                    exc_info=True)
        logs, said = "", str(exc)
    if said is not None and _not_listed(remote, short_id):
        return {"status": "error", "id": short_id, "name": name, "host": host.alias, "path": entry.path,
                "error": "The session %s on %s died right after the start, the host no longer lists it; the task is "
                         "not running. From its logs: %s" % (short_id, host.alias, said)}
    # Tracked only now, so that no dead session has to be taken back from a running watcher. Nothing is lost
    # meanwhile: the watcher leaves a request of an unknown session in the spool, where its hook waits up to
    # 600 s (k46), and a session that has finished by now is still reported.
    watcher.track(deps.hermes.state, host.alias, short_id, entry=entry, task=prompt,
                  origin=deps.hermes.current_session_key())
    check_in = _check_in(deps, host, short_id, minutes, repeat) if minutes else {}
    watcher.ensure(deps.hermes, remote)
    out = {"status": "ok", "id": short_id, "name": name, "host": host.alias, "path": entry.path,
           "command": command, "permission_mode": mode, "model": entry.model, **check_in}
    # A dialog drawn later than the logs were read is reported by the watcher (architecture 6.1).
    if sessions.not_logged_in(logs):
        out["warning"] = NOT_LOGGED_IN_WARNING % host.alias
    elif sessions.looks_stuck_on_mcp_dialog(logs):
        out["warning"] = MCP_DIALOG_WARNING % entry.path
    return out


def _answer_gate(args: dict, deps: Deps, host: Host, target: sessions.SessionInfo) -> bool:
    """The gate over a declared basis (k64), from the answered marker and the listing `send` just read;
    True when the target asks (then a delivered send sets the marker). A session that asks again while
    the marker stands takes only `user_said`: Hermes' own answer did not settle it. A listing that shows
    the target finished a turn without a question clears the marker."""
    state = deps.hermes.state
    if watcher._finished(target):
        watcher.clear_answered(state, host.alias, [target.id])
        return False
    if not watcher._asks(target):
        return False
    if args.get("basis") != "user_said" and watcher.answered(state, host.alias, target.id):
        raise _rejected("The session %s asks again after your answer: do not answer it yourself once more, put its "
                        "question to the user. Send only with basis user_said and their literal answer as "
                        "user_words. Nothing sent." % target.id)
    return True


def _sessions_send(args: dict, deps: Deps) -> dict:
    message = _framed(args, _text(args, "message"))
    reg = registry.load(deps.registry_path)
    host, entry, remote, target = _target(args, deps, reg)
    _refuse_other_conversation(args, deps, host, target, "Nothing sent", "a message")
    return _deliver(args, deps, reg.settings, host, remote, target, message, adopt=True)


def _deliver(args: dict, deps: Deps, settings: registry.Settings, host: Host, remote: Remote,
             target: sessions.SessionInfo, message: str, *, adopt: bool) -> dict:
    """Send the framed `message` to `target` through a messenger and wait for its reply (architecture 6.3).
    A messenger still waiting when the wait ends is handed to the watcher with `adopt` (the tool: the
    reply goes to the conversation), unless the host no longer lists the target (k58): then it is closed
    and the answer says so; without `adopt` (the page, which has no conversation) it is closed, the
    answer is what closing yields (replied, sent only when the send is confirmed, unknown when the messenger
    did not finish its turn, else not_sent), and a late reply is read in the transcript (6.9)."""
    asking = _answer_gate(args, deps, host, target)
    if not target.name:
        return {"status": "error", "error": "Session %s on %s has no name; it cannot be reached."
                % (target.id, host.alias)}
    handle = messenger.start_delivery(remote, target.name, message, command=host.messenger_command,
                                      timeout_s=settings.messenger_timeout_s)
    adopted = False
    try:
        delivery = handle.wait(min(settings.reply_wait_s, REPLY_WAIT_CAP_S))
        gone = delivery is None and adopt and _not_listed(remote, target.id)
        if delivery is None and (gone or not adopt):
            delivery = handle.close()  # never `sent` on suspicion (6.3)
        if asking and (delivery is None or delivery.sent or delivery.unknown or delivery.reply is not None):
            watcher.mark_answered(deps.hermes.state, host.alias, target.id)
        where = {"host": host.alias, "id": target.id, "name": target.name}
        if delivery is None:
            watcher.adopt(deps.hermes, handle, host=host.alias, target_session_id=target.id,
                          origin=deps.hermes.current_session_key())
            adopted = True
            watcher.ensure(deps.hermes, remote)
            return {"status": "sent", **where,
                    "note": "Sent; the reply comes into this conversation or into claude_inbox list."}
        if delivery.reply is not None:
            done = {"status": "replied", **where, "reply": delivery.reply.body}
            if delivery.error:
                done["note"] = "Reply received; the messenger also reported: %s" % delivery.error
            return done
        if not delivery.sent:
            error = delivery.error or "sending not confirmed"
            if gone:
                error = "The session no longer runs on %s (no longer listed): %s" % (host.alias, error)
            if delivery.unknown:
                return {"status": "unknown", **where, "error": error,
                        "note": "It may have arrived. Do not send it again blindly: %s first."
                                % ("read claude_sessions result (or ask the user)" if adopt else
                                   "check the conversation")}
            return {"status": "not_sent", **where, "error": error}
        if gone:
            return {"status": "sent", **where,
                    "note": "Sent, but the session no longer runs on %s (no longer listed): no reply "
                            "will come%s." % (host.alias, "; the messenger reported: %s" % delivery.error
                                                  if delivery.error else "")}
        return {"status": "sent", **where,
                "note": "Sent, no reply within the time limit (%s). %s"
                        % (delivery.error or "session idle",
                           "Read it later with result." if adopt else "It will be in the transcript later.")}
    finally:
        if not adopted:
            handle.close()


def _search_args(args: dict) -> dict:
    """The filters of `result` as `transcript.search` takes them; empty without any (k136)."""
    found: dict[str, Any] = {}
    grep, kind, since = (_text(args, key, required=False) for key in ("grep", "kind", "since"))
    if grep is not None:
        found["grep"] = grep
    if kind is not None:
        if kind not in transcript.SEARCH_KINDS:
            raise _rejected("kind %r is unknown; use one of %s" % (kind, list(transcript.SEARCH_KINDS)))
        found["kind"] = kind
    if since is not None:
        try:
            when = datetime.fromisoformat(since)
        except ValueError:
            when = None
        if when is None or when.tzinfo is None:  # no zone: the user's, the host's or UTC? never guessed
            raise _rejected("since must be an ISO 8601 time with its zone, such as 2026-12-23T10:00:00+01:00 or "
                            "2026-12-23T09:00:00Z, not %r" % since)
        found["since"] = when
    for key, name in (("tail", "limit"), ("offset", "offset")):
        value = args.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise _rejected("%s must be a positive number, not %r" % (key, value))
        found[name] = value
    return found


def _sessions_result(args: dict, deps: Deps) -> dict:
    if not (args.get("entry") or args.get("path") or (args.get("host") and args.get("session"))):
        raise _rejected("give entry, host + path or host + session")
    search = _search_args(args)
    host, remote, short_id, target = _managed(args, deps, look_up=True)
    if target is None:
        raise _not_found("no session %r on %s" % (short_id, host.alias))
    found = {"status": "ok", "host": host.alias, "id": target.id, "name": target.name}
    if not search:
        return {**found, "replies": transcript.read_result(remote, target)}
    try:
        return {**found, **transcript.search(remote, target, **search)}
    except transcript.PatternError as exc:
        raise _rejected(str(exc)) from None


def _session_line(host: str, short_id: str, name: str | None, cwd: str | None) -> str:
    """A session as the confirmation dialog names it (k50)."""
    return "%s%s on %s%s" % (short_id, " (%s)" % name if name else "", host, " in %s" % cwd if cwd else "")


def _drop_waiting(deps: Deps, host: Host, remote: Remote, short_id: str, info: sessions.SessionInfo | None,
                  record: dict | None) -> None:
    """After a stop or remove that worked: the session's open doubts leave the inbox and its waiting
    requests the spool, where their hook died with it (k81). A failure here is a log line, never an error
    of the stop, and a host that hangs now holds its answer up for CLEANUP_WAIT_S at most (k146)."""
    session_id = (info.session_id if info else None) or (record or {}).get("session_id")
    done = threading.Event()

    def failed(exc: Exception) -> None:
        log.warning("claude_code_sessions: dropping the waiting requests of %s on %s failed: %s", short_id,
                    host.alias, watcher._one_line(exc, 300))

    def drop() -> None:
        try:
            try:
                permissions.drop(remote, session_id, short_id)
            finally:  # a watcher pass may have added a doubt since the first discard (k146)
                watcher.discard_doubts(deps.hermes.state, host.alias, short_id)
        except Exception as exc:
            failed(exc)
        finally:
            done.set()

    try:
        watcher.discard_doubts(deps.hermes.state, host.alias, short_id)
        overview._daemon(drop, "claude_code_sessions-cleanup")  # keeps the caller's context
        done.wait(CLEANUP_WAIT_S)
    except Exception as exc:
        failed(exc)


def _sessions_stop(args: dict, deps: Deps, approved: str | None = None) -> dict:
    """A session Hermes started on that host is stopped right away, one it started for another conversation
    only when `session` names it (k154); any other one only with confirm, and only when the host lists
    it (k39)."""
    return _stop(args, deps, lambda description: _approves(approved, description))


def _stop(args: dict, deps: Deps, approves: Callable[[str], bool]) -> dict:
    """`_sessions_stop`, with `approves(description)` saying whether the yes for a session Hermes did not
    start covers what the dialog named: Hermes' approval for the tool (k50), the page's own dialog for the
    page (architecture 6.9)."""
    host, remote, short_id, info = _managed(args, deps, look_up=False)
    if info is not None:  # found by its place
        _refuse_other_conversation(args, deps, host, info, "Nothing stopped", "a stop")
    if watcher.tracking(deps.hermes.state, host.alias, short_id) != "own":  # a followed one too (6.8)
        if info is None:
            info = next((i for i in sessions.list_sessions(remote) if i.id == short_id), None)
        if info is None:
            raise _not_found("no session %r on %s" % (short_id, host.alias))
        description = ("Stop session %s. Hermes did not start it. claude stop ends it; the conversation stays. Only "
                       "with confirm: true."
                       % _session_line(host.alias, short_id, info.name, info.cwd))
        if not approves(description):  # the session the dialog named, not one the handle points at now
            return {"status": "confirm_needed", "host": host.alias, "id": short_id, "name": info.name,
                    "cwd": info.cwd, "description": description}
    record = _tracked_record(deps, host, short_id)
    if info is None and not (record or {}).get("session_id"):  # stopped before the watcher listed it
        try:  # its UUID, for _drop_waiting; afterwards the host no longer lists it
            info = next((i for i in sessions.list_sessions(remote) if i.id == short_id), None)
        except Exception as exc:
            log.warning("claude_code_sessions: listing the sessions on %s failed: %s", host.alias,
                        watcher._one_line(exc, 300))
    sessions.stop(remote, short_id)
    _drop_waiting(deps, host, remote, short_id, info, record)
    return {"status": "ok", "host": host.alias, "id": short_id,
            "note": "Stopped; the conversation stays, claude --resume continues it."}


def _sessions_remove(args: dict, deps: Deps, approved: str | None = None) -> dict:
    """Always asks first, naming the session: from the listing, else from Hermes' record of it
    (a stopped session is no longer listed, k27), else by its id alone. The confirmed call looks it
    up the same way and acts only on the session the dialog named (k50)."""
    host, remote, short_id, info = _managed(args, deps, look_up=True)
    record = _tracked_record(deps, host, short_id)
    if info is not None:
        name, cwd = info.name, info.cwd
    else:
        name, cwd = None, (record["entry"]["path"] if record else None)
    description = ("Remove session %s. claude rm removes the session and also its worktree when that is safe. Only "
                   "with confirm: true." % _session_line(host.alias, short_id, name, cwd))
    if not _approves(approved, description):
        return {"status": "confirm_needed", "host": host.alias, "id": short_id, "name": name, "cwd": cwd,
                "description": description}
    sessions.remove(remote, short_id)
    _drop_waiting(deps, host, remote, short_id, info, record)
    return {"status": "ok", "host": host.alias, "id": short_id}


def _follow_entry(args: dict, reg: registry.Registry, host: Host, info: sessions.SessionInfo) -> Entry:
    """The entry a followed session is reported under (architecture 6.8): the `entry` named, else the
    host's entry it belongs to (`sessions.owner`), else its folder as a temporary entry that is never
    saved (6.6). A `~` entry matches only with the home this process already knows: following asks the
    host nothing but its listing."""
    named = reg.entries.get(_text(args, "entry", required=False) or "")
    if named is not None:
        return named
    found = sessions.owner([e for e in reg.entries.values() if e.host == host.alias], info, _homes.get(host.alias))
    if found is not None:
        return found
    try:
        return _temporary_entry(host, info.cwd or "")
    except _Done:  # no folder, or one in a spelling start would refuse: named after the session
        name = _NOT_NAME_CHAR.sub("-", info.name or info.id).strip("-") or "session"
        return Entry(name=name, host=host.alias, path=info.cwd or "", description="")


def _sessions_follow(args: dict, deps: Deps) -> dict:
    """Follow a session Hermes did not start: its finish, questions and hangs are reported to this
    conversation; its permissions stay with its starter (architecture 6.8). No yes needed: nothing on
    the session changes. `check_in` also works on one Hermes started, which stays its own; 0 only ends it (k137)."""
    minutes, repeat = _check_in_args(args, cancel=True)
    host, remote, short_id, info = _managed(args, deps, look_up=True)
    if info is None:
        raise _not_found("no session %r on %s" % (short_id, host.alias))
    state = deps.hermes.state
    where = {"host": host.alias, "id": info.id, "name": info.name}
    if minutes == 0:
        ended = watcher.cancel_check_in(state, host.alias, info.id)
        return {"status": "ok", **where, "tracking": watcher.tracking(state, host.alias, info.id),
                "note": "No more check-ins; its other reports go on." if ended else
                        "This session had no check-in; nothing changed."}
    own = watcher.tracking(state, host.alias, info.id) == "own"
    if own and not minutes:
        return {"status": "ok", **where, "tracking": "own",
                "note": "This Hermes started this session: its finish, its questions and its permission requests "
                        "already come here. Nothing changed."}
    if watcher._finished(info):
        raise _rejected("Session %s on %s has already finished (%s): no report would come any more. Read its last "
                        "replies with claude_sessions result." % (info.id, host.alias, info.state or info.status))
    if own:
        check_in = _check_in(deps, host, info.id, minutes, repeat)
        watcher.ensure(deps.hermes, remote)
        return {"status": "ok", **where, "tracking": "own", **check_in}
    entry = _follow_entry(args, registry.load(deps.registry_path), host, info)
    how = watcher.follow(state, host.alias, info.id, entry=entry, session_id=info.session_id,
                         origin=deps.hermes.current_session_key())
    if how == "own":  # started by this Hermes meanwhile
        return {"status": "ok", **where, "tracking": "own", "note": "This Hermes started this session."}
    check_in = _check_in(deps, host, info.id, minutes, repeat) if minutes else {}
    watcher.ensure(deps.hermes, remote)
    note = ("Was already followed; its reports go to this conversation from now on." if how == "updated" else
            "Followed: its finish, a question in plain text and a hang come to this conversation (otherwise to "
            "claude_inbox list). Its permission requests stay with whoever started it; Hermes does not answer them.")
    if check_in:
        note = "%s %s" % (note, check_in.pop("note"))
    return {"status": "ok", **where, "tracking": "followed", **check_in, "note": note}


def _sessions_unfollow(args: dict, deps: Deps) -> dict:
    """Stop reporting on a followed session; the session itself goes on, the open events stay (6.8)."""
    host, _remote, short_id, info = _managed(args, deps, look_up=False)
    where = {"host": host.alias, "id": short_id, "name": info.name if info else None}
    how = watcher.unfollow(deps.hermes.state, host.alias, short_id)
    if how == "own":
        raise _rejected("This Hermes started session %s on %s: it cannot be unfollowed, its permission requests "
                        "belong here and would otherwise stay unanswered. To end it: claude_sessions stop."
                        % (short_id, host.alias))
    if how == "not_followed":
        return {"status": "ok", **where, "tracking": "foreign",
                "note": "This session is not followed; nothing changed."}
    return {"status": "ok", **where, "tracking": "foreign",
            "note": "Unfollowed: no more reports; the session goes on, open events stay."}



def _sessions_open(args: dict, deps: Deps) -> dict:
    project = _text(args, "project")
    discovery.find_project([], project)  # checks the name (ValueError) before any ssh
    reg = registry.load(deps.registry_path)
    matches, errors = [], []
    deadline = time.monotonic() + ADD_DEADLINE_S  # over all hosts: one it cuts or leaves out is an error (k140)
    for host in reg.hosts.values():
        try:
            remote = dataclasses.replace(deps.remote(host.alias), deadline=deadline)
            found = discovery.find_project([(host, remote)], project)
        except Exception as exc:  # one host down must not hide the others
            errors.append({"host": host.alias, "error": "%s: %s" % (host.alias, exc)})
            continue
        matches.extend({"host": alias, "path": path} for alias, path in found)
    extra = {"errors": errors} if errors else {}
    if not matches:
        return {"status": "not_found", "error": "No folder %s with a CLAUDE.md below the search roots." % project,
                **extra}
    if len(matches) > 1:
        return {"status": "ambiguous", "error": "Several matches; choose host and path.",
                "matches": matches, **extra}
    return {"status": "ok", **matches[0], **extra}


# --- claude_inbox ----------------------------------------------------------------------------


def _inbox_list(args: dict, deps: Deps) -> dict:
    """All open events; afterwards only the doubts stay (they wait for `answer`)."""
    watcher.resume(deps.hermes, deps.remote)
    events = watcher.inbox(deps.hermes.state)
    read = [ev["id"] for ev in events if ev.get("kind") != "doubt"]
    if read:
        watcher.discard(deps.hermes.state, read)
    return {"status": "ok", "events": events}


def _inbox_permissions(args: dict, deps: Deps) -> dict:
    limit = args.get("limit", DECISIONS_SHOWN)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise _rejected("limit must be a positive number, not %r" % (limit,))
    return {"status": "ok", "decisions": judge.decisions(deps.hermes.state)[-limit:]}


def _answerable_here(state, doubt: dict) -> bool:
    """Whether this Hermes may answer the permission request `doubt`: only one of a session it started
    (k46; a followed session's stays with its starter, 6.8)."""
    return watcher.tracking(state, doubt.get("host") or "", doubt.get("session") or "") == "own"


def _inbox_answer(args: dict, deps: Deps) -> dict:
    wanted = _text(args, "id")
    decision = _text(args, "decision")
    if decision not in ("allow", "deny"):
        raise _rejected("decision must be allow or deny, not %r" % decision)
    message = _text(args, "message", required=False) or ""
    # A permission answer is consent: only the user's words carry it, never `hermes` (k69).
    framed = _framed(args, message or decision, bases=("user_said", "interpreted"))
    state = deps.hermes.state
    doubt = next((ev for ev in watcher.inbox(state)
                  if ev.get("kind") == "doubt" and wanted in (ev.get("id"), ev.get("request_id"))), None)
    if doubt is None:
        raise _not_found("no open permission request %s (claude_inbox list)" % wanted)
    session = doubt.get("session") or ""
    if not _answerable_here(state, doubt):
        # k46: the request belongs to the Hermes that started the session (another Hermes, or this one
        # before the host stopped listing the session); a followed session's too (6.8). It can never be
        # answered here, so its doubt leaves the inbox.
        watcher.discard(state, [doubt["id"]])
        raise _rejected("The request %s belongs to the session %s, which this Hermes did not start on %s or no "
                        "longer tracks: another Hermes or someone by hand started it (a followed session included), "
                        "or the host no longer lists it. If it still waits, only the user can answer it in the "
                        "session itself (claude attach %s on %s), or the Hermes that started and tracks it. The "
                        "doubt was removed from the inbox: it can never be answered here."
                        % (doubt["request_id"], session or "?", doubt["host"], session or "<id>",
                           doubt["host"]))
    tool_name = doubt.get("tool_name", "")
    if decision == "allow" and tool_name == "AskUserQuestion":
        # k55: Claude Code ignores a hook's allow on AskUserQuestion; the session would block.
        raise _rejected("allow on AskUserQuestion (request %s) does not answer the question: Claude Code ignores it, "
                        "and the session would stay blocked. The user's answer goes as deny with the answer as "
                        "message. Nothing answered, the doubt stays open."
                        % doubt["request_id"])
    remote = deps.remote(doubt["host"])
    try:
        updated_input = None
        if decision == "allow" and tool_name == "ExitPlanMode":
            # k55: Claude Code ignores this allow without the whole tool input as updatedInput. It is
            # read from the spool, which holds exactly what the hook waits on, not from the event.
            waiting = next((r for r in permissions.pending(remote) if r.id == doubt["request_id"]), None)
            if waiting is None:
                raise NotPending(doubt["host"], doubt["request_id"])
            updated_input = waiting.tool_input
        permissions.answer(remote, doubt["request_id"], decision, framed, updated_input=updated_input)
    except NotPending:
        watcher.discard(state, [doubt["id"]])
        attach = "claude attach %s on %s" % (session, doubt["host"]) if session else \
            "claude attach with its id on %s" % doubt["host"]
        return {"status": "not_pending", "id": doubt["id"],
                "note": "The request no longer waits (answered, or the permission hook gave up after at most 600 s). "
                        "If the session still waits at its own permission prompt: %s." % attach}
    request = PermissionRequest(id=doubt["request_id"], session_id=doubt.get("session", ""), cwd="",
                                tool_name=doubt.get("tool_name", ""), tool_input=doubt.get("tool_input") or {},
                                suggestions=[])
    with watcher._lock:  # the watcher logs its own decisions under this lock
        judge.log_decision(state, request, judge.Verdict(decision, message or "decided by the maintainer"),
                           by="maintainer")
    watcher.discard(state, [doubt["id"]])
    out = {"status": "ok", "id": doubt["id"], "decision": decision}
    if decision == "allow" and message:  # Claude Code takes a hook's `message` with a deny only (k71)
        out["note"] = ("Allowed, but the message did not reach the session: an allow carries no message. If the "
                       "session should get it, send it with claude_sessions send.")
    return out


# --- dispatch --------------------------------------------------------------------------------


# Actions after which a listing may show something else: the next `list` (and the page) asks the
# hosts anew instead of reusing the overview's answer (architecture 6.9).
_CHANGES_LISTING = {("claude_hosts", "add"), ("claude_hosts", "accept_entries"), ("claude_sessions", "start"),
                    ("claude_sessions", "send"), ("claude_sessions", "stop"), ("claude_sessions", "remove"),
                    ("claude_sessions", "follow"), ("claude_sessions", "unfollow"), ("claude_inbox", "answer")}

_ACTIONS: dict[str, dict[str, Callable[..., dict]]] = {
    "claude_hosts": {"list": _hosts_list, "add": _hosts_add, "scan": _hosts_scan,
                     "accept_entries": _hosts_accept},
    "claude_sessions": {"list": _sessions_list, "status": _sessions_status, "start": _sessions_start,
                        "send": _sessions_send, "result": _sessions_result, "stop": _sessions_stop,
                        "remove": _sessions_remove, "open": _sessions_open, "follow": _sessions_follow,
                        "unfollow": _sessions_unfollow},
    "claude_inbox": {"list": _inbox_list, "permissions": _inbox_permissions, "answer": _inbox_answer},
}


def _outcome(act: Callable[[], dict], what: str) -> dict:
    """`act()`'s result; an early end, an expected failure or a bug as a result too, never an exception."""
    try:
        return act()
    except _Done as done:
        return done.result
    except _ERRORS as exc:
        return {"status": "error", "error": str(exc)}
    except Exception as exc:  # a bug must still come back as a result, never as an exception
        log.exception("claude_code_sessions: %s failed", what)
        return {"status": "error", "error": "%s: %s" % (type(exc).__name__, exc)}


def _run(tool: str, args: Any, deps: Deps, session_id: str = "") -> str:
    actions = _ACTIONS[tool]
    args = args if isinstance(args, dict) else {}
    action = args.get("action")

    def act() -> dict:
        if action not in actions:
            raise _rejected("%s: action %s; use one of %s" % (
                tool, "is missing" if action in (None, "") else "%r is unknown" % (action,), sorted(actions)))
        if not confirm_gate.gated(tool, args):
            return actions[action](args, deps)
        # k50: `confirm: true` counts only with the mark Hermes' approval left for exactly this call,
        # and the action acts only when the dialog's text (`approved`) still describes what it would
        # do; otherwise it describes anew, or does what needs no yes. `approved` is "" for a confirmed
        # call without a mark: no text matches it, and `start` then always describes (k152).
        approved = (confirm_gate.take_mark(session_id, tool, args) or "") if _confirmed(args) else None
        result = actions[action]({k: v for k, v in args.items() if k != "confirm"}, deps, approved=approved)
        if result.get("status") == "confirm_needed":
            result["description"] = confirm_gate.dialog_text(result["description"])
            confirm_gate.store_preview(session_id, tool, args, result["description"])
        return result

    result = _outcome(act, "%s %s" % (tool, action))
    if (tool, action) in _CHANGES_LISTING:  # also after a failure: it may have changed something
        overview.for_deps(deps).invalidate()
    return json.dumps(result, ensure_ascii=False, default=str)


def claude_hosts(args: dict, deps: Deps, session_id: str = "") -> str:
    return _run("claude_hosts", args, deps, session_id)


def claude_sessions(args: dict, deps: Deps, session_id: str = "") -> str:
    return _run("claude_sessions", args, deps, session_id)


def claude_inbox(args: dict, deps: Deps, session_id: str = "") -> str:
    return _run("claude_inbox", args, deps, session_id)


# --- the Sessions page (architecture 6.9 "Darin arbeiten", k109) -------------------------------
#
# What the page's routes run (`dashboard/plugin_api.py`), over the same code as the tools. The human on
# the page acts directly: what they type is their word (basis `user_said`, k69), and their click in the
# page's own dialog is the yes for a stop and an allow (the route takes only `confirm: true`); the k50
# gate is for the model and is not asked here. `deps.hermes` is a `PageHost`: state, no conversation
# and no `spawn`, so nothing is handed to the watcher. Each returns the result dict of the tool; the
# route invalidates the overview.

_PERMISSION_FIELDS = ("id", "request_id", "host", "session", "tool_name", "tool_input", "reason")


def page_send(deps: Deps, host: str, session: str, text: str) -> dict:
    """`claude_sessions send` of `text` to the session `session` (short id, name or UUID) the host lists,
    with `text` as the user's own words; a reply not in by the end of the wait is read in the transcript."""
    args = {"host": host, "session": session, "message": text, "basis": "user_said", "user_words": text}

    def act() -> dict:
        message = _framed(args, text)
        known, remote, _short_id, target = _managed(args, deps, look_up=True)
        if target is None:
            raise _not_found("no session %r on %s" % (session, known.alias))
        return _deliver(args, deps, registry.load(deps.registry_path).settings, known, remote, target, message,
                        adopt=False)

    return _outcome(act, "page send")


def page_stop(deps: Deps, host: str, session: str) -> dict:
    """`claude_sessions stop` of the session `session` on `host`, whoever started it: the page's dialog
    named it and the human said yes there."""
    return _outcome(lambda: _stop({"host": host, "session": session}, deps, lambda _description: True), "page stop")


def page_permissions(deps: Deps) -> dict:
    """The open permission requests this Hermes may answer (of sessions it started, k46): read only, no
    ssh, nothing leaves the inbox."""
    def act() -> dict:
        state = deps.hermes.state
        return {"status": "ok",
                "permissions": [{k: ev.get(k) for k in _PERMISSION_FIELDS} for ev in watcher.inbox(state)
                                if ev.get("kind") == "doubt" and _answerable_here(state, ev)]}

    return _outcome(act, "page permissions")


def page_answer(deps: Deps, request_id: str, decision: str, message: str | None) -> dict:
    """`claude_inbox answer` of the request `request_id` (or its event id) with the human's decision and
    the message they typed, as their own words; without a message their words are the decision."""
    args = {"id": request_id, "decision": decision, "message": message, "basis": "user_said",
            "user_words": message or decision}
    return _outcome(lambda: _inbox_answer(args, deps), "page answer")


# --- schemas ---------------------------------------------------------------------------------


def _schema(name: str, description: str, actions: list[str], properties: dict) -> dict:
    return {"name": name, "description": description,
            "parameters": {"type": "object",
                           "properties": {"action": {"type": "string", "enum": actions}, **properties},
                           "required": ["action"]}}


_STR = {"type": "string"}
_CONFIRM = {"type": "boolean",
            "description": "true only on the call after its confirm_needed, with the same arguments; Hermes "
                           "then asks the user in its approval dialog"}
_PLACE = {
    "entry": {"type": "string", "description": "entry name (claude_hosts list)"},
    "host": {"type": "string", "description": "host alias"},
    "path": {"type": "string", "description": "absolute folder on the host, for a folder without an entry"},
}

_BASIS = {
    "basis": {"type": "string", "enum": list(provenance.BASES),
              "description": "send, answer: interpreted (normal: user_words is the user instruction you "
                             "rely on), user_said (the user's literal answer), hermes (plain information, never "
                             "consent; not for answer)"},
    "user_words": {"type": "string",
                   "description": "send, answer: the user instruction Hermes relies on, verbatim: normally "
                                  "the user's whole original task, not just the last turn (user_said: their "
                                  "literal answer)"},
}

SCHEMAS: dict[str, dict] = {
    "claude_hosts": _schema(
        "claude_hosts",
        "Claude Code hosts and entries (workplaces: host + folder + description) known to Hermes. "
        "list: hosts and entries. add: take up a new ssh host (needs confirm). scan: suggest "
        "folders with a CLAUDE.md as entries. add and scan suggest at most %d folders, with total and a "
        "hint when more were found; narrow them with project. accept_entries: save chosen entries "
        "(needs confirm). Without confirm: true, add and accept_entries only describe what they would do."
        % SUGGESTIONS_SHOWN,
        ["list", "add", "scan", "accept_entries"],
        {"host": {"type": "string", "description": "host alias (add, scan)"},
         "project": {"type": "string",
                     "description": "add, scan: suggest only folders whose folder name contains this text "
                                    "(any case)"},
         "entries": {"type": "array", "description": "accept_entries: the entries to save",
                     "items": {"type": "object",
                               "properties": {"name": _STR, "host": _STR, "path": _STR, "description": _STR,
                                              "command": _STR,
                                              "permission_mode": {"type": "string", "enum": list(PERMISSION_MODES)},
                                              "model": _STR},
                               "required": ["name", "host", "path", "description"]}},
         "confirm": _CONFIRM}),
    "claude_sessions": _schema(
        "claude_sessions",
        "Claude Code sessions on the known hosts. list: running sessions per host and entry. "
        "status: how they stand now (time since the last line, last tool call, errors), by default those Hermes "
        "started or follows. "
        "start: start a session in an entry (or host+path) with a prompt; a folder Claude Code does not "
        "trust yet or with project MCP servers waiting for approval needs confirm. send: send a message "
        "with its basis to the session running there and wait briefly for its reply; starts nothing "
        "(no_session). "
        "result: the session's last replies; with grep, kind, tail, since or offset it searches its whole "
        "conversation instead (why did it stop, which test failed). result, stop and remove also take "
        "host+session without a path. stop: stop it. remove: delete it and its worktree "
        "(needs confirm). open: find a project folder by name on all hosts. follow: report a running "
        "session Hermes did not start (its finish, a question, a hang) to this conversation, only when "
        "the user asks; its permissions stay with its starter. unfollow: stop those reports. list says "
        "per session tracking own, followed or foreign. Several sessions in one folder: pass session "
        "(id or name).",
        ["list", "status", "start", "send", "result", "stop", "remove", "open", "follow", "unfollow"],
        {**_PLACE,
         "session": {"type": "string", "description": "session id (preferred) or name"},
         "prompt": {"type": "string", "description": "start: the task for the new session"},
         "message": {"type": "string", "description": "send: the message"},
         **_BASIS,
         "command": {"type": "string", "description": "start: starter from the host's allowed commands"},
         "permission_mode": {"type": "string", "enum": list(PERMISSION_MODES),
                             "description": "start: bypassPermissions needs confirm"},
         "model": {"type": "string",
                   "description": "start: the model the user named (e.g. haiku, sonnet, opus), for this start "
                                  "only; wins over the entry's model"},
         "mcp_servers": {"type": "array", "items": {"type": "string"},
                         "description": "start with confirm: the mcp_servers of the confirm_needed the user "
                                        "said yes to, passed back unchanged"},
         "mcp": {"type": "string", "enum": list(_MCP_CHOICES),
                 "description": "start: the folder's project MCP servers that wait for approval: enable "
                                "(default) or disable; used with confirm"},
         "project": {"type": "string", "description": "open: folder name"},
         "check_in": {"type": "integer", "description": "start, follow (own sessions too): report here how it stands "
                                                        "in this many minutes (%d to %d), only when the user asks; "
                                                        "follow with 0 ends it" % watcher.CHECK_IN_MINUTES},
         "check_in_repeat": {"type": "boolean", "description": "with check_in: every that many minutes, for 12 h"},
         "grep": {"type": "string", "description": "result: Python regex, any case, over the messages' text; hits "
                                                   "come with the messages around them"},
         "kind": {"type": "string", "enum": list(transcript.SEARCH_KINDS),
                  "description": "result: only these messages (error: failed tool calls, API errors)"},
         "tail": {"type": "integer", "description": "result: only the newest N matches (at most %d)"
                                                    % transcript.SEARCH_HITS},
         "since": {"type": "string", "description": "result: only from this time on, ISO 8601 with zone "
                                                    "(2026-12-23T09:00:00Z)"},
         "offset": {"type": "integer", "description": "result: next_offset of the last answer, for older matches; "
                                                      "same other arguments"},
         "confirm": _CONFIRM}),
    "claude_inbox": _schema(
        "claude_inbox",
        "Open events of the Claude Code sessions Hermes started or follows: finished or stalled sessions, "
        "check-ins, late replies and permission requests waiting for the user. list: read them (call at the "
        "start of a conversation; only open permission requests stay). permissions: the protocol of permission "
        "decisions. answer: allow or deny a waiting permission request, only on the user's word, "
        "with its basis.",
        ["list", "permissions", "answer"],
        {"id": {"type": "string", "description": "answer: event id or request id"},
         "decision": {"type": "string", "enum": ["allow", "deny"]},
         "message": {"type": "string", "description": "answer: optional note; only a deny carries it to the "
                                                      "session"},
         **_BASIS,
         "limit": {"type": "integer", "description": "permissions: how many recent decisions (default %d)"
                                                     % DECISIONS_SHOWN}}),
}
