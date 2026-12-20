"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by test_page_actions_live.py.
Writes one JSON object to the file named by argv[1]. Not a test module.

Loads the plugin as Hermes does, then drives the action routes of the mounted dashboard app (FastAPI
TestClient, loopback peer, session token) against ONE real background session the test started by hand
(`LIVE_SESSION`, host alias `LIVE_HOST`): `POST /send`, then `POST /stop` without and with `confirm: true`.
Between the stops it asks `claude agents --json` itself, to see whether the session still runs. HOME is the
real one (the `claude` of the login shell needs it); HERMES_HOME is the throwaway home.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID, ROUTE_PREFIX  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/" in str(home), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
SESSION, HOST = os.environ["LIVE_SESSION"], os.environ["LIVE_HOST"]
out: dict = {}


def check(name):
    def wrap(fn):
        try:
            out[name] = {"value": fn()}
        except BaseException as exc:  # noqa: BLE001
            out[name] = {"error": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()[-1500:]}
        return fn
    return wrap


from hermes_cli.plugins import get_plugin_manager  # noqa: E402

manager = get_plugin_manager()
manager.discover_and_load()
loaded = manager._plugins.get(PLUGIN_ID)
out["loaded"] = loaded is not None and bool(getattr(loaded, "enabled", False)) and not getattr(loaded, "error", None)

from fastapi.testclient import TestClient  # noqa: E402
from hermes_cli import web_server as ws_mod  # noqa: E402

ws_mod.app.state.bound_host = "127.0.0.1"
client = TestClient(ws_mod.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
AUTH = {"X-Hermes-Session-Token": ws_mod._SESSION_TOKEN}


def post(path, body, seconds=240):
    box = {}

    def go():
        r = client.post(PREFIX + path, json=body, headers=AUTH)
        try:
            data = r.json()
        except ValueError:
            data = r.text[:300]
        box["v"] = {"status": r.status_code, "json": data}

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        raise TimeoutError("POST %s did not answer within %s s" % (path, seconds))
    return box["v"]


def listed():
    done = subprocess.run(["claude", "agents", "--json"], capture_output=True, text=True, timeout=60)
    items = {i["id"]: i for i in json.loads(done.stdout) if isinstance(i, dict) and "id" in i}
    return items.get(SESSION)


@check("send")
def _send():
    return post("/send", {"host": HOST, "session": SESSION, "text": "Hallo, hier ist ein Test. Bitte antworte."})


@check("stop_without_confirm")
def _stop_unconfirmed():
    got = post("/stop", {"host": HOST, "session": SESSION})
    got["still"] = listed()
    return got


@check("stop_with_confirm_false")
def _stop_false():
    got = post("/stop", {"host": HOST, "session": SESSION, "confirm": False})
    got["still"] = listed()
    return got


@check("stop_with_confirm")
def _stop_confirmed():
    got = post("/stop", {"host": HOST, "session": SESSION, "confirm": True})
    deadline = time.time() + 40
    while time.time() < deadline:
        found = listed()
        if found is None or found.get("state") == "stopped":
            break
        time.sleep(1)
    got["after"] = listed()
    return got


Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)
