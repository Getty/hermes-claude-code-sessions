"""Backend of the Claude sessions page (card k106, docs/architecture.md 6.9): routes under
`/api/plugins/claude-code-sessions/` in the gateway's dashboard app (docs/hermes-interfaces.md 8f).

- `GET /overview`: the overview of the calling profile's hosts (`overview.Overview.snapshot`); it
  keeps the background poll going for `VIEWER_LEASE_S` (the page's polling fallback).
- `GET /transcript?host&session[&after][&messages]`: a session's conversation from its transcript (card
  k108, `transcript.read_entries`), its last `messages` units (1 to 100, else 10; card k142); `session`
  is a short id, name or UUID the host lists, and the transcript's cwd and UUID come from that listing,
  never from the query. A session without a transcript yet is a 200 with `missing` true (card k153).
- `GET /attach?host&session`: the command that leads into a listed session, for the page to show and
  copy (card k110, `attach.attach_command`); session resolved as for `/transcript`, nothing is run.
- `POST /send {host, session, text}`, `POST /stop {host, session, confirm}`, `GET /permissions`,
  `POST /answer {request_id, decision, message?, confirm?}`: working in a session (card k109,
  docs/architecture.md 6.9 "Darin arbeiten"), over the tools' code (`tools.page_*`). What is typed is the
  user's own word (`user_said`; a `basis` in a body is ignored). `/stop` and an `allow` act only with the
  JSON `true` in `confirm`, which only the page's confirmation dialog sets. `/permissions` lists the open
  requests of sessions this Hermes started, and only those can be answered (k46). A tool result maps to
  HTTP: `not_found` 404, `rejected` 403, `error` 502, any other 200 with the result; after every action that
  ran the overview is asked anew.
- WebSocket `/events`: the same object as its first frame, then again whenever what a page shows
  changes, and the latest one again (from memory, no ssh) after `overview.TICK_S` without a frame, so
  the page can tell a quiet socket from a dead one. A connected socket is a viewer: the poll runs while
  it is open. A reload of the plugin is a new module copy with its own overview, so an open socket looks
  the overview up again every `PUSH_CHECK_S` and moves over (card k121).
- `?view=standby` on `/overview` and `/events` (card k159): only the column beside the chat or the status bar item
  looks, so the hosts are asked less often while nothing changes (`overview.STANDBY_S`).
- Both carry `title`, the page's configured name (setting `page_title`), and `requests` beside the overview's fields: the open permission requests that can be answered here, as
  `{request_id, host, session, tool_name}`; what they ask stays in `/permissions`. They are read from the inbox
  (no ssh) every `PUSH_CHECK_S` of an open socket, so a new one arrives without waiting for the hosts' next turn.

Hermes imports this file as the lone module `hermes_dashboard_plugin_claude-code-sessions` (after
the manifest name, `web_server_dashboard.py:1518`; no package, so no relative imports, 8f.3). It
reaches the plugin package through the agent plugin Hermes loaded into this process when that is
this folder (then the tools and the page share one overview), else it imports this folder itself
under a private name. Handlers run on the gateway's
loop: everything that reads files or runs ssh goes through `asyncio.to_thread`. Only the look of an open
socket every `PUSH_CHECK_S` runs on a thread of that socket's own, so calls that fill the loop's shared
pool do not hold up its frames (card k146).

Hermes checks no credential on a plugin WebSocket without its sign-in gate (8f.2), so `/events`
checks for itself with the helpers Hermes' own kanban plugin uses, before accepting; when they cannot
be loaded the socket stays shut.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import importlib
import importlib.util
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

router = APIRouter()

PACKAGE_DIR = Path(__file__).resolve().parent.parent
AGENT_MODULE = "hermes_plugins.claude_code_sessions"           # the agent plugin, first profile (8f.1)
OWN_MODULE = "hermes_dashboard_plugin_claude_code_sessions_pkg"
PUSH_CHECK_S = 1.0   # how often an open socket looks whether the overview changed (in memory, no ssh)

_import_lock = threading.Lock()


def _is_this_folder(module) -> bool:
    try:
        return Path(module.__file__).resolve().parent == PACKAGE_DIR
    except (AttributeError, TypeError, OSError):
        return False


def _package():
    """The plugin package this folder holds, as a module."""
    with _import_lock:
        for name in (AGENT_MODULE, OWN_MODULE):
            module = sys.modules.get(name)
            if module is not None and _is_this_folder(module):
                return module
        spec = importlib.util.spec_from_file_location(OWN_MODULE, PACKAGE_DIR / "__init__.py",
                                                      submodule_search_locations=[str(PACKAGE_DIR)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[OWN_MODULE] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(OWN_MODULE, None)
            raise
        return module


def _overview():
    """The Overview of the calling profile (call it where Hermes has bound that profile's home)."""
    package = _package().__name__
    hermes_host = importlib.import_module(package + ".hermes_host")
    tools = importlib.import_module(package + ".tools")
    overview = importlib.import_module(package + ".overview")
    host = hermes_host.PageHost()
    return overview.for_deps(tools.Deps(hermes=host, registry_path=host.registry_path,
                                        remote=tools.remote_factory(host)))


def _deps():
    """The `tools.Deps` of the calling profile's overview: those that first reached `overview.for_deps`
    for its registry path in this process. With the agent plugin loaded from this folder, its tools or
    `/claude-sessions` may have got there first, and then a `HermesHost` is behind them; otherwise a
    `PageHost` an earlier page call built. The `PageHost` `_overview` builds on this call is used only
    when no overview of that path exists yet."""
    return _overview().deps


def _tick_s() -> float:
    """The overview's poll interval, read at call time: a socket quiet this long repeats its frame."""
    return importlib.import_module(_package().__name__ + ".overview").TICK_S


_unreadable: set[str] = set()   # registry paths of the profiles whose open requests could not be read last time


def _open_requests(found) -> list[dict] | None:
    """Which permission requests can be answered here, without what they ask; None when they cannot be read, which
    is logged once until it works again: every open socket asks each PUSH_CHECK_S."""
    profile = str(getattr(getattr(found, "deps", None), "registry_path", None))
    try:
        watcher = importlib.import_module(_package().__name__ + ".watcher")
        requests = [{k: ev.get(k) for k in ("request_id", "host", "session", "tool_name")}
                    for ev in watcher.answerable(found.deps.hermes.state)]
    except Exception:
        if profile not in _unreadable:
            _unreadable.add(profile)
            log.warning("claude_code_sessions: the open requests cannot be read", exc_info=True)
        return None
    if profile in _unreadable:
        _unreadable.discard(profile)
        log.info("claude_code_sessions: the open requests can be read again")
    return requests


def _page_title(found) -> str | None:
    """The page's configured name; None when the settings cannot be read, then the page keeps the name it has."""
    try:
        return found.deps.hermes.page_title()
    except Exception:
        log.debug("claude_code_sessions: the page's name cannot be read", exc_info=True)
        return None


def _with_requests(payload: dict, requests: list[dict] | None, title: str | None) -> dict:
    """The overview's fields with the open requests and the page's name, each left out when it cannot be read."""
    more = {"requests": requests, "title": title}
    return {**payload, **{k: v for k, v in more.items() if v is not None}}


def _socket_view():
    """What an open socket looks up on every tick: the overview, its poll interval, the open requests,
    the page's name."""
    found = _overview()
    return found, _tick_s(), _open_requests(found), _page_title(found)


STANDBY = "standby"   # the value of `view` for a viewer that only stands by


def _viewer(view: str | None) -> dict:
    """What the overview is told about who looks."""
    return {"standby": True} if view == STANDBY else {}


def _read_overview(view: str | None) -> dict:
    found = _overview()
    found.touch(**_viewer(view))
    payload = found.recent() if view == STANDBY else None   # it is content with what the poll left
    return _with_requests(found.snapshot() if payload is None else payload, _open_requests(found),
                          _page_title(found))


@router.get("/overview")
async def get_overview(view: str | None = None):
    try:
        return await asyncio.to_thread(_read_overview, view)
    except Exception as exc:
        log.warning("claude_code_sessions: the overview failed", exc_info=True)
        raise HTTPException(status_code=500, detail="%s: %s" % (type(exc).__name__, exc)) from None


def _listed(host: str, session: str, max_age_s: float | None = None):
    """`(overview, registry host, SessionInfo)` of `session` (short id, name or UUID) on `host`: the host
    must be in the calling profile's registry (else 404, no ssh), the session one the host lists (else 404).
    The overview's listing is reused while younger than `max_age_s`, by default the poll's interval, so a page
    reading on does not list the host more often than the poll does; a session a reused listing lacks may be
    new: the host is asked once more (card k113).
    A host that does not answer is a 502."""
    package = _package().__name__
    registry = importlib.import_module(package + ".registry")
    overview = importlib.import_module(package + ".overview")
    found = _overview()
    known = registry.load(found.deps.registry_path).hosts.get(host)
    if known is None:
        raise HTTPException(status_code=404, detail="unknown host %r" % host)

    def look(**how):
        try:
            answer = found.hosts(host=host, **how)[0]
        except overview.UnknownHost as exc:   # removed since the check above
            raise HTTPException(status_code=404, detail=str(exc)) from None
        if answer.error is not None:
            raise HTTPException(status_code=502, detail="%s: %s" % (host, answer.error))
        info = next((i for i, _owner in answer.sessions if session in (i.id, i.name, i.session_id)), None)
        return info, answer.reused

    info, reused = look(max_age_s=overview.TICK_S if max_age_s is None else max_age_s)
    if session and info is None and reused:
        info, _reused = look(force=True)
    if not session or info is None:
        raise HTTPException(status_code=404, detail="%s lists no session %r" % (host, session))
    return found, known, info


def _read_transcript(host: str, session: str, after: int | None, messages: int = 10) -> dict:
    """The answer of `GET /transcript` for a listed session (`_listed`); a transcript that cannot be read
    is a 502."""
    package = _package().__name__
    transcript = importlib.import_module(package + ".transcript")
    remote = importlib.import_module(package + ".remote")
    here = importlib.import_module(package + ".here")
    found, _known, info = _listed(host, session)
    try:
        read = transcript.read_entries(here.reading(found.deps.remote(host)), info, after, messages)
    except (remote.RemoteError, transcript.TranscriptError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    return {"status": "ok", "host": host, "session": info.id, **read}


@router.get("/transcript")
async def get_transcript(host: str, session: str, after: int | None = Query(default=None, ge=0),
                         messages: int = Query(default=10, ge=1, le=100)):   # FIRST_MESSAGES, LAST_MESSAGES
    try:
        return await asyncio.to_thread(_read_transcript, host, session, after, messages)
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("claude_code_sessions: the transcript read failed", exc_info=True)
        raise HTTPException(status_code=500, detail="%s: %s" % (type(exc).__name__, exc)) from None


def _read_attach(host: str, session: str) -> dict:
    """The answer of `GET /attach` (card k110): the command that attaches a listed session (`_listed`),
    built from the setting `ssh_command`, the registry host's os and the listed short id, quoted for the
    shell of the machine this backend runs on. Nothing runs it here."""
    attach = importlib.import_module(_package().__name__ + ".attach")
    overview = importlib.import_module(_package().__name__ + ".overview")
    found, known, info = _listed(host, session, overview.REUSE_S)
    try:
        command = attach.attach_command(found.deps.hermes.ssh_command(), host, known.os, info.id,
                                        backend_os=attach.backend_os())
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="%s: no attach command: %s" % (host, exc)) from None
    return {"status": "ok", "host": host, "session": info.id, "command": command}


@router.get("/attach")
async def get_attach(host: str, session: str):
    try:
        return await asyncio.to_thread(_read_attach, host, session)
    except HTTPException:
        raise
    except Exception as exc:
        log.warning("claude_code_sessions: building the attach command failed", exc_info=True)
        raise HTTPException(status_code=500, detail="%s: %s" % (type(exc).__name__, exc)) from None


# --- working in a session (k109) ---------------------------------------------------------------

_Text = Annotated[str, Field(strict=True, min_length=1)]

# A tool result's status as an HTTP status; any other is 200 with the result as the body.
_HTTP_STATUS = {"not_found": 404, "rejected": 403, "error": 502}


class _Send(BaseModel):
    host: _Text
    session: _Text
    text: _Text


class _Stop(BaseModel):
    host: _Text
    session: _Text
    confirm: Any = None


class _Answer(BaseModel):
    request_id: _Text
    decision: Annotated[str, Field(strict=True)]
    message: Annotated[str | None, Field(strict=True)] = None
    confirm: Any = None


def _tools():
    return importlib.import_module(_package().__name__ + ".tools")


def _do_send(deps, host: str, session: str, text: str) -> dict:
    return _tools().page_send(deps, host, session, text)


def _do_stop(deps, host: str, session: str) -> dict:
    return _tools().page_stop(deps, host, session)


def _do_permissions(deps) -> dict:
    return _tools().page_permissions(deps)


def _do_answer(deps, request_id: str, decision: str, message: str | None) -> dict:
    return _tools().page_answer(deps, request_id, decision, message)


def _act(work, *args) -> dict:
    """`work(deps, *args)` for the calling profile, then the overview asked anew (also after a failure: it
    may have changed something)."""
    deps = _deps()
    try:
        return work(deps, *args)
    finally:
        importlib.import_module(_package().__name__ + ".overview").for_deps(deps).invalidate()


async def _answer_of(work, *args) -> dict:
    """Run `work` off the gateway's loop (ssh, files) and answer with its result as HTTP."""
    try:
        result = await asyncio.to_thread(_act, work, *args)
    except Exception as exc:
        log.warning("claude_code_sessions: %s failed", getattr(work, "__name__", "the page's action"), exc_info=True)
        raise HTTPException(status_code=500, detail="%s: %s" % (type(exc).__name__, exc)) from None
    return _as_http(result)


def _as_http(result: dict) -> dict:
    """A tool result as the answer: a failure as its HTTP error with the text, anything else as it is."""
    code = _HTTP_STATUS.get(result.get("status"))
    if code is not None:
        raise HTTPException(status_code=code, detail=str(result.get("error") or result.get("note") or result["status"]))
    return result


def _confirmed(body) -> None:
    """Only the JSON boolean `true` in `confirm` counts: the page's dialog sets it, nothing else."""
    if body.confirm is not True:
        raise HTTPException(status_code=400, detail="confirm: true is missing; only the page's confirmation dialog "
                                                    "sets it")


@router.post("/send")
async def post_send(body: _Send):
    if not body.text.strip():
        raise HTTPException(status_code=400, detail="text is empty")
    return await _answer_of(_do_send, body.host, body.session, body.text)


@router.post("/stop")
async def post_stop(body: _Stop):
    _confirmed(body)
    return await _answer_of(_do_stop, body.host, body.session)


@router.get("/permissions")
async def get_permissions():
    try:
        result = await asyncio.to_thread(lambda: _do_permissions(_deps()))
    except Exception as exc:
        log.warning("claude_code_sessions: reading the permission requests failed", exc_info=True)
        raise HTTPException(status_code=500, detail="%s: %s" % (type(exc).__name__, exc)) from None
    return _as_http(result)


@router.post("/answer")
async def post_answer(body: _Answer):
    if body.decision not in ("allow", "deny"):
        raise HTTPException(status_code=400, detail="decision must be allow or deny, not %r" % body.decision)
    if body.decision == "allow":
        _confirmed(body)
    return await _answer_of(_do_answer, body.request_id, body.decision, body.message)


def _socket_allowed(ws: WebSocket) -> bool:
    """Hermes' own check of a WebSocket upgrade (credential, then Host/Origin and peer), as its kanban
    plugin runs it; False when it cannot be run."""
    try:
        from hermes_cli import web_server_chat as chat

        return bool(chat._ws_auth_ok(ws)) and bool(chat._ws_request_is_allowed(ws))
    except Exception:
        log.warning("claude_code_sessions: the socket check could not run; the socket stays shut", exc_info=True)
        return False


@router.websocket("/events")
async def events(ws: WebSocket):
    if not _socket_allowed(ws):
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await ws.accept()
    viewer = _viewer(ws.query_params.get("view"))
    try:
        found, tick_s, requests, title = await asyncio.to_thread(_socket_view)
    except Exception:
        log.warning("claude_code_sessions: the overview failed", exc_info=True)
        await ws.close(code=status.WS_1011_INTERNAL_ERROR)
        return
    own_thread = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="claude_code_sessions-socket")
    found.viewer_open(**viewer)
    try:
        if not viewer or found.recent() is None:   # a viewer that stands by is content with what the poll left
            await asyncio.to_thread(found.snapshot)
        sent, payload = found.latest()   # this snapshot, or a newer one
        await ws.send_json(_with_requests(payload, requests, title))
        sent_at, sent_requests, sent_title = time.monotonic(), requests, title
        lookup_failed = False
        while True:
            try:
                message = await asyncio.wait_for(ws.receive(), timeout=PUSH_CHECK_S)
                if message["type"] == "websocket.disconnect":
                    return
            except TimeoutError:
                pass
            try:
                # the context carries the calling profile's home, as `to_thread` would
                now, tick_s, requests, title = await asyncio.get_running_loop().run_in_executor(
                    own_thread, contextvars.copy_context().run, _socket_view)
                if now is not found:   # the plugin was reloaded: this viewer moves to the new overview
                    old, found, sent = found, now, None   # `found` is the one the `finally` closes
                    try:
                        found.viewer_open(**viewer)
                    finally:
                        old.viewer_close(**viewer)
                else:
                    found.ensure_polling()   # stopped by an unload, allowed again
                lookup_failed = False
            except Exception:   # e.g. in the middle of a reload: go on with what we have, look again next tick
                if not lookup_failed:
                    log.warning("claude_code_sessions: an open socket could not look up the overview", exc_info=True)
                lookup_failed = True
            seq, payload = found.latest()
            asked = requests is not None and requests != sent_requests   # None: not readable just now
            if not asked:
                requests = sent_requests
            title = sent_title if title is None else title
            if payload is not None and (seq != sent or asked or title != sent_title or time.monotonic() - sent_at >= tick_s):
                if asked:
                    found.expect_change()   # the session's state on its host follows
                await ws.send_json(_with_requests(payload, requests, title))
                sent, sent_at, sent_requests, sent_title = seq, time.monotonic(), requests, title
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception:
        log.warning("claude_code_sessions: the overview socket failed", exc_info=True)
        try:
            await ws.close(code=status.WS_1011_INTERNAL_ERROR)
        except Exception:
            pass
    finally:
        found.viewer_close(**viewer)
        own_thread.shutdown(wait=False)
