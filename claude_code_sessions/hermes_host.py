"""HermesHost: the one place that holds Hermes' plugin context `ctx`.

Everything else in the plugin talks to Hermes through this class, so the Hermes interfaces it
uses are in one file and checked against the pinned Hermes (docs/hermes-interfaces.md):
`ctx.get_config`, `ctx.state`, `ctx.on_unload`, `ctx.inject_message`, `ctx.llm.complete` and
`ctx.register_auxiliary_task`; beside `ctx`, `hermes_constants.get_hermes_home` and
`set_hermes_home_override` and `gateway.session_context.bound_session_key`. The overview page's
backend has no `ctx`; `PageHost` gives it the same state and setting through
`hermes_cli.plugins_state.PluginState` and `hermes_cli.config.load_config_readonly`.

Background work runs on the plugin's own asyncio loop: one daemon thread per process, started
under a lock by the first `spawn`, shared by every HermesHost in the process (docs/architecture.md
6.5; `ctx.spawn_task` has no running loop in a tool handler, docs/hermes-interfaces.md 2). Each
HermesHost registers an unload callback; unloading cancels what that host spawned, and the last
loaded host to unload stops the loop and joins the thread. A `spawn` after that starts a fresh
thread (a reload builds a new HermesHost).

Hermes binds a profile's home in a context variable (`set_hermes_home_override`) while `register`
runs, and `ctx.state` resolves its file through it on every call. A HermesHost keeps only that home
(`get_hermes_home()` at construction), not the rest of the construction's context: that also
carries Hermes' plugin-load marker (`in_plugin_load_worker()`). Every coroutine it spawns runs in a
fresh context with just the home bound; `to_thread` calls from there inherit it. Blocking calls
run on daemon threads of the loop's own executor, so a process that ends without unloading the
plugin does not wait for an ssh or model call.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import logging
import os
import re
import sys
import threading
import types
from pathlib import Path
from typing import Any, Callable, Coroutine

log = logging.getLogger(__name__)

# The auxiliary LLM task the judging of permission requests runs on (Hermes' `auxiliary.<key>`
# config block): by default it inherits the user's main model; the user can point it at a small
# one. Only [A-Za-z0-9_]; Hermes recommends `<plugin>_<key>`.
JUDGE_TASK = "claude_code_sessions_judge"

SSH_COMMAND_DEFAULT = ("ssh",)
PAGE_TITLE_DEFAULT = "Claude Code Sessions"
PAGE_TITLE_MAX = 40   # it stands in the sidebar

# The plugin's id: plugin.yaml `name`, the dashboard manifest's `name`, the Desktop half's `id` (k129).
# Hermes keys the plugin on it (pinned Hermes v1.0.7 `hermes_cli/plugins_manifest.py:604-605`): config
# `plugins.enabled` and `plugins.entries.<id>`, the route `/api/plugins/<id>/`, the plugin-data directory.
# The import name stays `hermes_plugins.claude_code_sessions` (`-` -> `_`, `plugins_loader.py:927`).
PLUGIN_ID = "claude-code-sessions"

# The id up to k129; its plugin-data directory holds the state a first load under the new id takes over.
OLD_PLUGIN_ID = "claude_code_sessions"

# The registry file of hosts and entries, in the profile's Hermes home (architecture 5.2).
REGISTRY_FILE = "claude-code-sessions.yaml"

# How long unloading waits for cancelled tasks to finish, and for the thread to end.
STOP_WAIT_S = 5.0

_SHARED_MODULE = "_claude_code_sessions_shared"


def process_wide(name: str, make: Callable[[], Any]) -> Any:
    """The one object `name` of this process, made by `make` on the first call. Hermes loads the plugin as
    one module copy per profile and as a new one on a reload (docs/hermes-interfaces.md 8f.1), so a module
    global is not shared; this one lives in `sys.modules` under a name Hermes does not evict. Builtin and
    standard library objects only: the copies' own classes differ."""
    shared = sys.modules.setdefault(_SHARED_MODULE, types.ModuleType(_SHARED_MODULE))
    return vars(shared).setdefault(name, make())


