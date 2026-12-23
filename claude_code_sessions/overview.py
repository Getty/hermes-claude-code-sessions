"""Every session on every host of a profile: the one data source of the overview page,
`claude_sessions list` and `/claude-sessions` (docs/architecture.md 6.9, card k106).

All hosts of the registry are asked at the same time (`claude agents --json`), each on its own
daemon thread with its own deadline (`HOST_DEADLINE_S`); a host past it, or one whose ssh or
`claude` fails, is unreachable and holds nobody up. One question per host runs at a time: a host
that hangs is not asked again on top of the question still waiting. A host's answer younger than
`REUSE_S` is reused unless the caller forces a new one; `invalidate` forgets every answer (the
tools call it after anything that changes what a listing shows).

ssh runs only when someone looks (architecture 6.9): a call (`list`, the command) asks once;
the page keeps a background poll going (`TICK_S`) while a socket viewer is connected or its last
`GET` is younger than `VIEWER_LEASE_S`. A viewer that only stands by (the column beside the chat and the status bar
item, card k159) is there all day: for those alone the hosts are asked every `STANDBY_S`, and every `TICK_S` again
for `LIVELY_S` after something changed. The poll thread ends by itself when nobody looks, and when the
plugin unloads (`stop_polls`, from `HermesHost`'s unload callback; card k117): then no poll of that
profile's overview starts, also for a page still open, until the plugin is loaded again (`allow_polls`).
The stop holds for every module copy in the process (card k146): Hermes loads each profile's plugin as its
own copy, and the page is served by the first profile's.

An entry whose path is a link shows the sessions of its real folder (card k156): when an entry matches no
listed session as text, the host is asked once for the real folders of all its entries, within the host's
deadline; the answer is kept for `LINKS_AGE_S`. A failed lookup keeps the last good answer as long.

The module calls `sessions`, `watcher` and the tools' per-host home cache through their modules,
so the tests can replace them. Nothing here touches Hermes: the caller hands in `deps`, which is
what `tools.Deps` is (`hermes.state`, `registry_path`, `remote(alias)`).
"""
from __future__ import annotations

import contextvars
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import here, registry, sessions, watcher
from .hermes_host import process_wide

log = logging.getLogger(__name__)

# Read at call time (the tests patch them).
HOST_DEADLINE_S = 15    # how long one host may take to answer
TICK_S = 10             # the background poll's interval while someone looks
STANDBY_S = 60          # the same while everybody who looks only stands by and nothing changes (k159)
LIVELY_S = 120          # after a change TICK_S holds this long for them too
REUSE_S = 5             # an answer younger than this is reused
LINKS_AGE_S = 60        # how long the real folders of a host's entries are kept
LINKS_TIMEOUT_S = 5     # how long asking for them may take
VIEWER_LEASE_S = 60     # a GET keeps the poll going this long

KIND = "claude"         # room for a second kind of session (architecture 6.9); nothing else is built


class UnknownHost(ValueError):
    """The registry has no such host (any more)."""


@dataclass
class HostAnswer:
    """One host's part of an overview: its sessions with the entry each belongs to, or the error."""
    host: str
    error: str | None = None
    last_good_at: int | None = None     # wall ms of this host's last good answer in this process
    sessions: list[tuple[sessions.SessionInfo, str | None]] = field(default_factory=list)
    reused: bool = False                # an earlier answer, the host was not asked for this one


def _daemon(fn: Callable[[], Any], name: str) -> None:
    """Run `fn` on a daemon thread in a copy of the caller's context (Hermes binds a profile's home
    there)."""
    context = contextvars.copy_context()
    threading.Thread(target=context.run, args=(fn,), name=name, daemon=True).start()


def _spawn_poll(fn: Callable[[], Any]) -> None:
    _daemon(fn, "claude_code_sessions-overview")


class _Query:
    """One question to one host, on its own thread: the listing, for `~` entries the home, and the real folders
    of the entries when one may be a link (`links(remote, entries, deadline)`)."""

    def __init__(self, deps, alias: str, entries: list[registry.Entry], links: Callable[..., dict[str, str]],
                 deadline: float):
        self.done = threading.Event()
        self.listing: list[sessions.SessionInfo] = []
        self.home: str | None = None
        self.real: dict[str, str] = {}
        self.error: str | None = None
        _daemon(lambda: self._ask(deps, alias, entries, links, deadline), "claude_code_sessions-ask-%s" % alias)

    def _ask(self, deps, alias: str, entries: list[registry.Entry], links: Callable[..., dict[str, str]],
             deadline: float) -> None:
        try:
            # The hosts' homes are kept by the tools: one question per host and process, shared with them.
            # Inside the try: during a plugin reload the import itself can fail.
            from . import tools
            remote = here.reading(deps.remote(alias))   # without ssh where that is proven the same (k138)
            self.listing = sessions.list_sessions(remote)
            self.home = tools._home(remote, entries)
            if sessions.needs_real(entries, self.listing, self.home):
                self.real = links(remote, entries, deadline)
        except Exception as exc:  # any failure makes the host unreachable, never the whole overview
            self.error = str(exc) or type(exc).__name__
        finally:
            self.done.set()


