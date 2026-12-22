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
        self.polls_ensured = 0

    def ensure_polling(self):
        self.polls_ensured += 1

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


# --- k121: the socket looks its overview up again on every tick ------------------------------------

def _until(condition, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@pytest.fixture
def held(monkeypatch):
    """An open socket whose `_overview()` returns `now["found"]`, or raises `now["fail"]` once."""
    now = {"found": FakeOverview(), "fail": None, "lookups": 0}

    def lookup():
        now["lookups"] += 1
        fail, now["fail"] = now["fail"], None
        if fail is not None:
            raise fail
        return now["found"]

    monkeypatch.setattr(plugin_api, "_socket_allowed", lambda ws: True)
    monkeypatch.setattr(plugin_api, "_overview", lookup)
    monkeypatch.setattr(plugin_api, "PUSH_CHECK_S", 0.02)
    package = plugin_api._package()
    monkeypatch.setattr(importlib.import_module(package.__name__ + ".overview"), "TICK_S", 600)   # no quiet repeat
    frames = queue.Queue()

    def read(sock):
        try:
            while True:
                frames.put(sock.receive_json())
        except BaseException:  # noqa: BLE001 - the end of the socket
            return

    with client().websocket_connect("/events") as sock:
        threading.Thread(target=read, args=(sock,), daemon=True).start()
        assert frames.get(timeout=10) == PAYLOAD
        yield now, frames, sock


def test_the_same_overview_is_told_to_keep_polling_and_keeps_one_viewer(held):
    now, _frames, sock = held
    found = now["found"]
    assert _until(lambda: found.polls_ensured >= 2), "the open socket does not ensure the poll"
    assert found.viewers == 1
    sock.close()
    assert _until(lambda: found.viewers == 0), "viewers after the socket ended: %d" % found.viewers


def test_the_viewer_moves_to_a_new_overview_and_its_frame_is_sent(held):
    now, frames, sock = held
    old = now["found"]
    new = FakeOverview()
    changed = {**PAYLOAD, "generatedAt": PAYLOAD["generatedAt"] + 1}
    new.latest = lambda: (1, changed)   # the same seq as the old one: seq counts per object
    now["found"] = new
    assert _until(lambda: (old.viewers, new.viewers) == (0, 1)), "viewers old/new: %d/%d" % (old.viewers, new.viewers)
    try:
        assert frames.get(timeout=10) == changed
    except queue.Empty:
        pytest.fail("the new overview's frame was not sent")
    sock.close()
    assert _until(lambda: new.viewers == 0), "the new overview keeps the viewer after the socket ended"
    assert old.viewers == 0


def test_one_failing_lookup_does_not_end_the_socket(held):
    now, frames, sock = held
    found = now["found"]
    now["fail"] = RuntimeError("the package is being loaded")
    assert _until(lambda: now["fail"] is None), "the open socket never looks its overview up again"
    seen = now["lookups"]
    assert _until(lambda: now["lookups"] >= seen + 2), "no lookup after the failed one: the socket ended"
    changed = {**PAYLOAD, "generatedAt": PAYLOAD["generatedAt"] + 1}
    found.latest = lambda: (2, changed)
    assert frames.get(timeout=10) == changed
    assert found.viewers == 1
    sock.close()
    assert _until(lambda: found.viewers == 0)