_lock = threading.Lock()  # guards everything below
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None
_loaded = 0  # HermesHosts constructed and not yet unloaded

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


class _DaemonExecutor(concurrent.futures.ThreadPoolExecutor):
    """The plugin loop's default executor: each call on its own daemon thread.

    A stock ThreadPoolExecutor's workers are joined when the interpreter exits, so a running ssh
    or model call would hold up the end of the gateway process. These threads are not.
    (A subclass, because `loop.set_default_executor` takes only a ThreadPoolExecutor.)
    """

    def submit(self, fn, /, *args, **kwargs):
        future: concurrent.futures.Future = concurrent.futures.Future()

        def call():
            if not future.set_running_or_notify_cancel():
                return
            try:
                result = fn(*args, **kwargs)
            except BaseException as exc:  # noqa: BLE001 - handed to the awaiting coroutine
                future.set_exception(exc)
            else:
                future.set_result(result)

        threading.Thread(target=call, name="claude_code_sessions-call", daemon=True).start()
        return future


def _run_loop(loop: asyncio.AbstractEventLoop) -> None:
    asyncio.set_event_loop(loop)
    try:
        loop.run_forever()
    finally:
        loop.close()


def _running_loop() -> asyncio.AbstractEventLoop:
    """The process' plugin loop; starts its thread when there is none (caller holds `_lock`)."""
    global _loop, _thread
    if _thread is None or not _thread.is_alive():
        loop = asyncio.new_event_loop()
        loop.set_default_executor(_DaemonExecutor())
        thread = threading.Thread(target=_run_loop, args=(loop,), name="claude_code_sessions-loop",
                                  daemon=True)
        thread.start()
        _loop, _thread = loop, thread
    return _loop


async def _cancel_all() -> None:
    tasks = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    for task in tasks:
        task.cancel()
    if tasks:  # bounded: a task that ignores its cancellation does not hold up the unload
        await asyncio.wait(tasks, timeout=STOP_WAIT_S)


def _stop_loop() -> None:
    """Cancel every task on the plugin loop, stop the loop, join its thread (bounded)."""
    global _loop, _thread
    with _lock:
        loop, thread = _loop, _thread
        _loop = _thread = None
    if loop is None or thread is None or not thread.is_alive():
        return
    if thread is threading.current_thread():  # unloaded from a task on the loop itself: no join
        async def shutdown():
            await _cancel_all()
            loop.stop()

        loop.create_task(shutdown())
        return
    try:
        asyncio.run_coroutine_threadsafe(_cancel_all(), loop).result(STOP_WAIT_S + 1)
    except Exception:
        log.warning("claude_code_sessions: cancelling the background tasks failed", exc_info=True)
    try:
        loop.call_soon_threadsafe(loop.stop)
    except RuntimeError:  # already closed
        pass
    thread.join(STOP_WAIT_S)
    if thread.is_alive():
        log.warning("claude_code_sessions: the background thread did not end within %ss", STOP_WAIT_S)


