"""HermesHost: the one place that holds Hermes' plugin context `ctx`.

Everything else in the plugin talks to Hermes through this class, so the Hermes interfaces it
uses are in one file and checked against the pinned Hermes (docs/hermes-interfaces.md):
`ctx.get_config`, `ctx.state`, `ctx.on_unload`, `ctx.inject_message`, `ctx.llm.complete` and
`ctx.register_auxiliary_task`; beside `ctx`, `hermes_constants.get_hermes_home` and
`set_hermes_home_override` and `gateway.session_context.bound_session_key`.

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
import re
import threading
from pathlib import Path
from typing import Any, Coroutine

log = logging.getLogger(__name__)

# The auxiliary LLM task the judging of permission requests runs on (Hermes' `auxiliary.<key>`
# config block): by default it inherits the user's main model; the user can point it at a small
# one. Only [A-Za-z0-9_]; Hermes recommends `<plugin>_<key>`.
JUDGE_TASK = "claude_code_sessions_judge"

CONFIG_DEFAULTS = {"poll_s": 5, "sessions_s": 60}
SSH_COMMAND_DEFAULT = ("ssh",)

# The registry file of hosts and entries, in the profile's Hermes home (architecture 5.2).
REGISTRY_FILE = "claude-code-sessions.yaml"

# How long unloading waits for cancelled tasks to finish, and for the thread to end.
STOP_WAIT_S = 5.0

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
        # In `register` Hermes has bound the profile's home; background work keeps that, nothing else.
        from hermes_constants import get_hermes_home
        self._home = str(get_hermes_home())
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

    def config(self) -> dict:
        """Watcher intervals from the plugin settings (`plugins.entries.claude_code_sessions.settings`).

        A missing value, or one that is not a positive number, gives the default.
        """
        out = {}
        for key, default in CONFIG_DEFAULTS.items():
            value = self._ctx.get_config(key, default)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                log.warning("claude_code_sessions: setting %s=%r is not a positive number; using %s",
                            key, value, default)
                value = default
            out[key] = value
        return out

    def ssh_command(self) -> tuple[str, ...]:
        """The ssh program and its fixed arguments from the plugin setting `ssh_command`.

        Every `Remote` runs it before its own `-o BatchMode=yes ...` (on Windows e.g. the path of
        Windows' OpenSSH). Anything but a non-empty list of non-empty strings gives `("ssh",)`.
        """
        value = self._ctx.get_config("ssh_command", list(SSH_COMMAND_DEFAULT))
        if (not isinstance(value, list) or not value
                or not all(isinstance(word, str) and word for word in value)):
            log.warning("claude_code_sessions: setting ssh_command=%r is not a list of non-empty strings; "
                        "using %s", value, list(SSH_COMMAND_DEFAULT))
            return SSH_COMMAND_DEFAULT
        return tuple(value)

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
        """`ctx.on_unload` callback. Cancels this host's tasks; the last host stops the loop."""
        global _loaded
        with _lock:
            if self._unloaded:
                return
            self._unloaded = True
            _loaded -= 1
            last = _loaded <= 0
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
        line = ("[claude_code_sessions] A permission request waits for the maintainer: %s -- choices: %s; "
                "the maintainer answers with claude_inbox answer." % (what, options))
        return self.wake(session_key, line)

    def ask_model(self, prompt: str) -> str:
        """One completion on the judge's auxiliary task (blocking; call it off the loop)."""
        result = self._ctx.llm.complete([{"role": "user", "content": prompt}], task=self._judge_task)
        return result.text


def _one_line(text) -> str:
    """`text` on one line: control characters and line breaks become spaces, runs collapse."""
    return " ".join(_CONTROL.sub(" ", str(text)).split())