class Overview:
    """The overview of one registry (one profile). Thread-safe: the tools, the page's handlers and
    the poll thread share it (`for_deps`)."""

    def __init__(self, deps, *, clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 sleep: Callable[[float], Any] = time.sleep, spawn: Callable[[Callable[[], Any]], Any] | None = None,
                 host_deadline_s: float | None = None):
        self.deps = deps
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._spawn = spawn or _spawn_poll
        self._deadline_s = host_deadline_s
        self._lock = threading.Lock()                     # guards everything below
        self._answers: dict[str, tuple[float, _Query | None, str | None]] = {}  # alias -> (asked at, query, error)
        self._asking: dict[str, _Query] = {}              # alias -> the question still running
        self._last_good: dict[str, int] = {}              # alias -> wall ms
        self._links: dict[str, tuple[float, set[str], dict[str, str]]] = {}  # alias -> (at, paths asked, found)
        self._generation = 0                              # bumped by invalidate: older answers are not kept
        self._viewers = 0                                 # sockets of a page
        self._touched: float | None = None                # its last GET
        self._standby_viewers = 0                         # the same of those who only stand by
        self._standby_touched: float | None = None
        self._polling = False
        self._polled_at: float | None = None              # when the poll asked the hosts last
        self._changed_at: float | None = None             # when what a page shows changed last, or was about to
        self._shown: Any = None                           # what the last full snapshot showed
        self._latest: dict | None = None
        self.seq = 0

    # --- asking the hosts ----------------------------------------------------------------------

    def hosts(self, *, host: str | None = None, entry: str | None = None, force: bool = False,
              max_age_s: float | None = None) -> list[HostAnswer]:
        """Every host of the registry in its order (only `host`, or only the host of `entry` with that
        entry's sessions), each with its sessions and the entry they belong to, or its error. A good answer
        younger than `max_age_s` (default REUSE_S) is reused, an error only while younger than REUSE_S."""
        reg = registry.load(self.deps.registry_path)
        only = None
        if entry is not None:
            only = reg.entries.get(entry)
            if only is None:
                raise ValueError("unknown entry %r" % entry)
            aliases = [only.host]
        elif host is not None:
            if host not in reg.hosts:
                raise UnknownHost("unknown host %r" % host)
            aliases = [host]
        else:
            aliases = list(reg.hosts)
        answered = self._ask(aliases, reg, force, max_age_s)
        out = []
        for alias in aliases:
            query, error, last_good, reused = answered[alias]
            if error is not None:
                out.append(HostAnswer(alias, error=error, last_good_at=last_good, reused=reused))
                continue
            entries = [e for e in reg.entries.values() if e.host == alias]
            matched = []
            for info in query.listing:
                if only is None:
                    owner = sessions.owner(entries, info, query.home, query.real)
                    matched.append((info, owner.name if owner else None))
                elif sessions.sessions_for(only, [info], query.home, entries, query.real):
                    matched.append((info, only.name))
            out.append(HostAnswer(alias, last_good_at=last_good, sessions=matched, reused=reused))
        return out

    def _ask(self, aliases: list[str], reg: registry.Registry, force: bool, max_age_s: float | None) -> dict:
        """alias -> (query, error, last good wall ms, reused): reused, or asked now, all hosts together."""
        deadline_s = HOST_DEADLINE_S if self._deadline_s is None else self._deadline_s
        deadline = time.monotonic() + deadline_s   # real time: the threads wait in real time
        now = self._clock()
        good_s = REUSE_S if max_age_s is None else max_age_s
        kept, waiting = {}, {}
        with self._lock:
            generation = self._generation
            for alias in aliases:
                answer = self._answers.get(alias)
                if not force and answer is not None and now - answer[0] < (good_s if answer[2] is None else REUSE_S):
                    kept[alias] = answer
                    continue
                query = self._asking.get(alias)
                if query is None or query.done.is_set():  # a late answer is too old: ask anew
                    entries = [e for e in reg.entries.values() if e.host == alias]
                    query = self._asking[alias] = _Query(self.deps, alias, entries, self._real_folders,
                                                         deadline)
                waiting[alias] = query
        for query in waiting.values():
            query.done.wait(max(0.0, deadline - time.monotonic()))
        wall_ms = int(self._wall() * 1000)
        out = {}
        with self._lock:
            for alias, query in waiting.items():
                if query.done.is_set():
                    if self._asking.get(alias) is query:
                        del self._asking[alias]
                    error = query.error
                    if error is None:
                        self._last_good[alias] = wall_ms
                else:
                    error = "no answer within %g s" % deadline_s
                kept[alias] = (now, query, error)
                if self._generation == generation:  # else invalidate ran meanwhile: the caller only gets it
                    self._answers[alias] = kept[alias]
            for alias in aliases:
                _at, query, error = kept[alias]
                out[alias] = (query, error, self._last_good.get(alias), alias not in waiting)
        return out

    def _real_folders(self, remote, entries: list[registry.Entry], deadline: float) -> dict[str, str]:
        """`sessions.real_folders` of a host's entries, kept for LINKS_AGE_S. The last good answer when the lookup
        fails, which is not tried again before LINKS_AGE_S either, or when too little of the time up to `deadline`
        (monotonic) is left to ask: a slow lookup must not cost the host its answer."""
        paths = {e.path for e in entries}
        with self._lock:
            at, asked, found = self._links.get(remote.host, (0.0, set(), {}))
            if paths <= asked and self._clock() - at < LINKS_AGE_S:
                return found
        timeout = min(LINKS_TIMEOUT_S, deadline - time.monotonic() - 1)
        if timeout <= 0:
            return found
        answer = sessions.real_folders(remote, entries, timeout=timeout)
        with self._lock:
            if answer is not None:
                found = answer
            elif remote.host in self._links:  # another question may have stored a newer one meanwhile
                found = self._links[remote.host][2]
            self._links[remote.host] = (self._clock(), paths, found)
        return found

    def invalidate(self) -> None:
        """Forget every answer, and every question still running (its answer goes to its own caller only):
        the next call asks the hosts anew."""
        with self._lock:
            self._generation += 1
            self._answers.clear()
            self._asking.clear()
            self._changed_at = self._clock()

    # --- the page's view -----------------------------------------------------------------------

    def snapshot(self, *, host: str | None = None, entry: str | None = None, force: bool = False) -> dict:
        """The overview as the page and its socket carry it (field names: docs/architecture.md 6.9)."""
        answers = self.hosts(host=host, entry=entry, force=force)
        wall_ms = int(self._wall() * 1000)
        state = self.deps.hermes.state
        rows = []
        for answer in answers:
            if answer.error is not None:
                rows.append({"host": answer.host, "reachable": False, "error": answer.error,
                             "lastGoodAt": answer.last_good_at, "sessions": []})
                continue
            rows.append({"host": answer.host, "reachable": True, "error": None, "lastGoodAt": answer.last_good_at,
                         "sessions": [_session(answer.host, info, owner, wall_ms, state)
                                      for info, owner in answer.sessions]})
        payload = {"status": "ok", "generatedAt": wall_ms, "hosts": rows}
        if host is None and entry is None:
            self._note(payload)
        return payload

    def _note(self, payload: dict) -> None:
        """Count a change of what a page shows; the passing of time (generatedAt, ages, a reachable
        host's last good time) is none."""
        shown = [{**row, "lastGoodAt": None if row["reachable"] else row["lastGoodAt"],
                  "sessions": [{k: v for k, v in s.items() if k != "ageS"} for s in row["sessions"]]}
                 for row in payload["hosts"]]
        with self._lock:
            if shown != self._shown:
                self._shown = shown
                self.seq += 1
                self._changed_at = self._clock()
            self._latest = payload

    def latest(self) -> tuple[int, dict | None]:
        """(seq, the last full snapshot built), (0, None) before the first."""
        with self._lock:
            return self.seq, self._latest

    def recent(self) -> dict | None:
        """The last full snapshot while the poll of a viewer that stands by has not missed a turn, else None."""
        _seq, payload = self.latest()
        if payload is None or self._wall() * 1000 - payload["generatedAt"] >= (STANDBY_S + TICK_S) * 1000:
            return None
        return payload

    def expect_change(self) -> None:
        """Something outside the listings changed (a permission request came or went): they are likely to follow, so
        the poll asks at its next tick, and every TICK_S for a while."""
        with self._lock:
            self._changed_at = self._clock()

    # --- who is looking ------------------------------------------------------------------------

    def touch(self, standby: bool = False) -> None:
        """A GET of the page: keeps the poll going for VIEWER_LEASE_S."""
        with self._lock:
            if standby:
                self._standby_touched = self._clock()
            else:
                self._touched = self._clock()
        self.ensure_polling()

    def viewer_open(self, standby: bool = False) -> None:
        with self._lock:
            if standby:
                self._standby_viewers += 1
            else:
                self._viewers += 1
        self.ensure_polling()

    def viewer_close(self, standby: bool = False) -> None:
        with self._lock:
            if standby:
                self._standby_viewers = max(0, self._standby_viewers - 1)
            else:
                self._viewers = max(0, self._viewers - 1)

    def wanted(self) -> bool:
        with self._lock:
            return self._wanted()

    def _page_looks(self) -> bool:
        return self._viewers > 0 or self._leased(self._touched)

    def _leased(self, touched: float | None) -> bool:
        return touched is not None and self._clock() - touched < VIEWER_LEASE_S

    def _wanted(self) -> bool:
        return self._page_looks() or self._standby_viewers > 0 or self._leased(self._standby_touched)

    def _due(self) -> bool:
        """Whether this tick asks the hosts: always for a page; for those who stand by, soon after a change, else
        once STANDBY_S passed."""
        now = self._clock()
        return (self._page_looks() or self._polled_at is None or now - self._polled_at >= STANDBY_S
                or (self._changed_at is not None and now - self._changed_at < LIVELY_S))

    def ensure_polling(self) -> None:
        """Start the background poll unless one runs or this profile's plugin is unloaded."""
        with self._lock:
            if self._polling or self._stopped():
                return
            self._polling = True
        try:
            self._spawn(self.poll_loop)
        except BaseException:
            with self._lock:
                self._polling = False
            raise

    def _stopped(self) -> bool:
        return _real(self.deps.registry_path) in _stopped_paths

    def poll_loop(self) -> None:
        """Every TICK_S while someone looks, ask every host if it is their turn (`_due`); ends by itself when nobody
        looks, and at the next tick after `stop_polls`."""
        try:
            while True:
                with self._lock:
                    if self._stopped() or not self._wanted():  # under the lock: a viewer arriving now starts a new loop
                        self._polling = False
                        return
                    due = self._due()
                    if due:
                        self._polled_at = self._clock()
                if due:
                    try:
                        self.snapshot(force=True)
                    except Exception:
                        log.warning("claude_code_sessions: the overview poll failed", exc_info=True)
                self._sleep(TICK_S)
        except BaseException:
            with self._lock:
                self._polling = False
            raise