class HermesHost:
    """Hermes as the plugin uses it. Construct it once per `ctx` (in `register`)."""

    def __init__(self, ctx: Any):
        global _loaded
        self._ctx = ctx
        self._spawned: set[concurrent.futures.Future] = set()
        self._spawned_lock = threading.Lock()
        self._unloaded = False
        self._judge_task: str | None = None
        self._ssh_refused: str | None = None  # the invalid `ssh_command` last warned about
        # In `register` Hermes has bound the profile's home; background work keeps that, nothing else.
        from hermes_constants import get_hermes_home
        self._home = str(get_hermes_home())
        try:
            _take_over_state(ctx.state)
        except Exception:  # the plugin starts with the state it has
            log.warning("claude_code_sessions: taking over the state of %s failed", OLD_PLUGIN_ID, exc_info=True)
        try:
            ctx.register_auxiliary_task(
                JUDGE_TASK, display_name="Claude Code sessions: permission judge",
                description="Judges the permission requests of Claude Code sessions Hermes started: "
                            "allow, deny or doubt, against the session's task. A small model is enough.")
            self._judge_task = JUDGE_TASK
        except Exception:  # without it the judging runs on the main model
            log.warning("claude_code_sessions: auxiliary task %s not registered", JUDGE_TASK, exc_info=True)
        ctx.on_unload(self._unload)  # if this raises, the host never counts as loaded
        with _lock:
            _loaded += 1
        from . import overview
        overview.allow_polls(self.registry_path)  # a reload after an unload: the page's poll may run again

    # --- configuration and state ---------------------------------------------------------------

    @property
    def registry_path(self) -> Path:
        """The registry file of this profile: `<HERMES_HOME>/claude-code-sessions.yaml`."""
        return Path(self._home) / REGISTRY_FILE

    def current_session_key(self) -> str:
        """The key of the conversation whose turn runs this call; "" when none is bound.

        Hermes binds it per turn in a context variable, not as a handler argument
        (docs/hermes-interfaces.md 3); call this in the tool handler, not on the plugin loop.
        """
        try:
            from gateway.session_context import bound_session_key
            return bound_session_key() or ""
        except Exception:
            log.warning("claude_code_sessions: the conversation's key could not be read", exc_info=True)
            return ""

    @property
    def state(self) -> Any:
        """Hermes' durable plugin state (`get`/`set` only, JSON, 10 MB quota)."""
        return self._ctx.state

    def ssh_command(self) -> tuple[str, ...]:
        """The ssh program and its fixed arguments from the plugin setting `ssh_command`.

        Every `Remote` runs it before its own `-o BatchMode=yes ...` (on Windows e.g. the path of
        Windows' OpenSSH). Anything but a non-empty list of non-empty strings gives `("ssh",)`, with one
        warning per value: a running watcher reads the setting on every pass (k28). A read costs about
        0.5 ms: Hermes parses `config.yaml` again only after it changed.
        """
        value = self._ctx.get_config("ssh_command", list(SSH_COMMAND_DEFAULT))
        refused = None if _is_ssh_command(value) else repr(value)
        words = _ssh_words(value, warn=refused != self._ssh_refused)
        self._ssh_refused = refused
        return words

    def page_title(self) -> str:
        """The page's name in the sidebar and its heading, from the plugin setting `page_title`."""
        return _title(self._ctx.get_config("page_title", PAGE_TITLE_DEFAULT))

    # --- background work -----------------------------------------------------------------------

    def spawn(self, coro: Coroutine) -> concurrent.futures.Future:
        """Run `coro` on the plugin's own loop thread, in a fresh context with this host's home.

        The future carries its result.
        """
        with _lock:
            loop = _running_loop()
            # The task takes the context the scheduling runs in.
            future = self._work_context().run(asyncio.run_coroutine_threadsafe, coro, loop)
        with self._spawned_lock:
            self._spawned.add(future)
        future.add_done_callback(self._forget)
        return future

    def _work_context(self) -> contextvars.Context:
        """An empty context with only the profile home of the construction bound."""
        from hermes_constants import set_hermes_home_override
        context = contextvars.Context()
        context.run(set_hermes_home_override, self._home)
        return context

    def _forget(self, future: concurrent.futures.Future) -> None:
        with self._spawned_lock:
            self._spawned.discard(future)

    def _unload(self) -> None:
        """`ctx.on_unload` callback. Stops the poll of this profile's overview (also one a page still open
        holds; cards k117, k122), cancels this host's tasks; the last host stops the loop."""
        global _loaded
        with _lock:
            if self._unloaded:
                return
            self._unloaded = True
            _loaded -= 1
            last = _loaded <= 0
        from . import overview
        overview.stop_polls(self.registry_path)
        with self._spawned_lock:
            spawned = list(self._spawned)
        for future in spawned:
            future.cancel()
        if last:
            _stop_loop()

    # --- reaching the maintainer ---------------------------------------------------------------

    def wake(self, session_key: str | None, text: str) -> bool:
        """Queue `text` as a user turn into the conversation `session_key`.

        True means only that Hermes scheduled it, not that the turn ran (docs/hermes-interfaces.md
        3). False without a key, when Hermes refuses (no `allow_gateway_injection` for the plugin,
        a Desktop conversation that is no longer live) or when the call fails.
        """
        if not session_key:
            return False
        try:
            return bool(self._ctx.inject_message(text, role="user", session_key=session_key))
        except Exception:
            log.warning("claude_code_sessions: waking %s failed", session_key, exc_info=True)
            return False

    def notify_doubt(self, session_key: str | None, text: str, choices: list[str]) -> bool:
        """Tell the conversation in one line that a permission request waits for the maintainer.

        The line names the choices and the tool that answers (`claude_inbox answer`); the request
        itself stays in the open events. Same result as `wake`.
        """
        if not session_key:
            return False
        what = _one_line(text)
        options = " | ".join(_one_line(c) for c in choices)
        line = ("[%s] A permission request waits for the maintainer: %s -- choices: %s; "
                "the maintainer answers with claude_inbox answer." % (PLUGIN_ID, what, options))
        return self.wake(session_key, line)

    def ask_model(self, prompt: str) -> str:
        """One completion on the judge's auxiliary task (blocking; call it off the loop)."""
        result = self._ctx.llm.complete([{"role": "user", "content": prompt}], task=self._judge_task)
        return result.text


