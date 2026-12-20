"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME and HOME; driven by
test_overview_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

The plugin is loaded as Hermes loads it (discover_and_load); the dashboard app of `hermes_cli.web_server`
is driven in-process with FastAPI's TestClient on a loopback peer with no sign-in gate (the case of
docs/hermes-interfaces.md 8f.2, where Hermes does not check a plugin WebSocket route itself). The registry
of the home names one host; its `ssh` is tests/fake_ssh and its `claude` a fake that prints a fixed
`claude agents --json`. No real Claude Code session is started, nothing leaves this machine. Every check
records its value or the error it raised.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID, ROUTE_PREFIX  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
out: dict = {}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001 - every failure is a result here
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


def within(seconds, fn):
    """Run fn on a thread; a call that does not return (a socket that sends nothing) is an error, not a hang."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = "%s: %s" % (type(exc).__name__, exc)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError("no answer within %s s" % seconds)
    if "error" in box:
        raise RuntimeError(box["error"])
    return box["value"]


from hermes_cli.plugins import get_plugin_manager  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)

from fastapi.testclient import TestClient  # noqa: E402
from hermes_cli import web_server as ws_mod  # noqa: E402

ws_mod.app.state.bound_host = "127.0.0.1"
client = TestClient(ws_mod.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
TOKEN = ws_mod._SESSION_TOKEN
AUTH = {"X-Hermes-Session-Token": TOKEN}


def try_socket(path, *, headers=None, query=""):
    """Connect; report whether the handshake was accepted, the first frame, and how it ended."""
    result = {"entered": False, "frame": None, "closed_with": None, "error": None}

    def go():
        try:
            with client.websocket_connect("ws://127.0.0.1%s/events%s" % (PREFIX, query), headers=headers or {}) as sock:
                result["entered"] = True
                result["frame"] = sock.receive_json()
        except BaseException as exc:  # noqa: BLE001
            result["closed_with"] = getattr(exc, "code", None)
            result["error"] = type(exc).__name__

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(30)
    if t.is_alive():
        result["error"] = "no frame and no close within 30 s"
    return result


@check("routes")
def _routes():
    return sorted([{"path": getattr(r, "path", ""), "methods": sorted(getattr(r, "methods", None) or [])}
                   for r in ws_mod.app.router.routes if getattr(r, "path", "").startswith(PREFIX)],
                  key=lambda r: r["path"])


@check("overview_without_token")
def _no_token():
    return within(60, lambda: client.get(PREFIX + "/overview").status_code)


@check("overview_with_token")
def _token():
    def get():
        r = client.get(PREFIX + "/overview", headers=AUTH)
        return {"status": r.status_code, "json": r.json() if r.status_code == 200 else r.text[:300]}
    return within(60, get)


@check("socket_without_credentials")
def _sock_none():
    return try_socket(PREFIX)


@check("socket_with_foreign_origin_and_token")
def _sock_evil():
    return try_socket(PREFIX, headers={"Origin": "https://evil.example"}, query="?token=%s" % TOKEN)


@check("socket_with_wrong_token")
def _sock_wrong():
    return try_socket(PREFIX, query="?token=not-the-token")


@check("socket_with_token")
def _sock_token():
    return try_socket(PREFIX, query="?token=%s" % TOKEN)


@check("get_on_non_get_routes")
def _get_on_posts():
    found = {}
    for r in ws_mod.app.router.routes:
        path = getattr(r, "path", "")
        methods = set(getattr(r, "methods", None) or [])
        if path.startswith(PREFIX) and methods - {"GET", "HEAD", "OPTIONS"}:
            probe_path = path.replace("{", "x").replace("}", "")  # a path parameter gets any value
            found[path] = {"methods": sorted(methods), "get": client.get(probe_path, headers=AUTH).status_code}
    return found


Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)  # a socket thread of the plugin may still run; the result is written
