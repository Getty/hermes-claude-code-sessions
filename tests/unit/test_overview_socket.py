"""The Sessions page's WebSocket `/events` (card k106, docs/architecture.md 6.9 "Push"), driven in-process
with FastAPI's TestClient on `claude_code_sessions/dashboard/plugin_api.py`'s router. No Hermes server, no
ssh, no Claude session: the Overview is a fake that counts its queries.

Decisions of the test writer (not of the maintainer); the worker takes these:
- The repeat is timed by the module constant `TICK_S` of the package's `overview` module (10 s), read at
  call time: a socket that has sent nothing for `TICK_S` sends `latest()` again, with no `snapshot()` (no
  ssh). The tests patch `TICK_S` (and `plugin_api.PUSH_CHECK_S`, how often the socket looks) down to
  fractions of a second.
- Fail closed: when `hermes_cli.web_server_chat` or either of its two helpers cannot be had, `/events`
  closes the handshake with 1008 before accepting anything.
"""
import importlib
import queue
import sys
import threading
import time

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from claude_code_sessions.dashboard import plugin_api  # noqa: E402

PAYLOAD = {"status": "ok", "generatedAt": 1796700125000, "hosts": []}


class FakeOverview:
    """What the socket handler uses of an Overview; counts the questions that would reach a host."""

    def __init__(self):
        self.snapshots = 0
        self.viewers = 0

    def viewer_open(self):
        self.viewers += 1

    def viewer_close(self):
        self.viewers -= 1

    def snapshot(self, **kw):
        self.snapshots += 1
        return PAYLOAD

    def latest(self):
        return 1, PAYLOAD

    def touch(self):
        pass


def client():
    app = FastAPI()
    app.include_router(plugin_api.router)
    return TestClient(app)


def test_a_quiet_socket_gets_the_latest_frame_again_after_TICK_S_without_a_new_query(monkeypatch):
    found = FakeOverview()
    monkeypatch.setattr(plugin_api, "_socket_allowed", lambda ws: True)
    monkeypatch.setattr(plugin_api, "_overview", lambda: found)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.05)
    package = plugin_api._package()
    monkeypatch.setattr(importlib.import_module(package.__name__ + ".overview"), "TICK_S", 0.6)
    frames, box = queue.Queue(), {}

    def read():
        try:
            with client().websocket_connect("/events") as sock:
                box["sock"] = sock
                while True:
                    frame = sock.receive_json()  # stamp after the receive: the arrival, not the wait
                    frames.put((time.monotonic(), frame))
        except BaseException as exc:  # noqa: BLE001 - the end of the socket
            frames.put((time.monotonic(), exc))

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        t1, first = frames.get(timeout=5)
        assert first == PAYLOAD
        try:
            t2, second = frames.get(timeout=5)
        except queue.Empty:
            pytest.fail("a socket that sent nothing for TICK_S got no repeat frame: the page cannot tell quiet from gone")
        assert second == PAYLOAD
        assert t2 - t1 >= 0.5, "repeated before TICK_S of silence (%.2f s)" % (t2 - t1)
        assert found.snapshots == 1, "the repeat asked the hosts again (%d snapshots)" % found.snapshots
    finally:
        if "sock" in box:
            box["sock"].close()
        reader.join(5)


def _closed_with_1008():
    with pytest.raises(WebSocketDisconnect) as refusal:
        with client().websocket_connect("/events") as sock:
            sock.receive_json()
    assert refusal.value.code == 1008


@pytest.fixture
def no_chat_helpers(monkeypatch):
    """`hermes_cli.web_server_chat` cannot be imported (also not as an attribute of the package)."""
    import hermes_cli

    monkeypatch.delattr(hermes_cli, "web_server_chat", raising=False)
    monkeypatch.setitem(sys.modules, "hermes_cli.web_server_chat", None)


def test_the_socket_check_fails_closed_when_hermes_chat_helpers_cannot_be_imported(no_chat_helpers):
    assert plugin_api._socket_allowed(object()) is False


@pytest.mark.parametrize("missing", ["_ws_auth_ok", "_ws_request_is_allowed"])
def test_the_socket_check_fails_closed_when_a_helper_is_missing(monkeypatch, missing):
    from hermes_cli import web_server_chat as chat

    monkeypatch.delattr(chat, missing)
    assert plugin_api._socket_allowed(object()) is False


def test_the_socket_check_fails_closed_when_a_helper_raises(monkeypatch):
    from hermes_cli import web_server_chat as chat

    def boom(ws):
        raise RuntimeError("helper broke")

    monkeypatch.setattr(chat, "_ws_auth_ok", boom)
    assert plugin_api._socket_allowed(object()) is False


def test_the_socket_stays_shut_when_hermes_chat_helpers_cannot_be_imported(no_chat_helpers, monkeypatch):
    found = FakeOverview()
    monkeypatch.setattr(plugin_api, "_overview", lambda: found)
    _closed_with_1008()
    assert found.snapshots == 0 and found.viewers == 0, "the refused socket was served"
