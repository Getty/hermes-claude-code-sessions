"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by
test_tools_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

The plugin is loaded the way Hermes loads it (discover_and_load). The tools are read from Hermes'
own tool registry, the model-facing definitions from `tools.schemas.get_tool_definitions`, and
each `list` action is called through `tools.calls.handle_function_call`, the entry the agent loop
uses. No registry file exists in the home at first (no host, so no ssh); afterwards the probe
writes one with a host and an entry and lists the hosts again. Each check records its value or
the error it raised, so the test can say which claim failed.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), f"refusing to run against {home}"

from gateway.session_context import scoped_session_key  # noqa: E402
from hermes_cli.plugins import PluginContext, get_plugin_manager  # noqa: E402
from tools.calls import handle_function_call  # noqa: E402
from tools.registry import registry  # noqa: E402
from tools.schemas import get_tool_definitions  # noqa: E402

TOOLSET = "claude_code_sessions"
NAMES = ("claude_hosts", "claude_sessions", "claude_inbox")
KEY = "agent:main:local:dm:4f1c"
REGISTRY = """\
hosts:
  box1:
    search_roots: ["~/dev"]
    commands: [claude]
entries:
  alpha:
    host: box1
    path: /srv/dev/alpha
    description: Pflegt die Distribution Alpha
"""
out: dict = {}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


def call(name, args):
    raw = handle_function_call(name, args, task_id="probe", session_id="probe")
    return {"type": type(raw).__name__, "raw": raw if isinstance(raw, str) else repr(raw)[:500]}


manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)
registry_file = home / "claude-code-sessions.yaml"

if out["loaded"]:
    @check("entries")
    def _entries():
        found = {}
        for name in NAMES:
            entry = registry.get_entry(name, scope=manager.scope_key)
            if entry is None:
                found[name] = None
                continue
            params = entry.schema.get("parameters") or {}
            found[name] = {
                "toolset": entry.toolset,
                "is_async": entry.is_async,
                "description": entry.schema.get("description"),
                "required": params.get("required"),
                "actions": ((params.get("properties") or {}).get("action") or {}).get("enum"),
            }
        return found

    @check("toolset_tools")
    def _toolset():
        return registry.get_tool_names_for_toolset(TOOLSET)

    @check("definitions")
    def _definitions():
        defs = get_tool_definitions(enabled_toolsets=[TOOLSET], quiet_mode=True, skip_tool_search_assembly=True)
        return sorted(d["function"]["name"] for d in defs)

    @check("definitions_served")  # recorded for the report, not asserted: Hermes' default Tool Search form
    def _served():
        return sorted(d["function"]["name"] for d in get_tool_definitions(enabled_toolsets=[TOOLSET], quiet_mode=True))

    @check("list_calls")
    def _lists():
        return {name: call(name, {"action": "list"}) for name in NAMES}

    @check("file_after_lists")
    def _file():
        return registry_file.exists()

    @check("hosts_from_home")
    def _hosts():
        registry_file.write_text(REGISTRY, encoding="utf-8")
        return call("claude_hosts", {"action": "list"})

    @check("session_key")
    def _key():
        module = importlib.import_module("hermes_plugins.claude_code_sessions.hermes_host")
        host = module.HermesHost(PluginContext(loaded.manifest, manager))
        unbound = host.current_session_key()
        with scoped_session_key(KEY):
            bound = host.current_session_key()
        return {"unbound": unbound, "bound": bound}

Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