def _take_over_state(state) -> None:
    """Copy the state of the old id into the new id's plugin-data directory, once (card k129).

    Hermes keeps `ctx.state` in `<HERMES_HOME>/plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/state.json`
    (pinned Hermes v1.0.7 `hermes_cli/plugins_state.py:93-101,140-147`, `plugins_manifest.py:60-69`), so the
    rename moved it; the old path comes from Hermes' own `PluginState`. Acts only when the new `state.json`
    is missing and the old one exists: the old file is copied byte for byte and stays where it was, and the
    new file is created exclusively, never overwritten. Call it where Hermes has bound the profile's home
    (`register`). A `state` without a `path` is no file Hermes keeps: nothing to do.
    """
    new = getattr(state, "path", None)
    if new is None or Path(new).exists():
        return
    from hermes_cli.plugins_state import PluginState
    old = PluginState(OLD_PLUGIN_ID).path
    if not old.is_file():
        return
    content = old.read_bytes()
    new = Path(new)
    new.parent.mkdir(parents=True, exist_ok=True)
    try:  # owner-only, as Hermes writes it (plugins_state.py:195)
        handle = open(new, "xb", opener=lambda path, flags: os.open(path, flags, 0o600))
    except FileExistsError:  # written meanwhile: that one stays
        return
    try:
        with handle:
            handle.write(content)
    except BaseException:
        new.unlink(missing_ok=True)  # our own half-written copy: the next load tries again
        raise
    log.info("claude_code_sessions: took the state over from %s (%s); the old file stays", OLD_PLUGIN_ID, old)


def _is_ssh_command(value) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(word, str) and word for word in value)


def _ssh_words(value, warn: bool = True) -> tuple[str, ...]:
    if not _is_ssh_command(value):
        if warn:
            log.warning("claude_code_sessions: setting ssh_command=%r is not a list of non-empty strings; "
                        "using %s", value, list(SSH_COMMAND_DEFAULT))
        return SSH_COMMAND_DEFAULT
    return tuple(value)


