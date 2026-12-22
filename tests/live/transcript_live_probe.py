"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME; driven by test_transcript_live.py.
Writes one JSON object to the file named by argv[1]. Not a test module.

Loads the plugin as Hermes does, then reads `GET /api/plugins/claude-code-sessions/transcript` from the
mounted dashboard app (FastAPI TestClient, loopback peer, session token): first without a mark until the
session's reply is in (or the time is up), then once from that read's mark, then once more from the
second one's, then once without a mark for the last message only (`messages=1`). HOME is the real one (the `claude` of the login shell needs it); HERMES_HOME is the
throwaway home.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID, ROUTE_PREFIX  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/" in str(home), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
HOST = os.environ["LIVE_HOST"]
SESSION = os.environ["LIVE_SESSION"]
TOKEN_TEXT = os.environ["LIVE_TOKEN"]
WAIT_S = float(os.environ.get("LIVE_WAIT_S", "150"))
out: dict = {}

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


def get(**params):
    r = client.get(PREFIX + "/transcript", params={"host": HOST, "session": SESSION, **params}, headers=AUTH, timeout=120)
    try:
        body = r.json()
    except ValueError:
        body = r.text[:500]
    return {"status": r.status_code, "json": body}


def replied(step):
    data = step["json"]
    return step["status"] == 200 and any(
        e.get("kind") == "assistant" and TOKEN_TEXT in e.get("text", "") for e in data.get("entries", []))


try:
    deadline = time.monotonic() + WAIT_S
    first = get()
    polls = 1
    while first["status"] == 200 and not replied(first) and time.monotonic() < deadline:
        time.sleep(3)
        first = get()
        polls += 1
    out["first"] = {"value": first, "polls": polls}
    if first["status"] == 200:
        second = get(after=first["json"]["mark"])
        out["second"] = {"value": second}
        if second["status"] == 200:
            out["third"] = {"value": get(after=second["json"]["mark"])}
        out["one"] = {"value": get(messages=1)}
except BaseException as exc:  # noqa: BLE001
    out["error"] = "%s: %s" % (type(exc).__name__, exc)
    out["trace"] = traceback.format_exc()[-1500:]

Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)
