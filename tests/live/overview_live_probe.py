"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by test_overview_live.py.
Writes one JSON object to the file named by argv[1]. Not a test module.

Loads the plugin as Hermes does, then reads the overview twice from the mounted dashboard app (FastAPI
TestClient, loopback peer, session token): `GET /overview` and the first frame of the WebSocket `/events`.
HOME is the real one (the `claude` of the login shell needs it); HERMES_HOME is the throwaway home.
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
assert ".dev/" in str(home), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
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


@check("get_overview")
def _get():
    box = {}

    def go():
        r = client.get(PREFIX + "/overview", headers={"X-Hermes-Session-Token": ws_mod._SESSION_TOKEN})
        box["v"] = {"status": r.status_code, "json": r.json() if r.status_code == 200 else r.text[:300]}

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(120)
    if t.is_alive():
        raise TimeoutError("GET /overview did not answer within 120 s")
    return box["v"]


@check("first_frame")
def _frame():
    box = {}

    def go():
        try:
            with client.websocket_connect("ws://127.0.0.1%s/events?token=%s" % (PREFIX, ws_mod._SESSION_TOKEN)) as sock:
                box["v"] = sock.receive_json()
        except BaseException as exc:  # noqa: BLE001
            box["err"] = "%s (close code %s)" % (type(exc).__name__, getattr(exc, "code", None))

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(120)
    if t.is_alive():
        raise TimeoutError("no first frame within 120 s")
    if "v" not in box:
        raise RuntimeError("the socket gave no frame: %s" % box.get("err"))
    return box["v"]


Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)
