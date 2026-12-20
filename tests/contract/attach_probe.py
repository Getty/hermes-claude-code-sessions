"""Runs inside the pinned Hermes (.dev/venv) with a throwaway HERMES_HOME and HOME; driven by
test_attach_contract.py. Writes one JSON object to the file named by argv[1]. Not a test module.

Loads the plugin as Hermes does and drives the dashboard app of `hermes_cli.web_server` in-process (FastAPI
TestClient, loopback peer) through `GET /api/plugins/claude-code-sessions/attach`. The home's registry
names one host; its `ssh` is tests/fake_ssh and its `claude` a fake that prints a fixed
`claude agents --json`; For every request the probe
records the answer and the ssh calls (the lines tests/fake_ssh added to FAKE_SSH_LOG) it caused. No real
Claude Code session, nothing leaves this machine.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fakes import PLUGIN_ID, ROUTE_PREFIX  # noqa: E402

home = Path(os.environ["HERMES_HOME"]).resolve()
assert ".dev/test-homes/" in home.as_posix(), "refusing to run against %s" % home

PREFIX = ROUTE_PREFIX
SSH_LOG = Path(os.environ["FAKE_SSH_LOG"])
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
AUTH = {"X-Hermes-Session-Token": ws_mod._SESSION_TOKEN}


def ssh_lines() -> list[str]:
    return SSH_LOG.read_text(encoding="utf-8").splitlines() if SSH_LOG.exists() else []


def ask(params, *, headers=AUTH, mode=None):
    """One GET /attach: status, the JSON (or the text), and the ssh calls it caused."""
    before = len(ssh_lines())
    if mode:
        os.environ["FAKE_SSH_MODE"] = mode
    try:
        r = within(90, lambda: client.get(PREFIX + "/attach", params=params, headers=headers))
    finally:
        os.environ.pop("FAKE_SSH_MODE", None)
    try:
        body = r.json()
    except ValueError:
        body = r.text[:500]
    return {"status": r.status_code, "json": body, "ssh": ssh_lines()[before:]}


@check("routes")
def _routes():
    return sorted([{"path": getattr(r, "path", ""), "methods": sorted(getattr(r, "methods", None) or [])}
                   for r in ws_mod.app.router.routes if getattr(r, "path", "").startswith(PREFIX)],
                  key=lambda r: r["path"])


@check("without_token")
def _no_token():
    return ask({"host": "box1", "session": "3f9a1c20"}, headers={})


@check("by_short_id")
def _short():
    return ask({"host": "box1", "session": "3f9a1c20"})


@check("by_name")
def _name():
    return ask({"host": "box1", "session": "hermes-alpha-1a2b"})


@check("by_uuid")
def _uuid():
    return ask({"host": "box1", "session": "0b6f2d1e-7a34-4c58-9e21-5d8a3c7f1b90"})


@check("blocked_session")
def _blocked():
    return ask({"host": "box1", "session": "c07be455"})


@check("unknown_host")
def _unknown_host():
    return ask({"host": "nope", "session": "3f9a1c20"})


@check("hostile_hosts")
def _hostile_hosts():
    return {h: ask({"host": h, "session": "3f9a1c20"})
            for h in ("box1; touch /tmp/hccs-pwned", "-oProxyCommand=touch /tmp/hccs-pwned", "box1 -- id", "../box1")}


@check("unlisted_session")
def _unlisted():
    return ask({"host": "box1", "session": "deadbeef"})


@check("hostile_sessions")
def _hostile_sessions():
    return {s: ask({"host": "box1", "session": s}) for s in ("3f9a1c20; id", "$(id)", "../../x", "")}


@check("missing_params")
def _missing():
    return {"no_host": ask({"session": "3f9a1c20"}), "no_session": ask({"host": "box1"})}


@check("host_down")
def _down():
    time.sleep(6)   # the listing the earlier requests made is reused for 5 s (overview.REUSE_S): let it go stale
    return ask({"host": "box1", "session": "3f9a1c20"}, mode="refused")


Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
sys.stdout.flush()
os._exit(0)