def _session(host: str, info: sessions.SessionInfo, owner: str | None, wall_ms: int, state) -> dict:
    started = info.started_at
    return {"id": info.id, "name": info.name, "host": host, "folder": info.cwd, "entry": owner,
            "state": info.state, "status": info.status, "waitingFor": info.waiting_for, "startedAt": started,
            "ageS": None if started is None else max(0, (wall_ms - started) // 1000),
            # read now, not when the host answered: a reused listing shows a follow at once
            "tracking": watcher.tracking(state, host, info.id),
            "sessionId": info.session_id, "kind": KIND}


_overviews: dict[str, Overview] = {}
_overviews_lock = threading.Lock()
# Real registry paths whose plugin is unloaded: no poll runs (stop_polls, allow_polls); all module copies share it.
_stopped_paths: set[str] = process_wide("stopped_registry_paths", set)


def _real(path) -> str:
    """One spelling per registry file: a home reached through a symlink is the same home (k146)."""
    return os.path.normcase(os.path.realpath(path))


def for_deps(deps) -> Overview:
    """The one Overview of `deps.registry_path` in this process: the tools, the page and the command
    share its answers."""
    key = str(deps.registry_path)
    with _overviews_lock:
        found = _overviews.get(key)
        if found is None:
            found = _overviews[key] = Overview(deps)
        return found


def stop_polls(registry_path) -> None:
    """The plugin of the profile with this registry unloads: the poll of its Overview ends at its next tick,
    held leases or not, and none starts until `allow_polls`; other profiles' polls go on (k122). A host
    question already running finishes. Calls (`list`, the command, a GET) still ask."""
    with _overviews_lock:
        _stopped_paths.add(_real(registry_path))


def allow_polls(registry_path) -> None:
    """The plugin of that profile is loaded (again): a lease starts the poll as before."""
    with _overviews_lock:
        _stopped_paths.discard(_real(registry_path))


def reset() -> None:
    """Forget every Overview and allow polls again (tests). A poll thread of a forgotten one ends with its
    lease."""
    with _overviews_lock:
        _overviews.clear()
        _stopped_paths.clear()