def _title(value) -> str:
    """One line of at most PAGE_TITLE_MAX characters; the default for an empty text (what Hermes' settings form
    saves for an emptied field) or anything that is no text."""
    title = " ".join(value.split()) if isinstance(value, str) else ""
    return title[:PAGE_TITLE_MAX].rstrip() or PAGE_TITLE_DEFAULT


class PageHost:
    """Hermes as the overview page's backend (`dashboard/plugin_api.py`) reaches it: there is no
    `ctx` there (docs/hermes-interfaces.md 8f.3). Construct it in the route handler, where Hermes has
    bound the calling profile's home; it keeps that home and reads state and settings in it, also
    from the poll thread: `PluginState` (what `ctx.state` builds) and `load_config_readonly()` (what
    `ctx.get_config` reads) resolve the home on every call. Offers what the overview and
    `tools.remote_factory` use: `registry_path`, `state`, `ssh_command()`, `page_title()`. Its first `state.get` or
    `state.set` takes the old id's state over first, as `HermesHost` does on load (k129, k131): the page
    backend may run in a home the plugin was not loaded in under the new id yet."""

    def __init__(self):
        from hermes_cli.plugins_state import PluginState
        from hermes_constants import get_hermes_home
        self._home = str(get_hermes_home())
        self._state = _HomeState(PluginState(PLUGIN_ID), self._in_home)

    @property
    def registry_path(self) -> Path:
        return Path(self._home) / REGISTRY_FILE

    @property
    def state(self) -> Any:
        return self._state

    def ssh_command(self) -> tuple[str, ...]:
        return _ssh_words(self._in_home(_plugin_setting, "ssh_command", list(SSH_COMMAND_DEFAULT)))

    def page_title(self) -> str:
        return _title(self._in_home(_plugin_setting, "page_title", PAGE_TITLE_DEFAULT))

    def _in_home(self, fn, *args):
        """`fn(*args)` in a fresh context with only this home bound (as `HermesHost.spawn` does)."""
        from hermes_constants import set_hermes_home_override
        context = contextvars.Context()
        context.run(set_hermes_home_override, self._home)
        return context.run(fn, *args)


class _HomeState:
    """`PluginState` read and written in one profile's home; the old id's state is taken over once, before
    the first access."""

    def __init__(self, state, in_home):
        self._state = state
        self._in_home = in_home
        self._taken_over = False
        self._take_over_lock = threading.Lock()   # a second thread's first access waits for the copy (k134)

    def _take_over(self) -> None:
        with self._take_over_lock:
            if self._taken_over:
                return
            try:
                self._in_home(_take_over_state, self._state)
            except Exception:
                log.warning("claude_code_sessions: taking over the state of %s failed", OLD_PLUGIN_ID, exc_info=True)
            self._taken_over = True   # tried once per PageHost; a failure leaves the state it has

    def get(self, key: str, default: Any = None) -> Any:
        self._take_over()
        return self._in_home(self._state.get, key, default)

    def set(self, key: str, value: Any) -> None:
        self._take_over()
        self._in_home(self._state.set, key, value)


def _plugin_setting(key: str, default: Any) -> Any:
    """`plugins.entries.<id>.settings.<key>` of the bound home's config, as `ctx.get_config` reads it
    at the pin (`hermes_cli/plugins_context.py:80-90`, the legacy `config` subtree included)."""
    from hermes_cli.config import load_config_readonly
    entry = (((load_config_readonly() or {}).get("plugins") or {}).get("entries") or {}).get(PLUGIN_ID)
    if not isinstance(entry, dict):
        return default
    for subtree in ("settings", "config"):
        values = entry.get(subtree)
        if isinstance(values, dict) and key in values:
            return values[key]
    return default


def _one_line(text) -> str:
    """`text` on one line: control characters and line breaks become spaces, runs collapse."""
    return " ".join(_CONTROL.sub(" ", str(text)).split())
