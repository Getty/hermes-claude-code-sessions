"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_hermes_host.py. Writes one JSON object to the file named by argv[1]. Not a test module.

The plugin is loaded the way Hermes loads it (discover_and_load, module hermes_plugins.<slug>);
HermesHost gets a real PluginContext for the loaded manifest, so every ctx call goes through
Hermes' own code and on_unload lands in the manager's ledger. Each check records its value or the
error it raised, so the test can say which claim failed.

The "profile_state" check builds a second HermesHost the way `register` runs for a profile that
is not the process' home: under Hermes' own home override (set_hermes_home_override, as
_plugin_home_scope does), with HERMES_HOME pointing elsewhere. Its spawned coroutine and that
coroutine's to_thread call must resolve ctx.state to the profile's file (review W1).

The "load_worker" check (card k14, ruling T12) builds a third HermesHost exactly as `register` runs
at the pin: under the profile's home override and inside Hermes' own `run_with_load_deadline`, whose
worker thread sets the load marker (`in_plugin_load_worker()` is True there). Its spawned coroutine
and that coroutine's to_thread call must see no load marker and still the profile's home.

Stand-ins, nothing else: `inject_plugin_message` is replaced by a recorder in the "wake" and
"notify" checks (no gateway runs here), and ctx.llm is preseeded with Hermes' own PluginLlm whose
sync_caller returns a canned answer (no provider is called; policy and task gate stay real).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402
from types import SimpleNamespace

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from agent.plugin_llm import PluginLlm  # noqa: E402
from hermes_cli import plugins_injection  # noqa: E402
from hermes_cli.plugins import PluginContext, get_plugin_manager  # noqa: E402
from hermes_constants import reset_hermes_home_override, set_hermes_home_override  # noqa: E402

KEY = "agent:main:local:dm:4f1c"
out: dict = {}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)

llm_calls = []


def canned(**kw):
    llm_calls.append({"messages": kw.get("messages"), "task": kw.get("task")})
    message = SimpleNamespace(content="allow: passt")
    return "probe-provider", "probe-model", SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


ctx = host = None
if out["loaded"]:
    ctx = PluginContext(loaded.manifest, manager)
    ctx._llm = PluginLlm(plugin_id=ctx.plugin_id, sync_caller=canned)  # real gate, canned provider
    package = "hermes_plugins.claude_code_sessions"
    out["package_loaded"] = package in sys.modules

    @check("construct")
    def _construct():
        global host
        module = importlib.import_module(package + ".hermes_host")
        host = module.HermesHost(ctx)
        return True

if host is not None:
    @check("aux_tasks_after_construct")
    def _aux():
        return sorted(k for k, e in manager._aux_tasks.items() if e.get("plugin") == ctx.plugin_id)

    @check("intervals")
    def _intervals():
        watcher = importlib.import_module(package + ".watcher")
        return {"poll_s": watcher.POLL_S, "sessions_s": watcher.SESSIONS_S, "host_config": hasattr(host, "config")}

    @check("ssh_command")
    def _ssh_command():
        return list(host.ssh_command())

    @check("state_file")
    def _state():
        host.state.set("hccs_probe", {"ok": 1})
        files = list((home / "plugin-data").glob("*/state.json"))
        return [json.loads(f.read_text(encoding="utf-8")).get("hccs_probe") for f in files]

    @check("ask_model")
    def _ask():
        return {"text": host.ask_model("BEURTEILE DAS"), "calls": llm_calls}

    @check("wake_without_permission")
    def _wake_real():  # real routing: no allow_gateway_injection in config.yaml -> refused
        return host.wake(KEY, "probe")

    injected = []
    real_inject = plugins_injection.inject_plugin_message

    def recorder(plugin_ctx, content, role="user", *, session_key=None, origin=None):
        injected.append({"same_ctx": plugin_ctx is ctx, "content": content, "role": role,
                         "session_key": session_key, "origin": origin})
        return True

    plugins_injection.inject_plugin_message = recorder
    try:
        @check("wake")
        def _wake():
            return {"result": host.wake(KEY, "alpha ist fertig"), "calls": list(injected)}

        injected.clear()

        @check("notify_doubt")
        def _notify():
            result = host.notify_doubt(KEY, "Bash: rm -rf build\nim Ordner alpha", ["allow", "deny"])
            return {"result": result, "calls": list(injected)}
    finally:
        plugins_injection.inject_plugin_message = real_inject

    @check("profile_state")
    def _profile_state():
        profile = home / "profiles" / "a"
        profile.mkdir(parents=True)
        module = importlib.import_module(package + ".hermes_host")
        token = set_hermes_home_override(profile)
        try:
            ctx_a = PluginContext(loaded.manifest, manager)
            host_a = module.HermesHost(ctx_a)
            caller = str(host_a.state.path)
        finally:
            reset_hermes_home_override(token)

        async def write():
            host_a.state.set("hccs_profile_probe", 1)
            return str(host_a.state.path), await asyncio.to_thread(lambda: str(host_a.state.path))

        on_loop, in_executor = host_a.spawn(write()).result(10)
        found = [f for f in home.rglob("state.json")
                 if json.loads(f.read_text(encoding="utf-8")).get("hccs_profile_probe") == 1]
        return {"profile": str(profile), "caller": caller, "loop": on_loop, "executor": in_executor,
                "written": [str(f) for f in found]}

    @check("load_worker")
    def _load_worker():
        from hermes_cli.plugins_loader import in_plugin_load_worker, run_with_load_deadline
        profile = home / "profiles" / "b"
        profile.mkdir(parents=True)
        module = importlib.import_module(package + ".hermes_host")
        token = set_hermes_home_override(profile)
        try:
            ctx_b = PluginContext(loaded.manifest, manager)

            def register_like():
                return module.HermesHost(ctx_b), in_plugin_load_worker(), str(ctx_b.state.path)

            host_b, marked, caller = run_with_load_deadline(PLUGIN_ID, ctx_b, register_like)
        finally:
            reset_hermes_home_override(token)

        async def look():
            def in_thread():
                return in_plugin_load_worker(), str(host_b.state.path)
            on_thread = await asyncio.to_thread(in_thread)
            return [in_plugin_load_worker(), str(host_b.state.path)], list(on_thread)

        on_loop, in_executor = host_b.spawn(look()).result(10)
        return {"profile": str(profile), "construct_marked": marked, "caller": caller,
                "loop": on_loop, "executor": in_executor}

    thread = None
    long_running = None

    async def where():
        return threading.current_thread()

    async def forever():
        await asyncio.sleep(3600)

    @check("spawn")
    def _spawn():
        global thread, long_running
        thread = host.spawn(where()).result(10)
        long_running = host.spawn(forever())
        return {"alive": thread.is_alive(), "daemon": thread.daemon,
                "own_thread": thread is not threading.current_thread()}

    @check("unload")
    def _unload():
        found = manager.unload(PLUGIN_ID)
        if thread is not None:
            thread.join(10)
        return {"found": found, "thread_alive": thread.is_alive() if thread is not None else None,
                "task_done": long_running.done() if long_running is not None else None,
                "task_cancelled": long_running.cancelled() if long_running is not None else None}

Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, default=repr), encoding="utf-8")
